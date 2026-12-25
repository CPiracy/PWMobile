#!/usr/bin/env python3
"""Run the local world over its loopback JSON API."""

import json
import re
import secrets
from collections import deque
from contextlib import contextmanager, suppress
from hashlib import pbkdf2_hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, RLock
from time import monotonic, time
from urllib.parse import parse_qsl

from pwm.config.models import Settings
from pwm.db import devices
from pwm.db import errors as storage_errors
from pwm.db import guild as guild_store
from pwm.db import mentoring as mentor_store
from pwm.db import party as party_store
from pwm.db.accounts import Accounts, initialize_accounts, open_database, owned_character
from pwm.db.transaction import transaction
from pwm.game import global_auction, global_battle_standings, global_world_time, local_mentor
from pwm.game import local_campaign as campaign
from pwm.game import local_friends as friends
from pwm.game import local_guild as guild
from pwm.game import local_partners as partners
from pwm.game import local_party as party
from pwm.game import local_round as rounds
from pwm.game import local_shared_instance as shared_instance
from pwm.game import local_trade as trade
from pwm.game.global_inventory import MAX_BAG_GUID, MAX_ITEM_INTEGER, positive_item_integer
from pwm.protocol.global_wire import close_game_socket

LOCALES = ("CN", "EN", "ES", "FR", "GER", "KR", "PT", "RU")
SESSION_SECONDS = 3600
BODY_LIMIT = 4096
SCENE_CHAT_HISTORY_LIMIT = 64
SCENE_CHAT_TEXT_LIMIT = 256
GROUP_SIGNAL_LENGTH = 64
GROUP_SIGNAL_SECONDS = 3
GROUP_SIGNAL_LIMIT = 32
PARTY_CHAT_ROUTE = "/world/party/chat"
GROUP_CHAT_ROUTES = (PARTY_CHAT_ROUTE, "/world/guild/chat")
GROUP_SIGNAL_ROUTE = "/world/party/signal"
INSTANCE_SIGNAL_ROUTE = "/world/party/instance/signal"
GUILD_SIGNAL_ROUTE = "/world/guild/signal"
SIGNAL_ROUTES = (GROUP_SIGNAL_ROUTE, INSTANCE_SIGNAL_ROUTE, GUILD_SIGNAL_ROUTE)
PARTNERSHIP_APPOINTMENT_ROUTE = "/world/partner/appointment"
DEFAULT_ACCOUNT = "local"
ACCOUNT_ID = re.compile(r"[A-Za-z0-9_-]{1,48}")
ACCESS_KEY = re.compile(r"[A-Za-z0-9_-]{32,128}")
PASSWORD_HASH_ITERATIONS = 600_000
SHARED_STORAGE_ROUTE = re.compile(r"/characters/([1-9][0-9]{0,9})/(account|guild)-storage")
EQUIPPED_CONTAINER_ROUTE = re.compile(r"/characters/([1-9][0-9]{0,9})/equipped-container")
REFINEMENT_ROUTE = re.compile(r"/characters/([1-9][0-9]{0,9})/refinement/([1-9][0-9]{0,18})")
PUBLIC_PARCEL_ROUTE = re.compile(r"/world/plots/public/([A-Za-z0-9_-]{1,64})")
GEM_SOCKET_ROUTE = re.compile(r"/characters/([1-9][0-9]{0,9})/gem-socket/([1-9][0-9]{0,18})")
MENTOR_ROUTE = re.compile(r"/characters/([1-9][0-9]{0,9})/mentor")
MERCHANT_OFFER_STATE = "/world/state?include=merchant_offer"
SYSTEM_MARKET_ROUTE = "/world/system-market"


class LocalAccount:
    def __init__(self, account_id, access_key=None):
        """Initialize an account's authentication and in-process game state.

        Args:
            account_id: Local account identifier.
            access_key: Optional key for a configured account.
        """
        self.id = account_id
        self.access_key = access_key
        self.lock = RLock()
        self.game_socket = None
        self.public_chat_deadlines = {}
        self.character_id = None
        self.signal_selections = {}
        self.practice_counter_buffs = {}
        self.clear_session()

    def clear_session(self):
        """Clear credentials, locale, and the game connection after deselecting the role."""
        self.token = ""
        self.deadline = 0
        self.locale = "EN"
        if self.game_socket is not None:
            close_game_socket(self.game_socket)
            self.game_socket = None


def account_profiles(access_key, credentials):
    if credentials is None:
        if not isinstance(access_key, str) or not ACCESS_KEY.fullmatch(access_key):
            raise ValueError("PWM_LAB_ACCESS_KEY must contain 32 to 128 URL-safe characters")
        credentials = {DEFAULT_ACCOUNT: access_key}
    if not isinstance(credentials, dict) or not credentials:
        raise ValueError("At least one account is required")
    if any(not isinstance(name, str) or not ACCOUNT_ID.fullmatch(name) for name in credentials):
        raise ValueError("Account ids must contain 1 to 48 URL-safe characters")
    if any(not isinstance(key, str) or not ACCESS_KEY.fullmatch(key) for key in credentials.values()):
        raise ValueError("Account keys must contain 32 to 128 URL-safe characters")
    if len(set(credentials.values())) != len(credentials):
        raise ValueError("Each account needs a distinct access key")
    return {name: LocalAccount(name, key) for name, key in credentials.items()}


def read_account_file(path):
    def unique_entries(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate account id in the accounts file")
        return result

    credentials = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_entries)
    if not isinstance(credentials, dict):
        raise ValueError("The accounts file must contain an object of account ids and keys")
    return credentials


def password_credentials(body):
    account_id, password = body.get("account_id"), body.get("password")
    if not isinstance(account_id, str) or not ACCOUNT_ID.fullmatch(account_id):
        return None
    if not isinstance(password, str) or not 12 <= len(password) <= 128 or not password.isprintable():
        return None
    return account_id, password


def password_hash(password, salt):
    return pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_HASH_ITERATIONS)


class WorldHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def bearer(self):
        values = self.headers.get_all("Authorization", [])
        if len(values) != 1 or not values[0].isascii():
            return ""
        scheme, _, token = values[0].partition(" ")
        return token if scheme.lower() == "bearer" else ""

    @contextmanager
    def account_session(self):
        """Check the current session and hold its account lock for the request.

        Yields:
            The authenticated account, or None after sending a 401 response.
        """
        token = self.bearer()
        account_id, separator, _ = token.partition(".")
        account = self.server.account_for_session(account_id) if separator else None
        if account is not None:
            with account.lock:
                if account.token and monotonic() < account.deadline and secrets.compare_digest(token, account.token):
                    yield account
                    return
        self.discard_denied_body()
        self.reply(401, {"error": "session_required"})
        yield None

    def declared_body_size(self):
        """Read a single decimal Content-Length header.

        Returns:
            The declared size in bytes, or None when the header is absent or invalid.
        """
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) == 1 and re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            return int(lengths[0])
        return None

    @property
    def body_limit(self):
        """Allow room for one-second Base64 voice clips on audio routes."""
        return 12_288 if self.path in ("/world/friends/inbox", *GROUP_CHAT_ROUTES) else BODY_LIMIT

    def handle_one_request(self):
        """Finish replying before draining a small oversized request.

        Closing a socket with an upload in flight can discard the 413 response.
        Drain only after the route has released its account lock. A client that
        sent headers alone can already read the error and close the connection.
        """
        self.too_large = False
        super().handle_one_request()
        if self.too_large:
            self.discard_denied_body(limit=2 * self.body_limit)

    def discard_denied_body(self, *, limit=None):
        """Consume a bounded rejected JSON POST before closing the connection.

        A connection may reset during close when the client is still sending
        a valid body. Use the existing socket timeout and skip bodies whose
        length is invalid or whose sender expects a response before sending.

        Args:
            limit: Maximum bytes to drain. Defaults to the route's normal size limit.
        """
        if (
            self.command != "POST"
            or self.headers.get_all("Expect")
            or self.headers.get_all("Transfer-Encoding")
            or len(self.headers.get_all("Content-Type", [])) != 1
            or self.headers.get_content_type() != "application/json"
        ):
            return
        size = self.declared_body_size()
        if limit is None:
            limit = self.body_limit
        if size is not None and 0 < size <= limit:
            with suppress(TimeoutError, ConnectionError):
                self.rfile.read(size)

    def read_body(self):
        """Read a bounded JSON object for a local world action.

        Returns:
            The request object, or None after replying with a validation error.
        """
        size = self.declared_body_size()
        if size is None:
            self.reply(400, {"error": "invalid_length"})
            return None
        if size > self.body_limit:
            self.too_large = True
            self.reply(413, {"error": "request_too_large"})
            return None
        if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
            self.reply(415, {"error": "expected_json"})
            return None
        raw = self.rfile.read(size)
        if len(raw) != size:
            self.reply(400, {"error": "incomplete_body"})
            return None
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            self.reply(400, {"error": "expected_json_object"})
            return None
        return body

    def do_GET(self):
        """Serve a read request on the local world API."""
        if self.path == "/bootstrap":
            self.reply(
                200,
                {
                    "api_version": 1,
                    "locales": LOCALES,
                    "world": "lab",
                    "resource_revision": campaign.REVISION,
                },
            )
        elif self.path == "/world/catalog":
            self.reply(200, campaign.public_catalog())
        elif self.path == SYSTEM_MARKET_ROUTE or self.path.startswith(SYSTEM_MARKET_ROUTE + "?"):
            self.system_market_view()
        elif self.path == "/world/chat":
            self.scene_chat()
        elif self.path == "/world/chat/nearby":
            self.nearby_chat()
        elif self.path in SIGNAL_ROUTES:
            self.group_signal()
        elif match := MENTOR_ROUTE.fullmatch(self.path):
            self.mentor_board(int(match[1]))
        elif match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/client-properties", self.path):
            self.client_properties(int(match[1]))
        elif match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/inventory(?:\?restore=([^&]*))?", self.path):
            self.inventory_snapshot(int(match[1]), match[2])
        elif match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/fate-charms", self.path):
            self.fate_charms(int(match[1]))
        elif match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/card-formation", self.path):
            self.card_formation(int(match[1]))
        elif match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/auction/history", self.path):
            self.auction_history(int(match[1]))
        elif match := SHARED_STORAGE_ROUTE.fullmatch(self.path):
            self.shared_storage(int(match[1]), match[2])
        elif match := EQUIPPED_CONTAINER_ROUTE.fullmatch(self.path):
            self.equipped_container(int(match[1]))
        elif match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/group-copy", self.path):
            self.group_copy(int(match[1]))
        elif match := REFINEMENT_ROUTE.fullmatch(self.path):
            self.refinement(int(match[1]), int(match[2]))
        elif match := GEM_SOCKET_ROUTE.fullmatch(self.path):
            self.gem_socket(int(match[1]), int(match[2]))
        elif match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/titles", self.path):
            self.role_titles(int(match[1]))
        elif self.path == "/world/matchmaking":
            self.matchmaking()
        elif self.path in {"/world/friends", "/world/friends/inbox"}:
            self.world_relationships(friends)
        elif self.path == "/world/friends/presence":
            self.friend_presence()
        elif self.path in {"/world/partner", PARTNERSHIP_APPOINTMENT_ROUTE}:
            self.world_relationships(partners)
        elif self.path in {"/world/round", "/world/round/leaderboard"}:
            self.world_round()
        elif self.path in {"/world/guild", "/world/guild/storage"}:
            self.world_guild()
        elif self.path in GROUP_CHAT_ROUTES:
            self.group_chat()
        elif self.path in {"/world/state", MERCHANT_OFFER_STATE}:
            self.world_state()
        elif self.path in {"/characters", "/world/party", "/world/daily-reward", "/world/trades", "/world/events"}:
            with self.account_session() as account:
                if account is None:
                    return
                if self.path == "/characters":
                    self.list_characters(account)
                else:
                    self.current_world(account)
        elif match := PUBLIC_PARCEL_ROUTE.fullmatch(self.path):
            self.public_parcel(match[1])
        elif self.path == "/world/plots/current":
            self.plot_snapshot()
        elif match := re.fullmatch(r"/world/plots/([1-9][0-9]{0,18})", self.path):
            self.plot_snapshot(int(match[1]))
        else:
            self.reply(404, {"error": "unknown_route"})

    def system_market_view(self):
        """Return the configured category index or one read-only catalogue page."""
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            catalog = game.system_market if game is not None else None
            if catalog is None:
                self.reply(404, {"error": "unknown_route"})
                return
            if self.path == SYSTEM_MARKET_ROUTE:
                self.reply(
                    200,
                    {
                        "page_size": catalog.page_size,
                        "categories": [
                            {"name": name, "page_count": catalog.page(name, 1).page_count}
                            for name in catalog.categories
                        ],
                    },
                )
                return
            query = self.path.partition("?")[2]
            try:
                if len(query) > BODY_LIMIT or re.search(r"%(?![0-9a-fA-F]{2})|#", query):
                    raise ValueError("Invalid query")
                fields = dict(
                    parse_qsl(query, keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=2)
                )
                if fields.keys() != {"category", "page"} or not re.fullmatch(r"[1-9][0-9]{0,9}", fields["page"]):
                    raise ValueError("Invalid page request")
                category, number = fields["category"], int(fields["page"])
                page = catalog.page(category, number)
            except ValueError:
                self.reply(400, {"error": "invalid_system_market_page"})
                return
        self.reply(200, {"category": category, "page": number, "page_count": page.page_count, "items": page.items})

    def list_characters(self, account):
        try:
            characters = self.server.account_store.characters(account.id)
        except storage_errors.Error:
            self.reply(503, {"error": "storage_unavailable"})
            return
        self.reply(200, {"characters": characters})

    def public_parcel(self, parcel_id, *, claim=False):
        """Claim a configured public parcel or enter as its owner.

        Args:
            parcel_id: Catalog identifier of the public parcel.
            claim: Whether to record the first owner's claim.
        """
        with self.account_session() as account:
            if account is None:
                return
            if claim and self.read_body() is None:
                return
            try:
                with self.server.transaction(write=claim) as database:
                    if claim:
                        result = campaign.claim_public_parcel(database, account.id, parcel_id)
                    else:
                        result = campaign.enter_public_parcel(database, account.id, parcel_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
            else:
                self.reply(200, result)

    def plot_snapshot(self, owner_id=None):
        """Return a layout to a selected owner or allowed guest role.

        Read the requested plot or the selected role's active visit without
        advancing the campaign. Check the plot's current permission in both cases.

        Args:
            owner_id: Character ID in the plot's URL, or None for the active visit.
        """
        with self.account_session() as account:
            if account is None:
                return
            if account.character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            if owner_id is not None and owner_id >= 2**63:
                self.reply(404, {"error": "plot_not_found"})
                return
            try:
                with self.server.transaction() as database:
                    self.owned_character(database, account, account.character_id)
                    now = int(self.server.clock())
                    if owner_id is None:
                        visitor = campaign.load(database, account.character_id, now)
                        owner_id = visitor.data.get("plot_visit_owner")
                        campaign.require(owner_id is not None, "plot_not_entered", 404)
                    game = campaign.load(database, owner_id, now)
                    result = game.plot_view(owner_id, account.character_id)
                    if self.server.plot_presence:
                        guests = game.data.get("plot", {}).get("guests", ())
                        online_guests = self.server.online_role_ids().intersection(guests)
                        result["presence"] = {
                            "guest_role_ids": [
                                guest_id
                                for guest_id in sorted(online_guests)
                                if campaign.load(database, guest_id, now).data.get("plot_visit_owner") == owner_id
                            ]
                        }
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(200, result)

    def client_properties(self, role_id):
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if game is None:
                self.reply(404, {"error": "character_not_found"})
                return
            try:
                properties = game.client_properties(account.id, role_id)
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
        if properties is None:
            self.reply(404, {"error": "character_not_found"})
        else:
            self.reply(200, properties)

    def fate_charms(self, role_id, *, update=False):
        """Handle a read or a change to the selected role's loadout.

        Args:
            role_id: Requested character ID.
            update: Whether to read an action from the request body.
        """
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if game is None:
                self.reply(404, {"error": "fate_charms_unavailable"})
                return
            body = self.read_body() if update else None
            if update and body is None:
                return
            try:
                state = game.fate_charm_state(account, role_id, body)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
            else:
                self.reply(200, state)

    def card_formation(self, role_id, *, upgrade=False):
        """Read or upgrade the authenticated role's authored card.

        Args:
            role_id: Role identified by the request path.
            upgrade: Whether to spend the configured material on the one-rank upgrade.
        """
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if game is None:
                self.reply(404, {"error": "card_formation_unavailable"})
                return
            body = self.read_body() if upgrade else None
            if upgrade and body is None:
                return
            if upgrade and body != {"action": "upgrade"}:
                self.reply(400, {"error": "invalid_card_upgrade_request"})
                return
            try:
                state = game.card_formation_state(account, role_id, upgrade=upgrade)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
            else:
                self.reply(200, state)

    def inventory_snapshot(self, role_id, restore):
        """Send the authenticated role's filtered or complete backpack view.

        Args:
            role_id: Role from the requested inventory route.
            restore: Optional restoration resource filter from the request.
        """
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if game is None:
                self.reply(404, {"error": "inventory_unavailable"})
                return
            try:
                inventory = game.inventory_snapshot(account.id, role_id, restore)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(200, inventory)

    def change_inventory_stack(self, role_id):
        """Organize an owned backpack through the local JSON API.

        Args:
            role_id: Role whose backpack contains the source and destination.
        """
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if game is None:
                self.reply(404, {"error": "inventory_unavailable"})
                return
            body = self.read_body()
            if body is None:
                return
            action, key = body.get("action"), body.get("request_id")
            guid, destination_guid = body.get("guid"), body.get("destination_guid")
            quantity, destination_slot = body.get("quantity"), body.get("destination_slot")
            arguments = {
                "exchange": ("run_id", "item_id"),
                "move": ("guid", "destination_slot"),
                "split": ("guid", "quantity", "destination_slot"),
                "merge": ("guid", "destination_guid"),
                "sort": (),
            }
            fields = arguments.get(action) if isinstance(action, str) else None
            if (
                fields is None
                or body.keys() != {"action", "request_id", *fields}
                or not isinstance(key, str)
                or not campaign.ID_PATTERN.fullmatch(key)
                or (action == "exchange" and not all(positive_item_integer(body[k]) for k in fields))
                or (action not in ("sort", "exchange") and (type(guid) is not int or not 0 < guid <= MAX_BAG_GUID))
                or (
                    action == "merge"
                    and (type(destination_guid) is not int or not 0 < destination_guid <= MAX_BAG_GUID)
                )
                or (action == "split" and not positive_item_integer(quantity))
                or (
                    action in ("move", "split")
                    and (type(destination_slot) is not int or not 0 <= destination_slot < MAX_ITEM_INTEGER)
                )
            ):
                error = action if fields is not None else "split"
                self.reply(400, {"error": f"invalid_inventory_{error}"})
                return
            try:
                state = game.change_inventory_stack(account, role_id, key, action, *(body[name] for name in fields))
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
            else:
                self.reply(200, state)

    def account_from_password(self):
        body = self.read_body()
        if body is None:
            return None
        credentials = password_credentials(body)
        try:
            account = self.server.authenticate_password(*credentials) if credentials else None
        except storage_errors.Error:
            self.reply(503, {"error": "storage_unavailable"})
            return None
        if account is None:
            self.reply(401, {"error": "invalid_credentials"})
        return account

    def open_session(self):
        if "Authorization" not in self.headers and self.headers.get_content_type() == "application/json":
            account = self.account_from_password()
        else:
            key = self.bearer()
            account = next(
                (
                    profile
                    for profile in self.server.configured_accounts.values()
                    if secrets.compare_digest(key, profile.access_key)
                ),
                None,
            )
            if account is None:
                self.reply(401, {"error": "invalid_access_key"})
        if account is None:
            return
        with account.lock:
            self.server.select_online_role(account, None)
            account.clear_session()
            account.token = f"{account.id}.{secrets.token_urlsafe(32)}"
            account.deadline = monotonic() + SESSION_SECONDS
            self.reply(201, {"account_id": account.id, "token": account.token, "expires_in": SESSION_SECONDS})

    def register_account(self):
        body = self.read_body()
        if body is None:
            return
        credentials = password_credentials(body)
        if credentials is None:
            self.reply(400, {"error": "invalid_account_credentials"})
            return
        account_id, password = credentials
        try:
            created = self.server.create_account(account_id, password)
        except storage_errors.Error:
            self.reply(503, {"error": "storage_unavailable"})
            return
        if not created:
            self.reply(409, {"error": "account_id_in_use"})
            return
        self.reply(201, {"account_id": account_id})

    def do_DELETE(self):
        """Sign out the current session and withdraw its selected role from matchmaking."""
        if self.path != "/session":
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is not None:
                if (role_id := account.character_id) is not None:
                    with self.server.team_lock:
                        party.cancel_matchmaking(self.server.matchmaking_queue, role_id)
                self.server.select_online_role(account, None)
                account.clear_session()
                self.reply(200, {"status": "signed_out"})

    def do_POST(self):
        """Route local account and world mutations."""
        if match := PUBLIC_PARCEL_ROUTE.fullmatch(self.path):
            self.public_parcel(match[1], claim=True)
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/titles", self.path):
            self.role_titles(int(match[1]), update=True)
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/mail/send", self.path):
            self.send_mail_attachment(int(match[1]))
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/group-copy/reward", self.path):
            self.group_copy_reward(int(match[1]))
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/auction/buyout", self.path):
            self.buy_out_auction(int(match[1]))
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/auction/test-bids", self.path):
            self.test_bid_action(int(match[1]))
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/wallet/(vouchers|test-recharges)", self.path):
            self.test_wallet_action(int(match[1]), voucher=match[2] == "vouchers")
            return
        if self.path == "/session":
            self.open_session()
            return
        if self.path == "/accounts" and self.server.allow_registration:
            self.register_account()
            return
        if self.path == "/world/matchmaking":
            self.matchmaking(update=True)
            return
        if self.path in {"/world/friends", "/world/friends/inbox"}:
            self.world_relationships(friends, update=True)
            return
        if self.path in {"/world/partner", PARTNERSHIP_APPOINTMENT_ROUTE}:
            self.world_relationships(partners, update=True)
            return
        if self.path == "/world/guild":
            self.world_guild(update=True)
            return
        if self.path == "/world/round":
            self.world_round(update=True)
            return
        if self.path in GROUP_CHAT_ROUTES:
            self.group_chat(publish=True)
            return
        if self.path == "/game/tickets" and self.server.game is not None:
            with self.account_session() as account:
                if account is not None and self.read_body() is not None:
                    self.reply(201, self.server.game.issue_ticket(account))
            return
        if self.path == "/world/chat":
            self.scene_chat(publish=True)
            return
        if self.path == "/world/chat/nearby":
            self.nearby_chat(publish=True)
            return
        if self.path in SIGNAL_ROUTES:
            self.group_signal(update=True)
            return
        if match := SHARED_STORAGE_ROUTE.fullmatch(self.path):
            self.shared_storage(int(match[1]), match[2], write=True)
            return
        if match := EQUIPPED_CONTAINER_ROUTE.fullmatch(self.path):
            self.equipped_container(int(match[1]), write=True)
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/inventory", self.path):
            self.change_inventory_stack(int(match[1]))
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/fate-charms", self.path):
            self.fate_charms(int(match[1]), update=True)
            return
        if match := re.fullmatch(r"/characters/([1-9][0-9]{0,9})/card-formation", self.path):
            self.card_formation(int(match[1]), upgrade=True)
            return
        if match := REFINEMENT_ROUTE.fullmatch(self.path):
            self.refinement(int(match[1]), int(match[2]), improve=True)
            return
        if match := GEM_SOCKET_ROUTE.fullmatch(self.path):
            self.gem_socket(int(match[1]), int(match[2]), install=True)
            return
        if match := MENTOR_ROUTE.fullmatch(self.path):
            self.mentor_board(int(match[1]), update=True)
            return
        if self.path not in {"/characters", "/world/enter", "/world/interact", "/world/action", "/world/party"}:
            self.discard_denied_body()
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is not None and (body := self.read_body()) is not None:
                self.apply_request(account, body)

    def mentor_board(self, role_id, *, update=False):
        """Serve the opted-in local apprenticeship board for an owned role."""
        game = self.server.game
        policy = self.server.settings.game.mentor
        if game is None or policy is None:
            if update:
                self.discard_denied_body()
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is None:
                return
            body = self.read_body() if update else None
            if update and body is None:
                return
            try:
                with self.server.transaction(write=update) as database:
                    result = local_mentor.apply(database, game, policy, account.id, role_id, body)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            if update and body["action"] == "enroll":
                peer = game.active_handler(account, role_id)
                player = peer.scene_player if peer is not None else None
                if player is not None and player.role["id"] == role_id:
                    accepted = next(row for row in result["offers"] if row["id"] == body["offer_id"])
                    with suppress(OSError, storage_errors.Error):
                        peer.publish_mission_acceptance(
                            game.missions[accepted["mission_id"]],
                            expected_player=player,
                        )
            self.reply(200, result)

    def equipped_container(self, role_id, *, write=False):
        """Serve the local authored container snapshot and whole-stack operations."""
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if game is None:
                self.reply(404, {"error": "equipped_container_unavailable"})
                return
            operation = None
            if write:
                body = self.read_body()
                if body is None:
                    return
                action, guid = body.get("action"), body.get("guid")
                if (
                    body.keys() != {"action", "guid"}
                    or action not in ("equip", "unequip", "deposit", "withdraw")
                    or type(guid) is not int
                    or not 0 < guid <= MAX_BAG_GUID
                ):
                    self.reply(400, {"error": "invalid_equipped_container_request"})
                    return
                operation = (action, guid)
            try:
                state = game.equipped_container_state(account, role_id, operation=operation)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
            else:
                self.reply(200, state)

    def group_copy(self, role_id):
        """Return the authored shared-copy outcome for an owned role.

        Args:
            role_id: Character used to resolve the saved room assignment.
        """
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            try:
                result = game.group_copy_result(account.id, role_id) if game is not None else None
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            if result is None:
                self.reply(404, {"error": "group_copy_unavailable"})
            else:
                self.reply(200, result)

    def group_copy_reward(self, role_id):
        """Claim the selected role's completed authored-copy reward.

        The game checks the authored participant list and saved shared result
        before committing the backpack item and claim receipt together.

        Args:
            role_id: Character used to resolve the saved room assignment.
        """
        with self.account_session() as account:
            if account is None:
                return
            body = self.read_body()
            if body is None:
                return
            if body:
                self.reply(400, {"error": "invalid_group_copy_reward_request"})
                return
            game = self.server.game
            if game is None:
                self.reply(404, {"error": "group_copy_reward_unavailable"})
                return
            try:
                status, result = game.claim_group_copy_reward(account, role_id)
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(status, result)

    def shared_storage(self, role_id, scope, *, write=False):
        """Serve an authenticated storage snapshot or stack transfer.

        Args:
            role_id: Role whose bag is involved in the request.
            scope: Account or guild storage selected by the route.
            write: Whether the request contains a transfer.
        """
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if getattr(game, f"{scope}_storage_slots", None) is None:
                self.reply(404, {"error": f"{scope}_storage_unavailable"})
                return
            transfer = None
            if write:
                body = self.read_body()
                if body is None:
                    return
                action, guid = body.get("action"), body.get("guid")
                if (
                    body.keys() != {"action", "guid"}
                    or action not in ("deposit", "withdraw")
                    or type(guid) is not int
                    or not 0 < guid < 2**63
                ):
                    self.reply(400, {"error": f"invalid_{scope}_storage_request"})
                    return
                transfer = (action == "deposit", guid)
            try:
                state = game.shared_storage_state(account, role_id, transfer=transfer, guild=scope == "guild")
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
            else:
                self.reply(200, state)

    def refinement(self, role_id, guid, *, improve=False):
        """Read or change an authored refinement through the local HTTP API.

        Args:
            role_id: Role identified in the authenticated request.
            guid: Existing item instance identified in the route.
            improve: Whether this POST can upgrade, run an auto order, or transfer the refinement.
        """
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if game is None:
                self.reply(404, {"error": "refinement_unavailable"})
                return
            body = self.read_body() if improve else {}
            if body is None:
                return
            auto = "target_level" in body
            if body:
                operation = "target_level" if auto else "destination_guid"
                value, key = body.get(operation), body.get("request_id")
                if (
                    body.keys() != {operation, "request_id"}
                    or guid > MAX_BAG_GUID
                    or not isinstance(key, str)
                    or not campaign.ID_PATTERN.fullmatch(key)
                ):
                    self.reply(400, {"error": "invalid_refinement_request"})
                    return
                if auto and not positive_item_integer(value):
                    self.reply(400, {"error": "invalid_refinement_target_level"})
                    return
                if not auto and (type(value) is not int or not 1 <= value <= MAX_BAG_GUID or guid == value):
                    self.reply(400, {"error": "invalid_refinement_request"})
                    return
            try:
                if auto:
                    state = game.item_refinement(account, role_id, guid, auto_order=(value, key))
                elif body:
                    state = game.transfer_item_refinement(account, role_id, guid, value, key)
                else:
                    state = game.item_refinement(account, role_id, guid, improve=improve)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(200, state)

    def gem_socket(self, role_id, guid, *, install=False):
        """Serve the authenticated socket state or accept a single gem order.

        Args:
            role_id: Role identified in the authenticated request.
            guid: Target equipment instance identified in the route.
            install: Whether to fill the socket with the requested gem.
        """
        with self.account_session() as account:
            if account is None:
                return
            game = self.server.game
            if game is None or game.gem_socket is None:
                self.reply(404, {"error": "gem_socket_unavailable"})
                return
            gem_guid = None
            if install:
                body = self.read_body()
                if body is None:
                    return
                gem_guid = body.get("gem_guid")
                if body.keys() != {"gem_guid"} or type(gem_guid) is not int or not 0 < gem_guid <= MAX_BAG_GUID:
                    self.reply(400, {"error": "invalid_gem_socket_request"})
                    return
            try:
                state = game.item_gem_socket(account, role_id, guid, gem_guid=gem_guid)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
            else:
                self.reply(200, state)

    def role_titles(self, role_id, *, update=False):
        """Serve the role's titles or update its displayed title.

        Args:
            role_id: Role identified by the local route.
            update: Whether to read and persist the requested choice.
        """
        game = self.server.game
        if game is None:
            self.reply(404, {"error": "titles_unavailable"})
            return
        with self.account_session() as account:
            if account is None:
                return
            body = self.read_body() if update else None
            if update and body is None:
                return
            try:
                state = game.role_title_state(account, role_id, body)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(200, state)

    def send_mail_attachment(self, role_id):
        """Send a backpack stack or silver for the authenticated role.

        Replay a completed request through the same local route.

        Args:
            role_id: Sending role identified by the local route.
        """
        game = self.server.game
        if game is None or game.mail is None:
            self.reply(404, {"error": "mail_unavailable"})
            return
        with self.account_session() as account:
            if account is None or (body := self.read_body()) is None:
                return
            try:
                receipt = game.send_mail_attachment(account, role_id, body)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(200, receipt)

    def auction_history(self, role_id):
        """Return settled fixed-price sales for the authenticated role.

        Args:
            role_id: Character named in the local history route.
        """
        game = self.server.game
        if game is None or game.auction is None or game.auction.buyout_starting_balance is None:
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is None:
                return
            try:
                with self.server.transaction() as database:
                    self.owned_character(database, account, role_id)
                    sales = global_auction.sale_history(database, role_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
        self.reply(200, {"sales": sales})

    def buy_out_auction(self, role_id):
        """Purchase an offered lot for the role in the authenticated session.

        Args:
            role_id: Buyer role identified by the local route.
        """
        game = self.server.game
        if game is None or game.auction is None or game.auction.buyout_starting_balance is None:
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is None or (body := self.read_body()) is None:
                return
            try:
                receipt = game.buy_out_auction(account, role_id, body.get("lot_id"), body.get("price"))
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
        self.reply(200, receipt)

    def test_wallet_action(self, role_id, *, voucher):
        """Apply a local voucher or a test checkout action for the role.

        Args:
            role_id: Game role to credit.
            voucher: Whether to use the one-step voucher route.
        """
        game = self.server.game
        if game is None or (game.vouchers if voucher else game.test_recharges) is None:
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is None or (body := self.read_body()) is None:
                return
            try:
                if voucher:
                    receipt = game.redeem_voucher(account, role_id, body.get("code"))
                else:
                    receipt = game.apply_test_recharge(account, role_id, body)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
        self.reply(200, receipt)

    def test_bid_action(self, role_id):
        """Handle synthetic bidding actions for the authenticated role.

        Args:
            role_id: ID of the game role acting on a test lot.
        """
        game = self.server.game
        if game is None or game.test_bid_credits is None:
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is None or (body := self.read_body()) is None:
                return
            try:
                result = game.test_bid_action(account, role_id, body)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
        self.reply(200, result)

    def apply_request(self, account, body):
        try:
            if self.path == "/characters":
                self.create_character(account, body.get("name"))
                return
            character_id = body.get("character_id")
            if type(character_id) is not int or not 0 < character_id < 2**63:
                self.reply(400, {"error": "invalid_character_id"})
            elif self.path == "/world/enter":
                self.enter_world(account, character_id, body.get("locale"), body.get("resource_revision"))
            elif account.character_id != character_id:
                self.reply(409, {"error": "enter_world_first"})
            elif self.path == "/world/interact":
                self.interact(account, character_id, body.get("npc_id"))
            elif self.path == "/world/party":
                self.reply(200, self.party_state(account, body))
            else:
                self.world_action(account, character_id, body)
        except campaign.RuleError as error:
            self.reply(error.status, {"error": str(error)})
        except storage_errors.Error:
            self.reply(503, {"error": "storage_unavailable"})

    def create_character(self, account, name):
        try:
            with self.server.account_store.new_character(account.id, name) as (character, _):
                pass
        except ValueError:
            self.reply(400, {"error": "invalid_name"})
            return
        except storage_errors.IntegrityError:
            self.reply(409, {"error": "name_in_use"})
            return
        self.reply(201, character)

    def owned_character(self, database, account, character_id):
        """Return the campaign identity visible to the authenticated account."""
        character = owned_character(database, account.id, character_id)
        if character is None:
            raise campaign.RuleError("character_not_found", 404)
        return character

    def enter_world(self, account, character_id, locale, revision):
        """Select an owned role and the locale for its HTTP campaign responses.

        Args:
            account: Authenticated account that owns the requested role.
            character_id: Role to enter.
            locale: Requested locale advertised by the HTTP service.
            revision: Optional expected resource revision.
        """
        if locale not in LOCALES:
            self.reply(400, {"error": "unsupported_locale"})
            return
        if revision is not None and revision != campaign.REVISION:
            self.reply(409, {"error": "resource_revision_mismatch", "resource_revision": campaign.REVISION})
            return
        character, game = self.read_campaign(account, character_id, entering_world=True)
        view = game.view(locale=locale)
        self.server.select_online_role(account, character_id)
        account.locale = locale
        self.reply(
            200,
            {
                "character": dict(character),
                "locale": locale,
                "world": "lab",
                "scene": view["scene"],
                "spawn": view["position"],
                "npcs": view["npcs"],
                "quest": {"id": campaign.INTRO_QUEST_ID, "complete": game.guided},
                "campaign": view,
            },
        )

    def current_world(self, account):
        """Return the requested state for the account's selected character.

        Args:
            account: Authenticated account that selected the character.
        """
        if account.character_id is None:
            self.reply(409, {"error": "enter_world_first"})
            return
        try:
            if self.path == "/world/party":
                result = self.party_state(account)
            elif self.path == "/world/trades":
                with self.server.transaction() as database:
                    self.owned_character(database, account, account.character_id)
                    result = {"trades": trade.snapshot(database, account.character_id, int(self.server.clock()))}
            else:
                _, game = self.read_campaign(account, account.character_id)
                if self.path == "/world/daily-reward":
                    result = {"daily_reward": game.daily_reward_status(), "activeness": game.activeness_status()}
                else:
                    result = {"events": game.events_view()}
        except campaign.RuleError as error:
            self.reply(error.status, {"error": str(error)})
            return
        except storage_errors.Error:
            self.reply(503, {"error": "storage_unavailable"})
            return
        self.reply(200, result)

    def world_state(self):
        """Show the selected role and its online peers' summoned companions."""
        with self.account_session() as account:
            if account is None:
                return
            if account.character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            try:
                _, game = self.read_campaign(account, account.character_id, include_party_companions=True)
                locale = account.locale
                practice_pet = None
                if self.path == "/world/state" and campaign.CONTENT.get("practice_pet_skill_books"):
                    with self.server.transaction() as database:
                        practice_pet = campaign.practice_pet_skill_view(database, account.character_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
        view = game.view(locale=locale)
        if game.party_companions:
            view["party_companions"] = game.party_companions
        result = {"campaign": view}
        if practice_pet is not None:
            result["practice_pet"] = practice_pet
        if self.path == MERCHANT_OFFER_STATE and (offer := game.merchant_offer_view()):
            result["merchant_offer"] = offer
        self.reply(200, result)

    def friend_presence(self):
        """List confirmed friends whose character is active in a local session.

        Release the viewer's account lock before reading other accounts.
        """
        with self.account_session() as account:
            if account is None:
                return
            character_id = account.character_id
            if character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            try:
                with self.server.transaction() as database:
                    self.owned_character(database, account, character_id)
                    confirmed = friends.snapshot(database, character_id)["friends"]
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
        online = self.server.online_role_ids() if confirmed else set()
        self.reply(200, {"online": [friend for friend in confirmed if friend["id"] in online]})

    def world_relationships(self, relationships, *, update=False):
        """Serve relationships or the inbox for the selected local character.

        Share the authentication and transaction for relationship actions
        that mutate the same world database.

        Args:
            relationships: Local friendship or partnership storage module.
            update: Whether to read and apply an action from JSON.
        """
        appointment = self.path == PARTNERSHIP_APPOINTMENT_ROUTE
        if appointment and self.server.partnership_appointment is None:
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is None:
                return
            character_id = account.character_id
            if character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            body = self.read_body() if update else None
            if update and body is None:
                return
            try:
                with self.server.transaction(write=update) as database:
                    self.owned_character(database, account, character_id)
                    if self.path == "/world/friends/inbox":
                        result = (
                            {"messages": friends.inbox(database, character_id)}
                            if body is None
                            else friends.send_message(database, character_id, body)
                        )
                    elif appointment:
                        result = {
                            "slot": partners.appointment(
                                database,
                                character_id,
                                self.server.clock(),
                                self.server.partnership_appointment,
                                body,
                            )
                        }
                    elif relationships is partners:
                        now = self.server.clock()
                        if body is not None:
                            partners.apply(
                                database, character_id, account.id, body, now, self.server.partnership_proposal_seconds
                            )
                        result = partners.snapshot(database, character_id, now)
                    else:
                        if body is not None:
                            relationships.apply(database, character_id, account.id, body)
                        result = relationships.snapshot(database, character_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            if self.path == "/world/friends" and body is not None and body.get("action") == "block":
                self.server.discard_blocked_voice(account, character_id, body["target"])
            self.reply(200, result)

    def group_chat(self, *, publish=False):
        """Read or publish a short message in the current guild or party.

        Guild history is shared by current members. Party messages belong to
        the memberships present at send time, even across a leadership change.
        Each reader's current block list filters both text and recordings.

        Args:
            publish: Whether to read a message from the request and publish it.
        """
        with self.account_session() as account:
            if account is None:
                return
            character_id = account.character_id
            if character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            if publish:
                body = self.read_body()
                if body is None:
                    return
                if body.keys() == {"text"}:
                    raw = body.get("text")
                    text = raw.strip() if isinstance(raw, str) else ""
                    if not 1 <= len(text) <= SCENE_CHAT_TEXT_LIMIT or not text.isprintable():
                        self.reply(400, {"error": "invalid_chat_text"})
                        return
                    content = {"text": text}
                elif body.keys() == {"pcm_u8"}:
                    try:
                        friends.validate_pcm_u8(body["pcm_u8"])
                    except ValueError:
                        self.reply(400, {"error": "invalid_chat_audio"})
                        return
                    content = {"audio": {"pcm_u8": body["pcm_u8"], "sample_rate_hz": 8_000}}
                else:
                    self.reply(400, {"error": "invalid_chat_message"})
                    return
            try:
                in_party = self.path == PARTY_CHAT_ROUTE
                lock = self.server.team_lock if in_party else self.server.guild_chat_lock
                with lock, self.server.transaction() as database:
                    character = self.owned_character(database, account, character_id)
                    if in_party:
                        membership = party.party_for(database, character_id)
                        campaign.require(membership is not None, "party_membership_required", 403)
                        history = self.server.party_chat_history
                        reader = membership["membership_id"]
                    else:
                        membership = guild.membership(database, character_id)
                        campaign.require(membership is not None, "guild_membership_required", 403)
                        history = self.server.guild_chat_history
                        reader = membership["id"]
                    if publish:
                        message = {"author": dict(character)} | content
                        audience = {reader}
                        if in_party or "audio" in content:
                            message["id"] = secrets.token_hex(16)
                        if in_party:
                            audience = {member for _, member in party_store.member_ids(database, membership["id"])}
                        history.append((audience, message))
                        result = {"message": message}
                    else:
                        blocked = friends.blocked_chat_sender_ids(database, character_id)
                        result = {
                            "messages": [
                                message
                                for audience, message in history
                                if reader in audience and message["author"]["id"] not in blocked
                            ]
                        }
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(201 if publish else 200, result)

    def group_signal(self, *, update=False):
        """Read or exchange short PCM samples for selected party or guild roles.

        Check membership in the same transaction that chooses an audience so
        a session change or leaving the party cannot revive a previous opt-in.

        Args:
            update: Whether to read an opt-in change or sample from the request.
        """
        with self.account_session() as account:
            if account is None:
                return
            body = self.read_body() if update else {}
            if body is None:
                return
            receive_only = body.keys() == {"receive_only"} and body["receive_only"] is True
            enabled = True if receive_only else body.get("enabled")
            samples = body.get("samples")
            after = body.get("after")
            if update and not (
                body.keys() == {"after"}
                and isinstance(after, str)
                and re.fullmatch(r"(?:[0-9a-f]{32})?", after)
                or receive_only
                or body.keys() == {"enabled"}
                and type(enabled) is bool
                or body.keys() == {"samples"}
                and isinstance(samples, list)
                and len(samples) == GROUP_SIGNAL_LENGTH
                and all(type(value) is int and 0 <= value <= 255 for value in samples)
            ):
                self.reply(400, {"error": "invalid_group_signal"})
                return
            try:
                campaign.require(account.character_id is not None, "enter_world_first")
                peers = (
                    self.server.game.team_peers()
                    if self.path == INSTANCE_SIGNAL_ROUTE and self.server.game is not None
                    else {}
                )
                with self.server.transaction(write=True) as database:
                    self.owned_character(database, account, account.character_id)
                    if self.path == GUILD_SIGNAL_ROUTE:
                        membership = guild.membership(database, account.character_id)
                        campaign.require(membership is not None, "guild_membership_required", 403)
                    else:
                        membership = party.party_for(database, account.character_id)
                        campaign.require(membership is not None, "party_membership_required", 403)
                    result = self.server.exchange_group_signal(
                        database,
                        account,
                        membership,
                        self.path,
                        enabled,
                        samples,
                        receive_only=receive_only,
                        after=after,
                        peers=peers,
                    )
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(201 if samples is not None else 200, result)

    def nearby_chat(self, *, publish=False):
        """Publish or read local text for the account's confirmed game role.

        A reader must have been eligible at publication and still be in reach
        during the same confirmed scene entry when reading the message.
        The reader sees only authors absent from their saved block list.

        Args:
            publish: Whether to read text from the request and enqueue a message.
        """
        game = self.server.game
        if game is None or game.nearby_chat_radius is None:
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is None:
                return
            if publish:
                if (body := self.read_body()) is None:
                    return
                if body.keys() != {"text"}:
                    self.reply(400, {"error": "invalid_chat_request"})
                    return
                raw = body["text"]
                text = raw.strip() if isinstance(raw, str) else ""
                if not 1 <= len(text) <= SCENE_CHAT_TEXT_LIMIT or not text.isprintable():
                    self.reply(400, {"error": "invalid_chat_text"})
                    return
            with self.server.scene_chat_lock:
                reachable = game.nearby_chat_audience(account)
                if reachable is not None:
                    player, audience = reachable
                    history = self.server.nearby_chat_history
                    if publish:
                        author = {key: player.role[key] for key in ("id", "name")}
                        message = {"author": author, "text": text}
                        history.append((player, audience, message))
                        result = {"message": message}
                    else:
                        with self.server.transaction() as database:
                            blocked = friends.blocked_chat_sender_ids(database, player.role["id"])
                        result = {
                            "messages": [
                                message
                                for author, recipients, message in history
                                if player in recipients and author in audience and author.role["id"] not in blocked
                            ]
                        }
        if reachable is None:
            self.reply(409, {"error": "scene_not_confirmed"})
        else:
            self.reply(201 if publish else 200, result)

    def world_guild(self, *, update=False):
        """Show the selected guild's state or storage, or apply a guild action.

        Membership changes use the world clock in the action transaction.

        Args:
            update: Whether to read and apply a guild action from JSON.
        """
        with self.account_session() as account:
            if account is None:
                return
            character_id = account.character_id
            if character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            body = self.read_body() if update else None
            if update and body is None:
                return
            try:
                with self.server.transaction(write=update) as database:
                    self.owned_character(database, account, character_id)
                    if body is not None:
                        guild.apply(database, character_id, account.id, body, clock=self.server.clock)
                    if self.path == "/world/guild/storage":
                        result = guild.storage_view(database, character_id, campaign.GUILD_STORAGE_ITEM)
                    else:
                        result = guild.snapshot(database, character_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            if self.server.game is not None and body is not None and body["action"] in ("create", "accept", "leave"):
                membership = result["guild"]
                self.server.game.sync_guild_chat_membership(
                    account,
                    character_id,
                    membership["id"] if membership is not None else None,
                )
            self.reply(200, result)

    def matchmaking(self, *, update=False):
        """Serve the selected role's status or queue request.

        Hold the team lock from before the transaction until the committed
        membership and its queue changes can be observed together.

        Args:
            update: Whether to apply the request body before reading status.
        """
        with self.account_session() as account:
            if account is None:
                return
            character_id = account.character_id
            if character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            body = self.read_body() if update else None
            if update and body is None:
                return
            try:
                with self.server.team_lock:
                    queue = self.server.matchmaking_queue
                    with self.server.transaction(write=update) as database:
                        self.owned_character(database, account, character_id)
                        now = int(self.server.clock())
                        if update:
                            queue = queue.copy()
                            party.update_matchmaking(
                                database, queue, character_id, account.id, now, body, scenes=campaign.CONTENT["scenes"]
                            )
                        result = party.matchmaking_status(database, queue, character_id, now)
                    if update:
                        self.server.matchmaking_queue = queue
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(200, result)

    def world_round(self, *, update=False):
        """Read or change tutorial rounds and their authored standings.

        Args:
            update: Whether to read and apply an action from JSON.
        """
        with self.account_session() as account:
            if account is None:
                return
            character_id = account.character_id
            if character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            body = self.read_body() if update else None
            if update and body is None:
                return
            try:
                with self.server.transaction(write=True) as database:
                    self.owned_character(database, account, character_id)
                    now = int(self.server.clock())
                    seasons = self.server.round_seasons
                    if self.path == "/world/round/leaderboard":
                        campaign.require(bool(seasons), "round_season_unavailable", 404)
                        active = rounds.active_season(seasons, now)
                        latest = next((season for season in reversed(seasons) if season.ends_at <= now), None)
                        status, result = (
                            200,
                            {
                                "current": rounds.season_standings(database, active, now),
                                "last_finished": rounds.season_standings(database, latest, now),
                            },
                        )
                        for period, season in (("current", active), ("last_finished", latest)):
                            if season is not None:
                                board = result[period]
                                at = min(now, season.ends_at - 1)
                                armies = global_battle_standings.season_armies(database, seasons, at)
                                if armies:
                                    board["armies"] = armies
                                guilds = global_battle_standings.season_guilds(database, seasons, at)
                                if guilds:
                                    board["guilds"] = guilds
                                    board.update(
                                        global_battle_standings.competition_boards(database, season, at, guilds)
                                    )
                    elif body is None:
                        status, result = 200, rounds.snapshot(database, character_id, now, seasons)
                    else:
                        status, result = rounds.apply(database, character_id, account.id, now, body, seasons)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            if update and self.server.game is not None and "ball" in result.get("round", {}):
                self.server.game.publish_cuju_score(result["round"]["id"])
            self.reply(status, result)

    def party_state(self, account, body=None):
        """Apply a party action and return only the rally visible to this role.

        Read the group, the leader's membership, and the viewer's location
        in one database transaction. Close admitted roles' matchmaking entries
        only once that transaction commits.

        Args:
            account: Authenticated account with a selected character.
            body: Party action, or None for a read-only request.

        Returns:
            Party membership, visible admission messages, and an eligible rally.
        Raises:
            campaign.RuleError: The action or character is invalid.
        """
        character_id = account.character_id
        action = body.get("action") if body is not None else None
        with self.server.team_lock:
            with self.server.transaction(write=body is not None) as database:
                now = int(self.server.clock())
                self.owned_character(database, account, character_id)
                if action == "rally":
                    if body.keys() != {"character_id", "action"}:
                        raise campaign.RuleError("invalid_party_rally", 400)
                    game = campaign.refresh(database, character_id, now)
                    party.publish_rally(database, character_id, game)
                elif body is not None:
                    if action == "leave":
                        campaign.refresh(database, character_id, now)
                    party.apply(
                        database, character_id, body, now, invite_seconds=self.server.settings.game.invite_seconds
                    )
                    if action == "leave":
                        campaign.refresh(database, character_id, now)
                state = party.snapshot(database, character_id, now)
                if state["party"] and (rally := party.active_rally(database, state["party"]["id"], now)):
                    game = campaign.load(database, character_id, now)
                    if party.rally_location(database, game) == (rally["scene"], rally["instance_id"]):
                        state["rally"] = rally
            if state["party"] and action in ("invite", "accept", "accept_join_request"):
                for member in state["party"]["members"]:
                    party.cancel_matchmaking(self.server.matchmaking_queue, member["id"])
            return state

    def read_campaign(self, account, character_id, *, include_party_companions=False, entering_world=False):
        """Refresh an owned campaign and optionally collect peer identities.

        Args:
            account: Authenticated account that owns the character.
            character_id: Role to restore.
            include_party_companions: Whether to read public peer state in this transaction.
            entering_world: Whether this request selects the character for play.

        Returns:
            The character row and the refreshed campaign.

        Raises:
            campaign.RuleError: The account does not own the character.
        """
        with self.server.transaction(write=True) as database:
            character = self.owned_character(database, account, character_id)
            game = campaign.refresh(
                database,
                character_id,
                int(self.server.clock()),
                story_timing=self.server.story_timing,
                entering_world=entering_world,
            )
            if include_party_companions:
                companions = campaign.party_companions(database, character_id, game)
                if companions:
                    online = self.server.online_role_ids()
                    game.party_companions = [entry for entry in companions if entry["owner_id"] in online]
        return character, game

    def interact(self, account, character_id, npc_id):
        """Apply an owned character's interaction with the campaign guide.

        Args:
            account: Authenticated local account.
            character_id: ID of the local character.
            npc_id: Requested guide identifier.
        """
        if npc_id != campaign.GUIDE_ID:
            self.reply(404, {"error": "npc_not_found"})
            return
        with self.server.transaction(write=True) as database:
            self.owned_character(database, account, character_id)
            game = campaign.load(database, character_id, int(self.server.clock()))
            game.apply("talk", npc_id, None)
            campaign.save(database, character_id, game)
        self.reply(200, {"quest": {"id": campaign.INTRO_QUEST_ID, "complete": True}})

    def world_action(self, account, character_id, body):
        """Commit a world action and publish any backpack changes to its active role.

        Args:
            account: Authenticated account that owns the character.
            character_id: Role sending the action.
            body: JSON action data and its request identifier.

        Raises:
            campaign.RuleError: The character or action does not meet the world rules.
        """
        with self.server.transaction(write=True) as database:
            self.owned_character(database, account, character_id)
            result, bag_slots = campaign.process(
                database,
                character_id,
                int(self.server.clock()),
                body,
                story_timing=self.server.story_timing,
                locale=account.locale,
                online_roles=self.server.online_role_ids if self.server.party_follow else None,
            )
        if bag_slots and (game := self.server.game) is not None:
            if handler := game.active_handler(account, character_id):
                with suppress(OSError):
                    handler.publish_bag_slots(bag_slots, recipient_id=character_id)
        self.reply(200, result)

    def scene_chat(self, *, publish=False):
        """Read or publish chat in the selected character's current scene and phase.

        Resolve the scope and access the history under the same lock so a
        reader cannot see messages published after its campaign snapshot.
        Only configured scenes partition the instance history by quest progress.
        A selected frame requires the author's own saved quest completion.
        An item link publishes only a catalog ID owned by the selected character.
        Authored emotes use the same history and scope as text.
        Readers see only messages from authors they have not blocked.

        Args:
            publish: Whether to read a message from the request and publish it.
        """
        with self.account_session() as account:
            if account is None:
                return
            if account.character_id is None:
                self.reply(409, {"error": "enter_world_first"})
                return
            if publish:
                body = self.read_body()
                if body is None:
                    return
                if "emote" in body and "text" not in body:
                    emote = body["emote"]
                    if (
                        body.keys() != {"emote"}
                        or not isinstance(emote, str)
                        or not campaign.ID_PATTERN.fullmatch(emote)
                    ):
                        self.reply(400, {"error": "invalid_chat_emote"})
                        return
                    if emote not in campaign.CONTENT.get("chat_emotes", ()):
                        self.reply(404, {"error": "chat_emote_not_found"})
                        return
                    content = {"emote": emote}
                else:
                    raw = body.get("text")
                    text = raw.strip() if isinstance(raw, str) else ""
                    if not 1 <= len(text) <= SCENE_CHAT_TEXT_LIMIT or not text.isprintable():
                        self.reply(400, {"error": "invalid_chat_text"})
                        return
                    content = {"text": text}
                frame = body.get("frame")
                if "frame" in body and not isinstance(frame, str):
                    self.reply(400, {"error": "invalid_chat_frame"})
                    return
                frame_profile = campaign.CONTENT.get("chat_frames", {}).get(frame)
                if frame is not None and frame_profile is None:
                    self.reply(404, {"error": "chat_frame_not_found"})
                    return
            try:
                with self.server.scene_chat_lock:
                    character, game = self.read_campaign(account, account.character_id)
                    instance = game.data["instance"]
                    phase_quest = game.scene.get("chat_phase_quest")
                    state = game.data["quests"].get(phase_quest) if phase_quest else None
                    phase = (state["status"], tuple(state["progress"])) if state is not None else None
                    scope = (game.data["scene"], instance["id"] if instance else None, phase)
                    history = self.server.scene_chat_history
                    if publish:
                        message = {"author": dict(character), **content}
                        if frame_profile is not None:
                            campaign.require(
                                game.quest_status(frame_profile["requires"]) == "complete", "chat_frame_locked", 403
                            )
                            message["frame"] = frame
                        if "item_link" in body:
                            item_link = body["item_link"]
                            campaign.require(
                                isinstance(item_link, str) and item_link in campaign.CONTENT["items"],
                                "invalid_chat_item_link",
                                400,
                            )
                            campaign.require(game.data["items"].get(item_link, 0) > 0, "chat_item_not_owned", 403)
                            message["item_link"] = item_link
                        history.append((scope, message))
                        result = {"message": message}
                    else:
                        with self.server.transaction() as database:
                            blocked = friends.blocked_chat_sender_ids(database, account.character_id)
                        result = {
                            "messages": [
                                message
                                for area, message in history
                                if area == scope and message["author"]["id"] not in blocked
                            ]
                        }
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except storage_errors.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(201 if publish else 200, result)


class LocalWorldServer(ThreadingHTTPServer):
    """Wait for in-flight HTTP transactions before releasing the world database."""

    daemon_threads = False
    handler = WorldHandler
    missing_accounts = "Set PWM_LAB_ACCESS_KEY, --accounts-file, or --allow-registration"
    sign_ins = None

    def __init__(
        self,
        state,
        access_key=None,
        port=8060,
        tls=None,
        *,
        accounts=None,
        allow_registration=False,
        partnership_proposal_seconds=None,
        partnership_appointment=None,
        round_seasons=None,
        story_timing=None,
        settings=None,
        party_follow=False,
        plot_presence=False,
        start_signins=None,
        start_game=None,
    ):
        """Configure the local HTTP world and its state.

        Args:
            state: Path to the SQLite state file.
            settings: Validated world rules and server settings.
            start_signins: Optional HTTPS sign-in factory sharing the startup transaction.
            start_game: Optional game listener to bind and initialize before committing the world.
            access_key: Access key for a single configured account.
            port: Port for the loopback listener.
            tls: Optional TLS context for accepted connections.
            accounts: Configured account identifiers and access keys.
            allow_registration: Whether clients can register additional accounts.
            partnership_proposal_seconds: Optional lifetime in seconds for new partnership proposals.
            partnership_appointment: Optional authored UTC window for one calendar reservation.
            round_seasons: Optional authored UTC windows for seasonal tutorial rounds.
            story_timing: Optional author profile for the route-note response.
            party_follow: Whether to enable explicit follow steps for this HTTP world.
            plot_presence: Whether to include present guest roles in authorized plot snapshots.

        Raises:
            ValueError: An account or one of the configured local profiles is invalid.
        """
        if partnership_proposal_seconds is not None and (
            type(partnership_proposal_seconds) is not int or not 1 <= partnership_proposal_seconds < 2**31
        ):
            raise ValueError("Partnership proposal lifetime must be an integer from 1 to 2147483647 seconds")
        if story_timing is not None and (
            not isinstance(story_timing, dict)
            or not {"command", "duration_seconds"}
            <= story_timing.keys()
            <= {"command", "duration_seconds", "skip_command"}
            or not isinstance(story_timing["command"], str)
            or not campaign.ID_PATTERN.fullmatch(story_timing["command"])
            or type(story_timing["duration_seconds"]) is not int
            or not 1 <= story_timing["duration_seconds"] < 2**31
        ):
            raise ValueError("Invalid story timing profile: expected a literal command and positive duration_seconds")
        if story_timing is not None and "skip_command" in story_timing:
            skip = story_timing["skip_command"]
            if not isinstance(skip, str) or not campaign.ID_PATTERN.fullmatch(skip) or skip == story_timing["command"]:
                raise ValueError("Invalid story timing profile: skip_command must differ from command")
        self.state = state
        self.settings = settings if settings is not None else Settings()
        self.story_timing = story_timing.copy() if story_timing is not None else None
        self.allow_registration = allow_registration
        self.party_follow = party_follow
        self.plot_presence = plot_presence
        self.partnership_proposal_seconds = partnership_proposal_seconds
        self.partnership_appointment = partners.configure_appointment(partnership_appointment)
        self.round_seasons = rounds.configure_seasons(round_seasons)
        self.configured_accounts = (
            account_profiles(access_key, accounts) if access_key is not None or accounts is not None else {}
        )
        self.accounts = self.configured_accounts.copy()
        self.accounts_lock = Lock()
        self.team_lock = Lock()
        self.matchmaking_queue = {}
        self.scene_chat_lock = Lock()
        self.scene_chat_history = deque(maxlen=SCENE_CHAT_HISTORY_LIMIT)
        self.nearby_chat_history = deque(maxlen=SCENE_CHAT_HISTORY_LIMIT)
        self.guild_chat_lock = Lock()
        self.guild_chat_history = deque(maxlen=SCENE_CHAT_HISTORY_LIMIT)
        self.party_chat_history = deque(maxlen=SCENE_CHAT_HISTORY_LIMIT)
        self.signal_histories = {}
        self.tls = tls
        self.clock = time
        self.game = None
        if str(state) == ":memory:":
            raise ValueError("Use a SQLite file instead of :memory: across multiple connections")
        if not (allow_registration or self.configured_accounts or Path(state).is_file()):
            raise ValueError(self.missing_accounts)
        super().__init__(("127.0.0.1", port), self.handler)
        try:
            if start_game is None:
                self.account_store = Accounts(self.state, creator=lambda: self.connect())
            else:
                self.account_store = Accounts(self.state, pooled=True)
            with self.transaction(write=True) as database:
                registered = initialize_accounts(database)
                if self.handler is WorldHandler and devices.requires_factors(database):
                    raise ValueError("An enrolled second factor requires the client HTTPS API")
                if registered.intersection(self.configured_accounts):
                    raise ValueError("An access-key account uses a registered account id")
                if not (registered or self.configured_accounts or allow_registration):
                    raise ValueError(self.missing_accounts)
                campaign.initialize(database)
                friends.initialize(database)
                partners.initialize(database)
                guild.initialize(database)
                party.initialize(database)
                rounds.initialize(database)
                shared_instance.initialize(database)
                trade.initialize(database)
                if self.settings.game.mentor is not None:
                    mentor_store.initialize(database)
                if start_signins is not None:
                    self.sign_ins = start_signins(self, database, registered)
                if start_game is not None:
                    self.game = start_game(self, startup_database=database)
        except BaseException:
            if self.game is not None:
                self.game.server_close()
            self.server_close()
            raise

    def server_close(self):
        """Close idle database handles after outstanding HTTP requests finish."""
        super().server_close()
        if store := getattr(self, "account_store", None):
            store.close()

    def create_account(self, account_id, password):
        if account_id == DEFAULT_ACCOUNT or account_id in self.configured_accounts:
            return False
        salt = secrets.token_bytes(16)
        digest = password_hash(password, salt)
        return self.account_store.register(account_id, salt, digest)

    def authenticate_password(self, account_id, password):
        """Verify the supplied password against the account repository.

        Args:
            account_id: ID of the local account.
            password: Password supplied to this sign-in attempt.

        Returns:
            The matching in-process account, or None if either credential is invalid.
        """
        credentials = self.account_store.credentials(account_id)
        if credentials is None:
            return None
        salt, expected = credentials
        if not secrets.compare_digest(password_hash(password, salt), expected):
            return None
        return self.local_account(account_id)

    def local_account(self, account_id):
        """Load a verified owner's in-process game state after login or renewal.

        Args:
            account_id: Owner established by the password or device layer.

        Returns:
            Shared online state for this account.
        """
        with self.accounts_lock:
            account = self.accounts.get(account_id)
            if account is None:
                account = LocalAccount(account_id)
                self.accounts[account_id] = account
            return account

    def account_for_session(self, account_id):
        with self.accounts_lock:
            return self.accounts.get(account_id)

    def select_online_role(self, account, character_id):
        """Set presence and clear signal opt-in under the account's session lock.

        Clear the role before resetting its session deadline so that a selected
        role always has the deadline of the session that selected it.
        """
        with self.accounts_lock:
            account.character_id = character_id
            account.signal_selections.clear()

    def discard_blocked_voice(self, account, listener_id, sender_id):
        """Remove the listener from buffered live frames even if they unblock before polling."""
        with self.accounts_lock:
            if account.character_id != listener_id or not account.signal_selections:
                return
            for selection in account.signal_selections.values():
                history = self.signal_histories.get(selection["token"], ())
                for index, (expires, source, message, cursor) in enumerate(history):
                    if message is not None and message["sender_id"] == sender_id:
                        history[index] = (expires, source, None, cursor)

    def instance_signal_members(self, database, character_id, party_id, members):
        """Select current party members physically admitted to the same active instance."""
        now = int(self.clock())
        visitor = campaign.load(database, character_id, now)
        instance = visitor.data["instance"]
        campaign.require(
            instance is not None
            and instance.get("party_id") == party_id
            and party.rally_location(database, visitor) is not None,
            "active_party_instance_required",
        )
        instance_id = instance["id"]
        admitted = {}
        for member_id, membership_id in members.items():
            peer = visitor if member_id == character_id else campaign.load(database, member_id, now)
            peer_instance = peer.data["instance"]
            if (
                peer_instance
                and peer_instance.get("party_id") == party_id
                and peer_instance["id"] == instance_id
                and peer_instance["status"] == "active"
                and now < peer_instance["deadline"]
                and peer.data["scene"] == visitor.data["scene"]
                and peer.data["health"] > 0
            ):
                entry_id = peer.data.get("party_instance_entry_id", instance_id)
                admitted[member_id] = (membership_id, instance_id, entry_id)
        campaign.require(character_id in admitted, "active_party_instance_required")
        return admitted

    def exchange_group_signal(
        self, database, account, membership, route, enabled, samples, *, receive_only, after, peers
    ):
        """Scope a temporary signal to the current members and opt-in sessions.

        Recheck the recorded audience on read. A changed membership or opt-in
        has a different identity even when the same character returns.
        Each subscription buffers only audible frames so muted speakers
        cannot evict other voices. Keep the cursor when discarding a frame
        to prevent replay of earlier audio. Drop idle buffers on the next poll.
        Frames expire in order, so a missing cursor precedes every retained
        frame. Equal PCM payloads still represent distinct points in time.
        Exclude listeners blocking the speaker at send time. An unread frame
        hidden at playback is discarded for that listener alone.

        Args:
            database: Connection holding the current membership transaction.
            account: Caller whose selected session is locked.
            membership: Caller's active party or guild membership.
            route: Group-wide, shared-instance, or guild signal route.
            enabled: New opt-in state, or None to leave it unchanged.
            samples: Validated PCM samples to publish, or None to read.
            receive_only: When enabling, subscribe without permission to send.
            after: Last played frame ID, empty to start, or None for the legacy snapshot.
            peers: Live game connections sampled before taking the database lock.

        Returns:
            The send acknowledgement or the caller's opt-in and buffered signals.

        Raises:
            campaign.RuleError: The caller tries to send before opting in.
        """
        if route == GUILD_SIGNAL_ROUTE:
            members = guild_store.signal_members(database, membership["id"])
            campaign.require(account.character_id in members, "guild_membership_required", 403)
        elif (
            route == INSTANCE_SIGNAL_ROUTE
            and account.character_id in peers
            and peers[account.character_id][1].scene.copy_progress
        ):
            members = self.game.copy_signal_members(database, peers, account.character_id, membership["id"])
            campaign.require(account.character_id in members, "active_party_instance_required")
        else:
            members = dict(party_store.member_ids(database, membership["id"]).fetchall())
            if route == INSTANCE_SIGNAL_ROUTE:
                members = self.instance_signal_members(database, account.character_id, membership["id"], members)
        if samples is not None:
            blocked_by = friends.blocked_chat_recipient_ids(database, account.character_id)
        else:
            blocked = friends.blocked_chat_sender_ids(database, account.character_id)
        with self.accounts_lock:
            now = monotonic()
            identity = members[account.character_id]
            selection = account.signal_selections.get(route)
            if enabled is False or (selection is not None and selection["identity"] != identity):
                account.signal_selections.pop(route, None)
                selection = None
            if enabled is True:
                if selection is None:
                    selection = {"identity": identity, "token": secrets.token_hex(16)}
                    account.signal_selections[route] = selection
                selection["receive_only"] = receive_only
            token = selection["token"] if selection is not None else None
            active = {
                entry["token"]: peer.character_id
                for peer in self.accounts.values()
                if (entry := peer.signal_selections.get(route)) is not None
                and now < peer.deadline
                and members.get(peer.character_id) == entry["identity"]
            }
            for key, history in tuple(self.signal_histories.items()):
                while history and history[0][0] <= now:
                    history.popleft()
                if not history:
                    del self.signal_histories[key]
            if samples is not None:
                campaign.require(selection is not None, "group_signal_disabled")
                campaign.require(not selection["receive_only"], "group_signal_receive_only")
                message = {"sender_id": account.character_id, "samples": samples}
                frame = (now + GROUP_SIGNAL_SECONDS, token, message, secrets.token_hex(16))
                for listener, role in active.items():
                    if listener != token and role not in blocked_by:
                        if listener not in self.signal_histories:
                            self.signal_histories[listener] = deque(maxlen=GROUP_SIGNAL_LIMIT)
                        self.signal_histories[listener].append(frame)
                return {"status": "sent"}
            frames = []
            cursor = after
            history = self.signal_histories.get(token, ())
            for index, (expires, source, message, frame_id) in enumerate(history):
                if frame_id == after:
                    frames.clear()
                    cursor = after
                elif message is not None and source in active:
                    if message["sender_id"] in blocked:
                        history[index] = (expires, source, None, frame_id)
                        continue
                    frames.append(message)
                    cursor = frame_id
            result = {"enabled": selection is not None, "samples": frames}
            if after is not None:
                result["cursor"] = cursor
            return result

    def online_role_ids(self):
        """Snapshot selected roles with unexpired sessions without locking accounts."""
        with self.accounts_lock:
            now = monotonic()
            return {
                account.character_id
                for account in self.accounts.values()
                if account.character_id is not None and now < account.deadline
            }

    def transaction(self, *, write=False):
        """Keep all reads and writes of one world action on the same connection."""
        return transaction(self.account_store, write=write)

    def connect(self):
        """Provide a single SQLite connection to the world engine or maintenance tools."""
        return open_database(self.state)

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(4)
        return client, address

    def finish_request(self, request, client_address):
        """Run the HTTP connection in the current world's calendar.

        Args:
            request: Accepted socket.
            client_address: Remote address.
        """
        with global_world_time.calendar(self.settings.game):
            if self.tls is None:
                return super().finish_request(request, client_address)
            try:
                client = self.tls.wrap_socket(request, server_side=True)
            except OSError:
                return
            with client:
                super().finish_request(client, client_address)
