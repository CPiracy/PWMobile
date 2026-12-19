"""Persist independent sign-ins in the local world's SQLite transaction."""

from typing import NamedTuple

from sqlalchemy import ForeignKey, delete, insert, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.query import change_one, table_exists
from pwm.db.schema import ensure_tables


class Device(Base):
    """One sign-in, with only the digests of its current grants on disk."""

    __tablename__ = "client_devices"

    id: Mapped[str] = mapped_column(primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("registered_accounts.id", ondelete="CASCADE"))
    access: Mapped[bytes] = mapped_column(unique=True)
    access_until: Mapped[int]
    refresh: Mapped[bytes | None] = mapped_column(unique=True)
    refresh_until: Mapped[int | None]


class Spent(Base):
    """Recognize reuse until the previous refresh grant's own expiry."""

    __tablename__ = "client_spent_refresh"

    digest: Mapped[bytes] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("client_devices.id", ondelete="CASCADE"))
    expires: Mapped[int]


class Identity(NamedTuple):
    """Account and device authorized by an unexpired access grant."""

    device: str
    account: str
    expires: int


class Rotation(NamedTuple):
    """Sign-in whose current grant was rotated or revoked after reuse."""

    device: str
    account: str
    accepted: bool


def initialize(db):
    """Enable saved sign-ins only in worlds using the dedicated client API.

    Args:
        db: World session inside the startup transaction.
    """
    ensure_tables(db, Device, Spent)


def start(db, account, device, access, access_until, refresh, refresh_until):
    """Persist grants for a new sign-in without changing any other device.

    Args:
        db: Active write transaction.
        account: Authenticated registered account.
        device: Random internal sign-in identifier.
        access: Digest of the access token.
        access_until: Exclusive access expiry in Unix seconds.
        refresh: Digest of the refresh token or None for a transient login.
        refresh_until: Exclusive refresh expiry in Unix seconds or None.
    """
    change_one(
        db,
        insert(Device).values(
            id=device,
            account_id=account,
            access=access,
            access_until=access_until,
            refresh=refresh,
            refresh_until=refresh_until,
        ),
        "Sign-in was not recorded",
    )


def identify(db, access, now):
    """Resolve the current access grant without extending it.

    Args:
        db: Active world transaction.
        access: Digest of the supplied access token.
        now: Current Unix time in seconds.

    Returns:
        The authorized identity and expiry or None.
    """
    row = db.execute(
        select(Device.id, Device.account_id, Device.access_until).where(
            Device.access == access,
            Device.access_until > now,
        )
    ).one_or_none()
    return Identity(*row) if row else None


def revoke(db, access, now):
    """Delete one active sign-in and its refresh history.

    Args:
        db: Active write transaction.
        access: Digest of the supplied access token.
        now: Current Unix time in seconds.

    Returns:
        The sign-in and owner identifiers if authorization succeeded.
    """
    identity = identify(db, access, now)
    if identity is None:
        return None
    change_one(db, delete(Device).where(Device.id == identity.device), "Sign-out was not recorded")
    return identity.device, identity.account


def renew(db, previous, access, access_until, refresh, refresh_until, now):
    """Rotate a single remembered login under the world's write lock.

    A recycled digest can only revoke its own sign-in. Its refusal is a
    committed state change, so the caller must not raise inside the transaction.

    Args:
        db: Transaction with the writer reserved before the lookup.
        previous: Digest of the refresh token presented by the client.
        access: Digest of the replacement access token.
        access_until: Exclusive new access expiry in Unix seconds.
        refresh: Digest of the replacement refresh token.
        refresh_until: Exclusive new refresh expiry in Unix seconds.
        now: Current Unix time in seconds.

    Returns:
        The rotation decision or None for an unknown or expired grant.
    """
    device = db.scalar(select(Device).where(Device.refresh == previous, Device.refresh_until > now))
    if device is None:
        reused = db.scalar(select(Device).join(Spent).where(Spent.digest == previous, Spent.expires > now))
        if reused is None:
            return None
        change_one(db, delete(Device).where(Device.id == reused.id), "Sign-in was not revoked")
        return Rotation(reused.id, reused.account_id, False)
    change_one(
        db,
        insert(Spent).values(digest=previous, device_id=device.id, expires=device.refresh_until),
        "Sign-in history was not recorded",
    )
    change_one(
        db,
        update(Device)
        .where(Device.id == device.id)
        .values(access=access, access_until=access_until, refresh=refresh, refresh_until=refresh_until),
        "Sign-in was not renewed",
    )
    return Rotation(device.id, device.account_id, True)


def prune(db, now):
    """Remove obsolete grants while keeping any sign-in that can still renew.

    Args:
        db: Active write transaction.
        now: Current Unix time in seconds.
    """
    db.execute(delete(Spent).where(Spent.expires <= now))
    db.execute(
        delete(Device).where(Device.access_until <= now, Device.refresh_until.is_(None) | (Device.refresh_until <= now))
    )


class SecondFactor(Base):
    """Persist enrollment and replay protection, never the authenticator secret."""

    __tablename__ = "client_factors"

    account_id: Mapped[str] = mapped_column(ForeignKey("registered_accounts.id", ondelete="CASCADE"), primary_key=True)
    last_step: Mapped[int] = mapped_column(default=-1)


def enroll(db, accounts):
    """Enable externally managed second factors and refuse accidental removal.

    Args:
        db: World startup transaction.
        accounts: Account names with external authenticators.

    Raises:
        ValueError: A previously enrolled account no longer has a supplied factor.
    """
    ensure_tables(db, SecondFactor)
    enrolled = set(db.scalars(select(SecondFactor.account_id)))
    if enrolled.difference(accounts):
        raise ValueError("Missing second factor for an enrolled account")
    for account in set(accounts).difference(enrolled):
        db.execute(delete(Device).where(Device.account_id == account))
        if db.scalar(select(Device.id).where(Device.account_id == account).limit(1)) is not None:
            raise IntegrityError("Earlier sign-ins were not revoked")
        change_one(db, insert(SecondFactor).values(account_id=account), "Enrollment was not recorded")


def accept_step(db, account, step):
    """Consume a code at most once across challenges, devices and restarts.

    Args:
        db: Write transaction shared with sign-in.
        account: Enrolled local account.
        step: Verified authenticator time step.

    Returns:
        True if this account has not used the step or a later one.
    """
    enrollment = db.get(SecondFactor, account)
    if enrollment is None or step <= enrollment.last_step:
        return False
    change_one(
        db,
        update(SecondFactor).where(SecondFactor.account_id == account).values(last_step=step),
        "Verification was not recorded",
    )
    return True


def requires_factors(db):
    """Check enrollment before a diagnostic listener can serve password logins.

    Args:
        db: World startup transaction.

    Returns:
        True if any account requires verification by the dedicated client API.
    """
    return (
        table_exists(db, SecondFactor.__tablename__) and db.scalar(select(SecondFactor.account_id).limit(1)) is not None
    )


def remaining(db, device, account, now):
    """Check a ticket's device binding against durable state at game admission.

    Args:
        db: World read transaction.
        device: Sign-in that received the ticket.
        account: Account that must own the sign-in.
        now: Current Unix time in seconds.

    Returns:
        Remaining access seconds or zero when absent, revoked or expired.
    """
    deadline = db.scalar(select(Device.access_until).where(Device.id == device, Device.account_id == account))
    return max(0, deadline - now) if deadline is not None else 0
