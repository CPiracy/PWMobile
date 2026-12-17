"""Authorize the local Android lesson over HTTPS with independent device grants."""

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import RLock
from time import monotonic

import pyotp

from pwm.api.local_world import password_credentials, password_hash
from pwm.db import devices


def _digest(token):
    """Derive the lookup value without retaining a bearer token in the database.

    Args:
        token: URL-safe random string from this server or a submitted value.

    Returns:
        The SHA-256 digest or None if the value cannot represent a grant.
    """
    if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
        return None
    return hashlib.sha256(token.encode("ascii")).digest()


def _factor(secret):
    """Validate an externally provisioned TOTP seed without logging it.

    Args:
        secret: Base32-encoded secret for a registered test account.

    Returns:
        A verifier using the standard six-digit, thirty-second profile.

    Raises:
        ValueError: The supplied configuration is unsuitable for TOTP.
    """
    try:
        if isinstance(secret, str) and len(base64.b32decode(secret + "=" * (-len(secret) % 8))) >= 20:
            return pyotp.TOTP(secret)
    except ValueError:
        pass
    raise ValueError("Invalid second factor configuration")


@dataclass(frozen=True)
class Challenge:
    """Hold only a password-verified identity and its original sign-in preference."""

    account: str
    remember: bool
    expires: int


class SignIns:
    """Coordinate short challenges and durable grants for the isolated HTTPS API."""

    def __init__(self, world, database, accounts, *, factors):
        """Install the sign-in tables and validate second-factor enrollment.

        Args:
            world: The dedicated client server.
            database: Session holding the world startup transaction.
            accounts: Registered IDs read in the same transaction.
            factors: External TOTP seeds indexed by local account.

        Raises:
            ValueError: A factor has no account, contains an invalid key or is missing.
        """
        self.world = world
        self.policy = world.settings.server.client
        self.accounts = accounts
        self.factors = {key: _factor(seed) for key, seed in factors.items()}
        if self.factors.keys() - self.accounts:
            raise ValueError("Unknown account in second factor configuration")
        self.lock = RLock()
        self.pending = {}
        self.attempts = {}
        devices.initialize(database)
        devices.enroll(database, self.factors)

    def _allow(self, key, now):
        """Count attempts in a bounded window before expensive password work.

        Args:
            key: Limit bucket for a known account, or the unknown-account bucket.
            now: Current Unix time in seconds.

        Returns:
            True if the caller may proceed in this window.
        """
        count, deadline = self.attempts.get(key, (0, 0))
        if now >= deadline:
            count, deadline = 0, now + self.policy.cooldown_seconds
        if count >= self.policy.attempt_limit:
            return False
        self.attempts[key] = count + 1, deadline
        return True

    def begin(self, body):
        """Authenticate a registered account and issue a grant or a challenge.

        Args:
            body: JSON object with account, password and optional remember flag.

        Returns:
            HTTP status and JSON reply. Challenges carry no access rights.
        """
        remember = body.get("remember", False)
        if body.keys() - {"account_id", "password", "remember"} or type(remember) is not bool:
            return 400, {"error": "invalid_request"}
        credentials = password_credentials(body)
        if not credentials:
            return 401, {"error": "invalid_credentials"}
        name, password = credentials
        now = int(self.world.clock())
        key = name if name in self.accounts else None
        with self.lock:
            if not self._allow(key, now):
                return 429, {"error": "too_many_attempts"}
        if key is None:
            password_hash(password, bytes(16))
            return 401, {"error": "invalid_credentials"}
        account = self.world.authenticate_password(name, password)
        if account is None:
            return 401, {"error": "invalid_credentials"}
        with self.lock:
            now = int(self.world.clock())
            if name in self.factors:
                self.pending = {k: v for k, v in self.pending.items() if v.expires > now}
                identifier = secrets.token_urlsafe(32)
                lifetime = self.policy.challenge_seconds
                self.pending[_digest(identifier)] = Challenge(name, remember, now + lifetime)
                return 202, {"challenge_id": identifier, "expires_in": lifetime}
            return self._issue(name, remember, now)

    def verify(self, body):
        """Finish a pending login with one unused time step for the same account.

        Args:
            body: Challenge and one code supplied by the authenticator.

        Returns:
            Status and session result, retryable refusal or expired challenge.
        """
        if body.keys() != {"challenge_id", "code"}:
            return 400, {"error": "invalid_request"}
        identifier = _digest(body["challenge_id"])
        code = body["code"]
        with self.lock:
            challenge = self.pending.get(identifier)
            now = int(self.world.clock())
            if challenge is None or now >= challenge.expires:
                self.pending.pop(identifier, None)
                return 401, {"error": "invalid_challenge"}
            name = challenge.account
            if not self._allow(("code", name), now):
                return 429, {"error": "too_many_attempts"}
            verifier = self.factors[name]
            if (
                not isinstance(code, str)
                or not re.fullmatch("[0-9]{6}", code)
                or not verifier.verify(code, for_time=datetime.fromtimestamp(now, timezone.utc))
            ):
                return 401, {"error": "invalid_code"}
            reply = self._issue(name, challenge.remember, now, step=now // verifier.interval)
            if reply[0] == 201:
                self.pending.pop(identifier)
            return reply

    def _issue(self, account, remember, now, step=None):
        """Commit sign-in and optional code consumption before reporting success.

        Args:
            account: Authenticated identity.
            remember: Whether the user requested continuation.
            now: Unix time.
            step: Verified TOTP time step if the account requires one.

        Returns:
            A session response or a refusal for an already consumed code.
        """
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32) if remember else None
        with self.world.transaction(write=True) as db:
            if step is not None and not devices.accept_step(db, account, step):
                return 401, {"error": "invalid_code"}
            devices.prune(db, now)
            devices.start(
                db,
                account,
                secrets.token_hex(16),
                _digest(access),
                now + self.policy.access_seconds,
                _digest(refresh),
                now + self.policy.refresh_seconds if remember else None,
            )
        self.attempts.pop(account, None)
        self.attempts.pop(("code", account), None)
        response = {"access_token": access, "expires_in": self.policy.access_seconds}
        if remember:
            response["refresh_token"] = refresh
        return 201, response

    def refresh(self, body):
        """Rotate one saved login without disturbing any independent login.

        Args:
            body: JSON object with exactly one refresh token.

        Returns:
            Replacement session grants or a refusal after expiry, reuse or logout.
        """
        if body.keys() != {"refresh_token"} or not isinstance(body["refresh_token"], str):
            return 400, {"error": "invalid_request"}
        previous = _digest(body["refresh_token"])
        if previous is None:
            return 401, {"error": "invalid_refresh"}
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.lock:
            now = int(self.world.clock())
            with self.world.transaction(write=True) as db:
                decision = devices.renew(
                    db,
                    previous,
                    _digest(access),
                    now + self.policy.access_seconds,
                    _digest(refresh),
                    now + self.policy.refresh_seconds,
                    now,
                )
            if decision is not None:
                self._active(decision.device, decision.account, renew=decision.accepted)
            if decision is None or not decision.accepted:
                return 401, {"error": "invalid_refresh"}
            return 200, {"access_token": access, "refresh_token": refresh, "expires_in": self.policy.access_seconds}

    def logout(self, token):
        """Withdraw only the authorized device's saved sign-in.

        Args:
            token: Current access token of the device.

        Returns:
            True after durable revocation, False when the caller is unknown.
        """
        with self.lock:
            with self.world.transaction(write=True) as db:
                revoked = devices.revoke(db, _digest(token), int(self.world.clock()))
            if revoked is None:
                return False
            self._active(*revoked, renew=False)
            return True

    def _active(self, device, account_id, *, renew):
        """Apply a committed change only to the socket owned by this device.

        Args:
            device: Internal sign-in ID, never the API bearer.
            account_id: Verified owner.
            renew: Extend the active play interval, otherwise disconnect it.
        """
        account = self.world.account_for_session(account_id)
        if account is not None:
            with account.lock:
                if account.token == device:
                    if renew:
                        account.deadline = monotonic() + self.policy.access_seconds
                    else:
                        self.world.select_online_role(account, None)
                        account.clear_session()

    def ticket(self, token):
        """Issue a one-use game ticket without changing the active connection.

        Args:
            token: Bearer from the HTTPS request.

        Returns:
            Status and a short ticket or an authorization or availability error.
        """
        with self.lock:
            now = int(self.world.clock())
            with self.world.transaction() as db:
                identity = devices.identify(db, _digest(token), now)
            if identity is None:
                return 401, {"error": "session_required"}
            if self.world.game is None:
                return 503, {"error": "game_unavailable"}
            account = self.world.local_account(identity.account)
            return 201, self.world.game.issue_ticket(account, identity=identity)

    def admit(self, account, device):
        """Recheck the sign-in under the account lock before handing over a game.

        The reader never takes the grant lock. A concurrent logout commits first
        and can then acquire the account lock to close only its own connection.

        Args:
            account: Locked local game account.
            device: Internal sign-in recorded at issuance of this one-use ticket.

        Returns:
            Whether the device still holds a valid grant for this game.
        """
        with self.world.transaction() as db:
            remaining = devices.remaining(db, device, account.id, int(self.world.clock()))
        if remaining <= 0:
            return False
        self.world.select_online_role(account, None)
        account.token = device
        account.deadline = monotonic() + remaining
        return True
