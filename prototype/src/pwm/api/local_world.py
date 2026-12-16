#!/usr/bin/env python3
"""Run the local world prototype over its loopback JSON API."""

import argparse
from collections import deque
from contextlib import closing, contextmanager, nullcontext, suppress
from hashlib import pbkdf2_hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
from threading import Lock, RLock, Thread
from time import monotonic, time
from unicodedata import normalize

from pwm.game import global_auction
from pwm.game import global_battle_standings
from pwm.game import local_campaign as campaign
from pwm.game import local_friends as friends
from pwm.game import local_guild as guild
from pwm.game import local_party as party
from pwm.game import local_partners as partners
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
MERCHANT_OFFER_STATE = "/world/state?include=merchant_offer"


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

    def discard_denied_body(self):
        """Consume a bounded JSON POST before closing with an authorization denial.

        A connection may reset during close when the client is still sending
        a valid body. Use the existing socket timeout and skip bodies whose
        length is invalid or whose sender expects a response before sending.
        """
        if (self.command != "POST" or self.headers.get_all("Expect") or self.headers.get_all("Transfer-Encoding")
                or len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/json"):
            return
        size = self.declared_body_size()
        if size is not None and 0 < size <= self.body_limit:
            try:
                self.rfile.read(size)
            except TimeoutError:
                pass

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
            self.reply(200, {
                "api_version": 1, "locales": LOCALES, "world": "lab", "resource_revision": campaign.REVISION,
            })
        elif self.path == "/world/catalog":
            self.reply(200, campaign.public_catalog())
        elif self.path == "/world/chat":
            self.scene_chat()
        elif self.path == "/world/chat/nearby":
            self.nearby_chat()
        elif self.path in SIGNAL_ROUTES:
            self.group_signal()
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

    def list_characters(self, account):
        try:
            with closing(self.server.connect()) as database:
                rows = database.execute(
                    "SELECT id, name FROM characters WHERE account_id = ? ORDER BY id", (account.id,),
                )
                characters = [dict(row) for row in rows]
        except sqlite3.Error:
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
                with closing(self.server.connect()) as database, database:
                    if claim:
                        database.execute("BEGIN IMMEDIATE")
                        result = campaign.claim_public_parcel(database, account.id, parcel_id)
                    else:
                        result = campaign.enter_public_parcel(database, account.id, parcel_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except sqlite3.Error:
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
                with closing(self.server.connect()) as database, database:
                    database.execute("BEGIN")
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
                        result["presence"] = {"guest_role_ids": [
                            guest_id for guest_id in sorted(online_guests)
                            if campaign.load(database, guest_id, now).data.get("plot_visit_owner") == owner_id
                        ]}
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            if (fields is None or body.keys() != {"action", "request_id", *fields}
                    or not isinstance(key, str) or not campaign.ID_PATTERN.fullmatch(key)
                    or (action == "exchange" and not all(positive_item_integer(body[k]) for k in fields))
                    or (action not in ("sort", "exchange") and (type(guid) is not int or not 0 < guid <= MAX_BAG_GUID))
                    or (action == "merge" and (type(destination_guid) is not int
                                               or not 0 < destination_guid <= MAX_BAG_GUID))
                    or (action == "split" and not positive_item_integer(quantity))
                    or (action in ("move", "split") and (type(destination_slot) is not int
                                                        or not 0 <= destination_slot < MAX_ITEM_INTEGER))):
                error = action if fields is not None else "split"
                self.reply(400, {"error": f"invalid_inventory_{error}"})
                return
            try:
                state = game.change_inventory_stack(account, role_id, key, action, *(body[name] for name in fields))
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except sqlite3.Error:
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
        except sqlite3.Error:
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
            account = next((profile for profile in self.server.configured_accounts.values()
                            if secrets.compare_digest(key, profile.access_key)), None)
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
        except sqlite3.Error:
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
        if self.path not in {"/characters", "/world/enter", "/world/interact", "/world/action", "/world/party"}:
            self.reply(404, {"error": "unknown_route"})
            return
        with self.account_session() as account:
            if account is not None and (body := self.read_body()) is not None:
                self.apply_request(account, body)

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
                if (body.keys() != {"action", "guid"} or action not in ("equip", "unequip", "deposit", "withdraw")
                        or type(guid) is not int or not 0 < guid <= MAX_BAG_GUID):
                    self.reply(400, {"error": "invalid_equipped_container_request"})
                    return
                operation = (action, guid)
            try:
                state = game.equipped_container_state(account, role_id, operation=operation)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
                if (body.keys() != {"action", "guid"} or action not in ("deposit", "withdraw")
                        or type(guid) is not int or not 0 < guid < 2**63):
                    self.reply(400, {"error": f"invalid_{scope}_storage_request"})
                    return
                transfer = (action == "deposit", guid)
            try:
                state = game.shared_storage_state(account, role_id, transfer=transfer, guild=scope == "guild")
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
            except sqlite3.Error:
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
                if (body.keys() != {operation, "request_id"} or guid > MAX_BAG_GUID
                        or not isinstance(key, str) or not campaign.ID_PATTERN.fullmatch(key)):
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
                with closing(self.server.connect()) as database, database:
                    database.execute("BEGIN")
                    self.owned_character(database, account, role_id)
                    sales = global_auction.sale_history(database, role_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
            except sqlite3.Error:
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
        except sqlite3.Error:
            self.reply(503, {"error": "storage_unavailable"})

    def create_character(self, account, name):
        try:
            with closing(self.server.connect()) as database:
                character = self.server.store_character(database, account.id, name)
        except ValueError:
            self.reply(400, {"error": "invalid_name"})
            return
        except sqlite3.IntegrityError:
            self.reply(409, {"error": "name_in_use"})
            return
        self.reply(201, character)

    def owned_character(self, database, account, character_id):
        character = database.execute(
            "SELECT id, name FROM characters WHERE id = ? AND account_id = ?", (character_id, account.id),
        ).fetchone()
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
        character, game = self.read_campaign(account, character_id)
        view = game.view(locale=locale)
        self.server.select_online_role(account, character_id)
        account.locale = locale
        self.reply(200, {
            "character": dict(character),
            "locale": locale,
            "world": "lab",
            "scene": view["scene"],
            "spawn": view["position"],
            "npcs": view["npcs"],
            "quest": {"id": campaign.INTRO_QUEST_ID, "complete": game.guided},
            "campaign": view,
        })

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
                with closing(self.server.connect()) as database:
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
        except sqlite3.Error:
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
                    with closing(self.server.connect()) as database:
                        practice_pet = campaign.practice_pet_skill_view(database, account.character_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
                with closing(self.server.connect()) as database, database:
                    database.execute("BEGIN")
                    self.owned_character(database, account, character_id)
                    confirmed = friends.snapshot(database, character_id)["friends"]
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
                with closing(self.server.connect()) as database, database:
                    database.execute("BEGIN IMMEDIATE" if update else "BEGIN")
                    self.owned_character(database, account, character_id)
                    if self.path == "/world/friends/inbox":
                        result = ({"messages": friends.inbox(database, character_id)} if body is None
                                  else friends.send_message(database, character_id, body))
                    elif appointment:
                        result = {"slot": partners.appointment(
                            database, character_id, self.server.clock(), self.server.partnership_appointment, body,
                        )}
                    elif relationships is partners:
                        now = self.server.clock()
                        if body is not None:
                            partners.apply(database, character_id, account.id, body, now,
                                           self.server.partnership_proposal_seconds)
                        result = partners.snapshot(database, character_id, now)
                    else:
                        if body is not None:
                            relationships.apply(database, character_id, account.id, body)
                        result = relationships.snapshot(database, character_id)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
                with lock, closing(self.server.connect()) as database, database:
                    database.execute("BEGIN")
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
                            audience = {row[0] for row in database.execute(
                                "SELECT membership_id FROM party_members WHERE party_id = ?", (membership["id"],))}
                        history.append((audience, message))
                        result = {"message": message}
                    else:
                        blocked = friends.blocked_chat_sender_ids(database, character_id)
                        result = {"messages": [message for audience, message in history
                                               if reader in audience and message["author"]["id"] not in blocked]}
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
                body.keys() == {"after"} and isinstance(after, str) and re.fullmatch(r"(?:[0-9a-f]{32})?", after)
                or receive_only or body.keys() == {"enabled"} and type(enabled) is bool
                or body.keys() == {"samples"} and isinstance(samples, list)
                and len(samples) == GROUP_SIGNAL_LENGTH and all(type(value) is int and 0 <= value <= 255
                                                                for value in samples)
            ):
                self.reply(400, {"error": "invalid_group_signal"})
                return
            try:
                campaign.require(account.character_id is not None, "enter_world_first")
                peers = (self.server.game.team_peers()
                         if self.path == INSTANCE_SIGNAL_ROUTE and self.server.game is not None else {})
                with closing(self.server.connect()) as database, database:
                    database.execute("BEGIN IMMEDIATE")
                    self.owned_character(database, account, account.character_id)
                    if self.path == GUILD_SIGNAL_ROUTE:
                        membership = guild.membership(database, account.character_id)
                        campaign.require(membership is not None, "guild_membership_required", 403)
                    else:
                        membership = party.party_for(database, account.character_id)
                        campaign.require(membership is not None, "party_membership_required", 403)
                    result = self.server.exchange_group_signal(database, account, membership, self.path,
                                                               enabled, samples, receive_only=receive_only,
                                                               after=after, peers=peers)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
                        with closing(self.server.connect()) as database:
                            blocked = friends.blocked_chat_sender_ids(database, player.role["id"])
                        result = {"messages": [message for author, recipients, message in history
                                               if player in recipients and author in audience
                                               and author.role["id"] not in blocked]}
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
                with closing(self.server.connect()) as database, database:
                    database.execute("BEGIN IMMEDIATE" if update else "BEGIN")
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
            except sqlite3.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            if (self.server.game is not None and body is not None
                    and body["action"] in ("create", "accept", "leave")):
                membership = result["guild"]
                self.server.game.sync_guild_chat_membership(
                    account, character_id, membership["id"] if membership is not None else None,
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
                with self.server.team_lock, closing(self.server.connect()) as database:
                    queue = self.server.matchmaking_queue
                    with database:
                        database.execute("BEGIN IMMEDIATE" if update else "BEGIN")
                        self.owned_character(database, account, character_id)
                        now = int(self.server.clock())
                        if update:
                            queue = queue.copy()
                            party.update_matchmaking(database, queue, character_id, account.id, now, body,
                                                     scenes=campaign.CONTENT["scenes"])
                        result = party.matchmaking_status(database, queue, character_id, now)
                    if update:
                        self.server.matchmaking_queue = queue
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
                with closing(self.server.connect()) as database, database:
                    database.execute("BEGIN IMMEDIATE")
                    self.owned_character(database, account, character_id)
                    now = int(self.server.clock())
                    seasons = self.server.round_seasons
                    if self.path == "/world/round/leaderboard":
                        campaign.require(bool(seasons), "round_season_unavailable", 404)
                        latest = next((season for season in reversed(seasons) if season.ends_at <= now), None)
                        status, result = 200, {
                            "current": rounds.season_standings(database, rounds.active_season(seasons, now), now),
                            "last_finished": rounds.season_standings(database, latest, now),
                        }
                        for board in result.values():
                            if board is not None:
                                at = min(now, board["ends_at"] - 1)
                                armies = global_battle_standings.season_armies(database, seasons, at)
                                if armies:
                                    board["armies"] = armies
                                guilds = global_battle_standings.season_guilds(database, seasons, at)
                                if guilds:
                                    board["guilds"] = guilds
                    elif body is None:
                        status, result = 200, rounds.snapshot(database, character_id, now, seasons)
                    else:
                        status, result = rounds.apply(database, character_id, account.id, now, body, seasons)
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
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
        with self.server.team_lock, closing(self.server.connect()) as database:
            with database:
                database.execute("BEGIN" if body is None else "BEGIN IMMEDIATE")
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
                    party.apply(database, character_id, body, now)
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

    def read_campaign(self, account, character_id, *, include_party_companions=False):
        """Refresh an owned campaign and optionally collect peer identities.

        Args:
            account: Authenticated account that owns the character.
            character_id: Role to restore.
            include_party_companions: Whether to read public peer state in this transaction.

        Returns:
            The character row and the refreshed campaign.

        Raises:
            campaign.RuleError: The account does not own the character.
        """
        with closing(self.server.connect()) as database, database:
            database.execute("BEGIN IMMEDIATE")
            character = self.owned_character(database, account, character_id)
            game = campaign.refresh(
                database, character_id, int(self.server.clock()), story_timing=self.server.story_timing,
            )
            if include_party_companions:
                companions = campaign.party_companions(database, character_id, game)
                if companions:
                    online = self.server.online_role_ids()
                    game.party_companions = [entry for entry in companions if entry["owner_id"] in online]
        return character, game

    def interact(self, account, character_id, npc_id):
        if npc_id != campaign.GUIDE_ID:
            self.reply(404, {"error": "npc_not_found"})
            return
        with closing(self.server.connect()) as database, database:
            database.execute("BEGIN IMMEDIATE")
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
        with closing(self.server.connect()) as database, database:
            database.execute("BEGIN IMMEDIATE")
            self.owned_character(database, account, character_id)
            result, bag_slots = campaign.process(
                database, character_id, int(self.server.clock()), body, story_timing=self.server.story_timing,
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
                    if body.keys() != {"emote"} or not isinstance(emote, str) or not campaign.ID_PATTERN.fullmatch(emote):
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
                            campaign.require(game.quest_status(frame_profile["requires"]) == "complete",
                                             "chat_frame_locked", 403)
                            message["frame"] = frame
                        if "item_link" in body:
                            item_link = body["item_link"]
                            campaign.require(isinstance(item_link, str) and item_link in campaign.CONTENT["items"],
                                             "invalid_chat_item_link", 400)
                            campaign.require(game.data["items"].get(item_link, 0) > 0, "chat_item_not_owned", 403)
                            message["item_link"] = item_link
                        history.append((scope, message))
                        result = {"message": message}
                    else:
                        with closing(self.server.connect()) as database:
                            blocked = friends.blocked_chat_sender_ids(database, account.character_id)
                        result = {"messages": [message for area, message in history
                                               if area == scope and message["author"]["id"] not in blocked]}
            except campaign.RuleError as error:
                self.reply(error.status, {"error": str(error)})
                return
            except sqlite3.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(201 if publish else 200, result)


class LocalWorldServer(ThreadingHTTPServer):
    def __init__(self, state, access_key=None, port=8060, tls=None, *, accounts=None, allow_registration=False,
                 partnership_proposal_seconds=None, partnership_appointment=None,
                 round_seasons=None, story_timing=None, party_follow=False, plot_presence=False):
        """Configure the local HTTP world and its state.

        Args:
            state: Path to the SQLite state file.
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
            or not {"command", "duration_seconds"} <= story_timing.keys() <= {"command", "duration_seconds", "skip_command"}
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
        with closing(self.connect()) as database:
            self.initialize_schema(database)
            registered = {row["id"] for row in database.execute("SELECT id FROM registered_accounts")}
            if registered.intersection(self.configured_accounts):
                raise ValueError("An access-key account uses a registered account id")
            if not (registered or self.configured_accounts or allow_registration):
                raise ValueError("Set PWM_LAB_ACCESS_KEY, --accounts-file, or --allow-registration")
            campaign.initialize(database)
            friends.initialize(database)
            partners.initialize(database)
            guild.initialize(database)
            party.initialize(database)
            rounds.initialize(database)
            shared_instance.initialize(database)
            trade.initialize(database)
        super().__init__(("127.0.0.1", port), WorldHandler)

    def initialize_schema(self, database):
        with database:
            database.execute("BEGIN IMMEDIATE")
            database.execute("""
                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE,
                    account_id TEXT NOT NULL DEFAULT 'local'
                )
            """)
            columns = {row["name"] for row in database.execute("PRAGMA table_info(characters)")}
            if "account_id" not in columns:
                database.execute("ALTER TABLE characters ADD COLUMN account_id TEXT NOT NULL DEFAULT 'local'")
            database.execute("CREATE INDEX IF NOT EXISTS characters_by_account ON characters (account_id, id)")
            database.execute("""
                CREATE TABLE IF NOT EXISTS met_guide (
                    character_id INTEGER PRIMARY KEY REFERENCES characters (id)
                )
            """)
            database.execute("""
                CREATE TABLE IF NOT EXISTS registered_accounts (
                    id TEXT PRIMARY KEY NOT NULL,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                )
            """)

    def create_account(self, account_id, password):
        if account_id == DEFAULT_ACCOUNT or account_id in self.configured_accounts:
            return False
        salt = secrets.token_bytes(16)
        digest = password_hash(password, salt)
        with closing(self.connect()) as database:
            result = database.execute("""
                INSERT INTO registered_accounts (id, salt, password_hash)
                SELECT ?, ?, ?
                WHERE NOT EXISTS (SELECT 1 FROM characters WHERE account_id = ?)
                ON CONFLICT(id) DO NOTHING
            """, (account_id, salt, digest, account_id))
            return result.rowcount == 1

    def authenticate_password(self, account_id, password):
        with closing(self.connect()) as database:
            row = database.execute(
                "SELECT salt, password_hash FROM registered_accounts WHERE id = ?", (account_id,),
            ).fetchone()
        if row is None or not secrets.compare_digest(password_hash(password, row["salt"]), row["password_hash"]):
            return None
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
        campaign.require(instance is not None and instance.get("party_id") == party_id
                         and party.rally_location(database, visitor) is not None, "active_party_instance_required")
        instance_id = instance["id"]
        admitted = {}
        for member_id, membership_id in members.items():
            peer = visitor if member_id == character_id else campaign.load(database, member_id, now)
            peer_instance = peer.data["instance"]
            if (peer_instance and peer_instance.get("party_id") == party_id and peer_instance["id"] == instance_id
                    and peer_instance["status"] == "active" and now < peer_instance["deadline"]
                    and peer.data["scene"] == visitor.data["scene"] and peer.data["health"] > 0):
                entry_id = peer.data.get("party_instance_entry_id", instance_id)
                admitted[member_id] = (membership_id, instance_id, entry_id)
        campaign.require(character_id in admitted, "active_party_instance_required")
        return admitted

    def exchange_group_signal(self, database, account, membership, route, enabled, samples, *, receive_only, after, peers):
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
            members = dict(database.execute("""
                SELECT character_id, membership_id FROM local_guild_relationships
                WHERE guild_id = ? AND accepted = 1 AND membership_id IS NOT NULL
            """, (membership["id"],)))
            campaign.require(account.character_id in members, "guild_membership_required", 403)
        elif (route == INSTANCE_SIGNAL_ROUTE and account.character_id in peers
              and peers[account.character_id][1].scene.copy_progress):
            members = self.game.copy_signal_members(database, peers, account.character_id, membership["id"])
            campaign.require(account.character_id in members, "active_party_instance_required")
        else:
            members = dict(database.execute(
                "SELECT character_id, membership_id FROM party_members WHERE party_id = ?", (membership["id"],),
            ))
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
            active = {entry["token"]: peer.character_id for peer in self.accounts.values()
                      if (entry := peer.signal_selections.get(route)) is not None and now < peer.deadline
                      and members.get(peer.character_id) == entry["identity"]}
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
            return {account.character_id for account in self.accounts.values()
                    if account.character_id is not None and now < account.deadline}

    @staticmethod
    def store_character(database, account_id, name):
        if isinstance(name, str):
            name = normalize("NFC", name.strip())
        if not isinstance(name, str) or not 1 <= len(name) <= 32 or not name.isprintable():
            raise ValueError("Invalid character name")
        cursor = database.execute(
            "INSERT INTO characters (name, name_key, account_id) VALUES (?, ?, ?)",
            (name, normalize("NFC", name.casefold()), account_id),
        )
        return {"id": cursor.lastrowid, "name": name}

    def connect(self):
        database = sqlite3.connect(self.state, timeout=1, isolation_level=None)
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA foreign_keys=ON")
        return database

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(4)
        return client, address

    def finish_request(self, request, client_address):
        if self.tls is None:
            return super().finish_request(request, client_address)
        try:
            client = self.tls.wrap_socket(request, server_side=True)
        except OSError:
            return
        with client:
            super().finish_request(client, client_address)


def main(argv=None, *, game_factory=None, database=None, api_port=8060, game_port=None, allow_registration=False):
    """Start the configured local HTTP world and optional game listener.

    Args:
        argv: Command-line arguments, or None to read the process arguments.
        game_factory: Optional factory for the game listener.
        database: SQLite file supplied by the management CLI. Omit for the standalone command.
        api_port: HTTP listener port supplied by the management CLI.
        game_port: Optional game listener port supplied by the management CLI.
        allow_registration: Enable account creation for this run.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    if database is None:
        parser.add_argument("--state", required=True, type=Path, help="SQLite database file")
        parser.add_argument("--port", type=int, default=8060, help="loopback TCP port")
        parser.add_argument("--allow-registration", action="store_true", help="accept new local password-based accounts")
        parser.add_argument("--game-port", type=int, help="loopback game TCP port for Global 1.799.0")
    else:
        parser.set_defaults(state=database, port=api_port, game_port=game_port, allow_registration=allow_registration)
    parser.add_argument("--story-timing", type=Path, help="JSON profile for the tutorial's route-note response window")
    parser.add_argument("--accounts-file", type=Path, help="JSON file with local account ids and keys")
    parser.add_argument("--party-follow", action="store_true", help="enable explicit party follow steps in the HTTP world")
    parser.add_argument("--plot-presence", action="store_true", help="include present guests in local plot snapshots")
    parser.add_argument("--partnership-proposal-seconds", type=int,
                        help="lifetime in seconds of new local partnership proposals")
    parser.add_argument("--partnership-appointment", type=Path,
                        help="JSON file with the UTC start and end of one local partnership appointment")
    parser.add_argument("--round-seasons", type=Path, help="JSON file with UTC windows for seasonal tutorial rounds")
    parser.add_argument("--tls-cert", type=Path, help="certificate for the local service")
    parser.add_argument("--tls-key", type=Path, help="private key for the local service")
    parser.add_argument("--game-scene", type=Path, help="scene profile for the game listener")
    parser.add_argument("--game-extra-scene", type=Path, action="append", default=[],
                        help="additional scene profile for the game listener")
    parser.add_argument("--game-scene-players", action="store_true", help="make ready roles visible in the same scene instance")
    parser.add_argument("--game-send-mask-file", type=Path, help="receive-mask bytes from the local client")
    parser.add_argument("--game-world-id", type=int, default=9999, help="world ID from the local list")
    parser.add_argument("--game-progression", type=Path, help="JSON file with local experience thresholds and stat increases")
    parser.add_argument("--game-level-gate", type=Path, help="JSON file with the local manual promotion gate")
    parser.add_argument("--game-starting-stats", type=Path,
                        help="JSON file with initial stats by profession and sex")
    parser.add_argument("--game-title-luck-bonuses", type=Path, help="JSON file with authored luck bonuses by title ID")
    parser.add_argument("--game-practice", type=Path, help="JSON file with a Practice rank or a list of rank profiles")
    parser.add_argument("--game-cultivation", type=Path, help="JSON file linking a cultivation stage to a mission copy")
    parser.add_argument("--game-quest", type=Path, help="JSON file with an authored mission or ordered mission chain")
    parser.add_argument("--game-combat", type=Path, help="JSON file with local basic attacks and combat targets")
    parser.add_argument("--game-bag", type=Path, help="JSON file with backpack capacity and grantable items")
    parser.add_argument("--game-bag-data", type=Path, help="directory with Global JD item parameter tables")
    parser.add_argument("--game-item-combine", type=Path, help="JSON profile for bound-material Item Combine")
    parser.add_argument("--game-meridians", type=Path, help="JSON profile for meridian node activation and manual upgrades")
    parser.add_argument("--game-sacred-books", type=Path, help="JSON profile for authored Sacred Book activations")
    parser.add_argument("--game-sacred-book-first-slot-level", type=int,
                        help="authored player level for the first Unformed Sacred Book slot")
    parser.add_argument("--game-mount-skins", type=Path, help="Global export of mount skin color arrays by FashionBase ID")
    parser.add_argument("--game-knapsack-catalog", type=Path,
                        help="APK row-identifiers.tsv.gz for displaying prepared personal Knapsack stacks")
    parser.add_argument("--game-depot-slots", type=int, help="enable a personal Depot at NPCs with a Depot dialogue")
    parser.add_argument("--game-guild-storage-slots", type=int, help="enable unbound guild stacks over the local API")
    parser.add_argument("--game-account-storage-slots", type=int, help="enable account storage over the local JSON API")
    parser.add_argument("--game-shop", type=Path, help="JSON file with a local NPC shop and prices")
    parser.add_argument("--game-mall", type=Path, help="JSON file with static Global YuanBaoShop offers")
    parser.add_argument("--game-exchange", type=Path, help="JSON file with daily reward exchanges")
    parser.add_argument("--game-currency-exchange", type=Path, help="JSON file with the local coin exchange rate and fee")
    parser.add_argument("--game-token-shop", type=Path, help="JSON file with a saved Global Token Exchange event")
    parser.add_argument("--game-common-limit-shop", type=Path, help="JSON file with limited offers and per-role quotas")
    parser.add_argument("--game-limit-shop", type=Path, help="JSON file with a versioned bound-ingot catalogue")
    parser.add_argument("--game-craft", type=Path, help="JSON file with one lab gather point and crafting recipe")
    parser.add_argument("--game-constellation", type=Path, help="JSON profile for authored Constellation slots")
    parser.add_argument("--game-activeness", type=Path, help="JSON file with a combat-earned Activeness milestone")
    parser.add_argument("--game-starplate", type=Path, help="JSON file with equipment-gated trait selection")
    parser.add_argument("--game-new-server-gift", type=Path,
                        help="JSON file with sequential login gifts and an optional UTC offset")
    daily_sign_in_options = parser.add_mutually_exclusive_group()
    daily_sign_in_options.add_argument("--game-daily-sign-in", action="store_true",
                                       help="Enable the fixed first-day Daily Sign-In lab reward")
    daily_sign_in_options.add_argument("--game-daily-sign-in-calendar", type=Path,
                                       help="JSON file with a local Daily Sign-In start time and per-day rewards")
    parser.add_argument("--game-recharge-catalog", action="store_true", help="show the built-in recharge catalogue")
    parser.add_argument("--game-vouchers", type=Path, help="JSON file with one-time test wallet credits")
    parser.add_argument("--game-test-recharges", type=Path, help="JSON file with local test checkout products")
    parser.add_argument("--game-airbus", type=Path, help="JSON list of AirBus boarding points and their unlock missions")
    parser.add_argument("--game-tournament-lottery", type=Path, help="JSON object with Conrad's scene, radius and pearl ID")
    parser.add_argument("--game-homestead-map", action="store_true", help="enable the empty Homestead Tribe map")
    parser.add_argument("--game-guild-alliance-accept", action="store_true",
                        help="enable TCP acceptance of existing authored guild proposals")
    parser.add_argument("--game-guild-alliance-propose", action="store_true",
                        help="enable TCP submission of authored guild proposals")
    parser.add_argument("--game-card-formations", type=Path, help="JSON profile for a prepared card and its slots")
    parser.add_argument("--game-mount-spirit-mission", type=int, help="Quest granting Mount Spirit at level 30")
    parser.add_argument("--game-eidolon-missions", type=Path, help="Quest unlocks keyed by companion GUID")
    parser.add_argument("--game-fate-charms", type=Path, help="Local slot, strength and material profile")
    parser.add_argument("--game-fate-presets", action="store_true",
                        help="enable selection of saved local Fate Chart presets")
    parser.add_argument("--game-fate-min-level", type=int,
                        help="minimum character level for Fate Chart presets (239 for Global JD)")
    parser.add_argument("--game-partnership-snapshots", action="store_true",
                        help="restore accepted local partner identity after scene entry")
    parser.add_argument("--game-partnership-share", action="store_true",
                        help="restore local partner identity and enable certificate export")
    parser.add_argument("--game-guild-training", type=Path, help="authored guild rank costs and limits")
    parser.add_argument("--game-home-scene", type=Path, help="authored scene profile for private TCP homes")
    parser.add_argument("--game-home-min-level", type=int, help="minimum role level for an authored private home")
    parser.add_argument("--game-mail", type=Path, help="JSON list of system mail deliveries for existing roles")
    parser.add_argument("--game-market", type=Path, help="JSON profile for the local Riverside Market lab")
    parser.add_argument("--game-auction", type=Path, help="JSON profile for local World Auction listings")
    parser.add_argument("--game-test-bid-credits", type=int, help="initial credits for local synthetic auction bids")
    parser.add_argument("--game-test-guild-auction", action="store_true",
                        help="enable local Guild League listings and bids")
    parser.add_argument("--game-test-guild-auction-membership-24h", action="store_true",
                        help="require 24 hours of accepted membership to bid in the local Guild League")
    parser.add_argument("--game-world-chat-cooldown", type=int,
                        help="enable free local World chat with an interval in seconds (0 for no interval)")
    parser.add_argument("--game-bigworld-chat", type=Path, help="JSON profile for local BigWorld text chat")
    parser.add_argument("--game-voice-input", action="store_true",
                        help="show the microphone and relay World, Party and Guild voice references without speech recognition")
    parser.add_argument("--game-nearby-chat-radius", type=float,
                        help="enable local Nearby chat within this distance (requires --game-scene-players)")
    parser.add_argument("--game-talismans", type=Path, help="JSON roster of talisman costs and salvage rewards")
    parser.add_argument("--game-artifacts", type=Path, help="JSON catalog for the authored artifact pack")
    parser.add_argument("--game-guild-horn", action="store_true",
                        help="enable free authored Guild Horn text (requires --game-scene-players)")
    parser.add_argument("--game-guild-horn-item-id", type=int,
                        help="charge one configured backpack item per accepted Guild Horn message")
    parser.add_argument("--game-loudspeaker-item-id", type=int,
                        help="charge this backpack item for authored local channel 6 (requires bag, scene players and World cooldown)")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if args.game_constellation is not None and args.game_bag is None:
        parser.error("--game-constellation requires --game-bag with the slot materials")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key are required together")
    if args.game_bag_data is not None and args.game_bag is None:
        parser.error("--game-bag-data requires --game-bag with backpack capacity and item selection")
    if args.game_item_combine is not None and args.game_bag is None:
        parser.error("--game-item-combine requires --game-bag with the material and product items")
    if args.game_test_guild_auction_membership_24h and not args.game_test_guild_auction:
        parser.error("--game-test-guild-auction-membership-24h requires --game-test-guild-auction")
    if args.game_fate_charms is not None and not args.game_fate_presets:
        parser.error("--game-fate-charms requires --game-fate-presets")
    if args.game_fate_min_level is not None and (not args.game_fate_presets or args.game_fate_min_level < 1):
        parser.error("--game-fate-min-level requires --game-fate-presets and a positive level")
    if args.game_home_min_level is not None and args.game_home_scene is None:
        parser.error("--game-home-min-level requires --game-home-scene")
    if args.game_talismans is not None and args.game_bag is None:
        parser.error("--game-talismans requires --game-bag")
    if args.game_meridians is not None and args.game_bag is None:
        parser.error("--game-meridians requires --game-bag with the authored material")
    if args.game_sacred_books is not None and args.game_bag is None:
        parser.error("--game-sacred-books requires --game-bag with the activation items")
    if args.game_loudspeaker_item_id is not None and args.game_bag is None:
        parser.error("--game-loudspeaker-item-id requires --game-bag with the configured Horn item")
    if args.game_loudspeaker_item_id is not None and args.game_world_chat_cooldown is None:
        parser.error("--game-loudspeaker-item-id requires --game-world-chat-cooldown")
    if args.game_loudspeaker_item_id is not None and not args.game_scene_players:
        parser.error("--game-loudspeaker-item-id requires --game-scene-players")
    if args.game_guild_horn_item_id is not None and args.game_bag is None:
        parser.error("--game-guild-horn-item-id requires --game-bag with the configured item")
    if args.game_guild_horn_item_id is not None and not args.game_scene_players:
        parser.error("--game-guild-horn-item-id requires --game-scene-players")
    if args.game_mount_skins is not None and args.game_bag_data is None:
        parser.error("--game-mount-skins requires --game-bag-data for item eligibility")
    if args.game_knapsack_catalog is not None and args.game_bag is None:
        parser.error("--game-knapsack-catalog requires --game-bag with backpack capacity and item selection")
    if args.game_depot_slots is not None and args.game_bag_data is None:
        parser.error("--game-depot-slots requires --game-bag-data for item eligibility")
    if args.game_guild_storage_slots is not None and args.game_bag is None:
        parser.error("--game-guild-storage-slots requires --game-bag")
    if args.game_account_storage_slots is not None and args.game_bag is None:
        parser.error("--game-account-storage-slots requires --game-bag")
    if args.game_mount_spirit_mission is not None and args.game_quest is None:
        parser.error("--game-mount-spirit-mission requires --game-quest")
    if args.game_auction is not None and args.game_bag_data is None:
        parser.error("--game-auction requires --game-bag-data for item eligibility")
    game_options = (args.game_port, args.game_scene, args.game_send_mask_file)
    if (game_factory is not None or args.game_extra_scene or args.game_progression or args.game_quest or args.game_combat
            or args.game_level_gate or args.game_starting_stats or args.game_title_luck_bonuses or args.game_practice
            or args.game_bag or args.game_cultivation or args.game_meridians or args.game_shop
            or args.game_mail or args.game_market or args.game_auction or args.game_test_bid_credits is not None
            or args.game_test_guild_auction
            or args.game_mall or args.game_exchange or args.game_currency_exchange
            or args.game_token_shop or args.game_common_limit_shop or args.game_limit_shop
            or args.game_vouchers or args.game_test_recharges
            or args.game_craft or args.game_activeness or args.game_starplate or args.game_recharge_catalog or args.game_airbus
            or args.game_daily_sign_in or args.game_daily_sign_in_calendar is not None
            or args.game_new_server_gift is not None
            or args.game_tournament_lottery is not None
            or args.game_scene_players or args.game_homestead_map or args.game_world_chat_cooldown is not None
            or args.game_bigworld_chat is not None
            or args.game_home_scene is not None
            or args.game_guild_training is not None or args.game_partnership_snapshots or args.game_partnership_share
            or args.game_guild_alliance_accept or args.game_guild_alliance_propose or args.game_fate_presets
            or args.game_card_formations is not None
            or args.game_nearby_chat_radius is not None or args.game_guild_horn or args.game_voice_input
            or args.game_guild_horn_item_id is not None
            or args.game_loudspeaker_item_id is not None
            or any(option is not None for option in game_options)) and None in game_options:
        parser.error("--game-port, --game-scene and --game-send-mask-file are required together")
    if args.game_port is not None and not 0 <= args.game_port <= 65535:
        parser.error("--game-port must be between 0 and 65535")
    if args.game_artifacts is not None and None in game_options:
        parser.error("--game-artifacts requires --game-port, --game-scene and --game-send-mask-file")
    context = None
    try:
        if args.tls_cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(args.tls_cert, args.tls_key)
        accounts = read_account_file(args.accounts_file) if args.accounts_file else None
        round_seasons = None
        if args.round_seasons is not None:
            round_seasons = json.loads(args.round_seasons.read_text(encoding="utf-8-sig"))
            if round_seasons is None:
                raise ValueError("--round-seasons requires a nonempty JSON array")
        appointment = None
        if args.partnership_appointment is not None:
            appointment = json.loads(args.partnership_appointment.read_text(encoding="utf-8-sig"))
            if appointment is None:
                raise ValueError("--partnership-appointment requires a JSON object")
        server = LocalWorldServer(
            args.state, os.environ.get("PWM_LAB_ACCESS_KEY"), args.port, context, accounts=accounts,
            allow_registration=args.allow_registration, round_seasons=round_seasons, party_follow=args.party_follow,
            plot_presence=args.plot_presence,
            partnership_proposal_seconds=args.partnership_proposal_seconds, partnership_appointment=appointment,
            story_timing=json.loads(args.story_timing.read_text(encoding="utf-8")) if args.story_timing else None,
        )
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    with server:
        game = nullcontext()
        try:
            if args.game_port is not None:
                from pwm.game.global_game import GlobalGameServer, load_scene
                from pwm.protocol.global_wire import load_send_mask

                talismans = None
                if args.game_talismans is not None:
                    talismans = json.loads(args.game_talismans.read_text(encoding="utf-8-sig"))
                    if not isinstance(talismans, dict):
                        raise ValueError("--game-talismans requires a JSON object")
                artifacts = None
                if args.game_artifacts is not None:
                    artifacts = json.loads(args.game_artifacts.read_text(encoding="utf-8-sig"))
                    if not isinstance(artifacts, dict):
                        raise ValueError("--game-artifacts requires a JSON object")
                progression = None
                if args.game_progression is not None:
                    progression = json.loads(args.game_progression.read_text(encoding="utf-8"))
                    if progression is None:
                        raise ValueError("--game-progression requires a JSON object")
                level_gate = None
                if args.game_level_gate is not None:
                    level_gate = json.loads(args.game_level_gate.read_text(encoding="utf-8"))
                    if level_gate is None:
                        raise ValueError("--game-level-gate requires a JSON object")
                starting_stats = None
                if args.game_starting_stats is not None:
                    starting_stats = json.loads(args.game_starting_stats.read_text(encoding="utf-8"))
                    if starting_stats is None:
                        raise ValueError("--game-starting-stats requires a JSON object")
                title_luck_bonuses = None
                if args.game_title_luck_bonuses is not None:
                    title_luck_bonuses = json.loads(args.game_title_luck_bonuses.read_text(encoding="utf-8"))
                    if title_luck_bonuses is None:
                        raise ValueError("--game-title-luck-bonuses requires a JSON object")
                practice = None
                if args.game_practice is not None:
                    practice = json.loads(args.game_practice.read_text(encoding="utf-8"))
                    if not isinstance(practice, (dict, list)):
                        raise ValueError("--game-practice requires a JSON object or list of Practice ranks")
                cultivation = None
                if args.game_cultivation is not None:
                    cultivation = json.loads(args.game_cultivation.read_text(encoding="utf-8-sig"))
                    if not isinstance(cultivation, dict):
                        raise ValueError("--game-cultivation requires a JSON object")
                quest = None
                if args.game_quest is not None:
                    quest = json.loads(args.game_quest.read_text(encoding="utf-8"))
                    if quest is None:
                        raise ValueError("--game-quest requires a JSON mission object or array")
                combat = None
                if args.game_combat is not None:
                    combat = json.loads(args.game_combat.read_text(encoding="utf-8"))
                    if combat is None:
                        raise ValueError("--game-combat requires a JSON object")
                constellation = None
                if args.game_constellation is not None:
                    constellation = json.loads(args.game_constellation.read_text(encoding="utf-8-sig"))
                    if not isinstance(constellation, dict):
                        raise ValueError("--game-constellation requires a JSON object")
                bag = None
                if args.game_bag is not None:
                    bag = json.loads(args.game_bag.read_text(encoding="utf-8"))
                    if bag is None:
                        raise ValueError("--game-bag requires a JSON object")
                    if args.game_bag_data is not None:
                        from pwm.game.global_item_data import backpack_from_tables

                        mount_skins = (None if args.game_mount_skins is None else
                                       json.loads(args.game_mount_skins.read_text(encoding="utf-8-sig")))
                        if args.game_mount_skins is not None and mount_skins is None:
                            raise ValueError("--game-mount-skins requires a JSON object")
                        bag = backpack_from_tables(args.game_bag_data, bag, mount_skins=mount_skins)
                meridians = None
                if args.game_meridians is not None:
                    meridians = json.loads(args.game_meridians.read_text(encoding="utf-8-sig"))
                    if not isinstance(meridians, dict):
                        raise ValueError("--game-meridians requires a JSON object")
                item_combine = None
                if args.game_item_combine is not None:
                    item_combine = json.loads(args.game_item_combine.read_text(encoding="utf-8-sig"))
                    if not isinstance(item_combine, dict):
                        raise ValueError("--game-item-combine requires a JSON object")
                sacred_books = None
                if args.game_sacred_books is not None:
                    sacred_books = json.loads(args.game_sacred_books.read_text(encoding="utf-8-sig"))
                    if not isinstance(sacred_books, dict):
                        raise ValueError("--game-sacred-books requires a JSON object")
                shop = None
                if args.game_shop is not None:
                    shop = json.loads(args.game_shop.read_text(encoding="utf-8"))
                    if shop is None:
                        raise ValueError("--game-shop requires a JSON object")
                mall = None
                if args.game_mall is not None:
                    mall = json.loads(args.game_mall.read_text(encoding="utf-8"))
                    if not isinstance(mall, dict):
                        raise ValueError("--game-mall requires a JSON object")
                exchange = None
                if args.game_exchange is not None:
                    exchange = json.loads(args.game_exchange.read_text(encoding="utf-8"))
                    if not isinstance(exchange, dict):
                        raise ValueError("--game-exchange requires a JSON object")
                currency_exchange = None
                if args.game_currency_exchange is not None:
                    currency_exchange = json.loads(args.game_currency_exchange.read_text(encoding="utf-8"))
                    if not isinstance(currency_exchange, dict):
                        raise ValueError("--game-currency-exchange requires a JSON object")
                token_shop = None
                if args.game_token_shop is not None:
                    token_shop = json.loads(args.game_token_shop.read_text(encoding="utf-8"))
                    if not isinstance(token_shop, dict):
                        raise ValueError("--game-token-shop requires a JSON object")
                common_limit_shop = None
                if args.game_common_limit_shop is not None:
                    common_limit_shop = json.loads(args.game_common_limit_shop.read_text(encoding="utf-8"))
                    if not isinstance(common_limit_shop, dict):
                        raise ValueError("--game-common-limit-shop requires a JSON object")
                limit_shop = None
                if args.game_limit_shop is not None:
                    limit_shop = json.loads(args.game_limit_shop.read_text(encoding="utf-8"))
                    if not isinstance(limit_shop, dict):
                        raise ValueError("--game-limit-shop requires a JSON object")
                vouchers = None
                if args.game_vouchers is not None:
                    vouchers = json.loads(args.game_vouchers.read_text(encoding="utf-8"))
                    if not isinstance(vouchers, dict):
                        raise ValueError("--game-vouchers requires a JSON object")
                test_recharges = None
                if args.game_test_recharges is not None:
                    test_recharges = json.loads(args.game_test_recharges.read_text(encoding="utf-8"))
                    if not isinstance(test_recharges, dict):
                        raise ValueError("--game-test-recharges requires a JSON object")
                craft = None
                if args.game_craft is not None:
                    craft = json.loads(args.game_craft.read_text(encoding="utf-8"))
                    if not isinstance(craft, dict):
                        raise ValueError("--game-craft requires a JSON object")
                activeness = None
                if args.game_activeness is not None:
                    activeness = json.loads(args.game_activeness.read_text(encoding="utf-8"))
                    if not isinstance(activeness, dict):
                        raise ValueError("--game-activeness requires a JSON object")
                starplate = None
                if args.game_starplate is not None:
                    starplate = json.loads(args.game_starplate.read_text(encoding="utf-8"))
                    if not isinstance(starplate, dict):
                        raise ValueError("--game-starplate requires a JSON object")
                new_server_gift = None
                if args.game_new_server_gift is not None:
                    new_server_gift = json.loads(args.game_new_server_gift.read_text(encoding="utf-8"))
                    if not isinstance(new_server_gift, dict):
                        raise ValueError("--game-new-server-gift requires a JSON object")
                daily_sign_in = args.game_daily_sign_in
                if args.game_daily_sign_in_calendar is not None:
                    daily_sign_in = json.loads(args.game_daily_sign_in_calendar.read_text(encoding="utf-8"))
                    if not isinstance(daily_sign_in, dict):
                        raise ValueError("--game-daily-sign-in-calendar requires a JSON object")
                airbus = None
                if args.game_airbus is not None:
                    airbus = json.loads(args.game_airbus.read_text(encoding="utf-8"))
                    if not isinstance(airbus, list):
                        raise ValueError("--game-airbus requires a JSON list")
                tournament_lottery = None
                if args.game_tournament_lottery is not None:
                    tournament_lottery = json.loads(args.game_tournament_lottery.read_text(encoding="utf-8"))
                    if not isinstance(tournament_lottery, dict):
                        raise ValueError("--game-tournament-lottery requires a JSON object")
                mail = None
                if args.game_mail is not None:
                    mail = json.loads(args.game_mail.read_text(encoding="utf-8"))
                    if not isinstance(mail, list):
                        raise ValueError("--game-mail requires a JSON list")
                market = None
                if args.game_market is not None:
                    market = json.loads(args.game_market.read_text(encoding="utf-8"))
                    if not isinstance(market, dict):
                        raise ValueError("--game-market requires a JSON object")
                auction = None
                if args.game_auction is not None:
                    auction = json.loads(args.game_auction.read_text(encoding="utf-8-sig"))
                    if not isinstance(auction, dict):
                        raise ValueError("--game-auction requires a JSON object")
                scene = load_scene(args.game_scene)
                extra_scenes = [load_scene(path) for path in args.game_extra_scene]
                depot = None
                if args.game_depot_slots is not None:
                    from pwm.game.global_depot import depot_from_tables

                    npc_data_ids = {npc.data_id for profile in (scene, *extra_scenes) for npc in profile.npcs}
                    depot = depot_from_tables(args.game_bag_data, bag, args.game_depot_slots, npc_data_ids=npc_data_ids)
                kitbag_items = None
                if args.game_knapsack_catalog is not None:
                    from pwm.game.global_inventory import kitbag_items_from_catalog

                    kitbag_items = kitbag_items_from_catalog(args.game_knapsack_catalog)
                guild_training = None
                if args.game_guild_training is not None:
                    guild_training = json.loads(args.game_guild_training.read_text(encoding="utf-8-sig"))
                    if not isinstance(guild_training, dict):
                        raise ValueError("--game-guild-training requires a JSON object")
                charms = None
                if args.game_fate_charms is not None:
                    charms = json.loads(args.game_fate_charms.read_text(encoding="utf-8-sig"))
                    if not isinstance(charms, dict):
                        raise ValueError("--game-fate-charms requires a JSON object")
                cards = None
                if args.game_card_formations is not None:
                    cards = json.loads(args.game_card_formations.read_text(encoding="utf-8-sig"))
                    if not isinstance(cards, dict):
                        raise ValueError("--game-card-formations requires a JSON object")
                bigworld_chat = None
                if args.game_bigworld_chat is not None:
                    bigworld_chat = json.loads(args.game_bigworld_chat.read_text(encoding="utf-8-sig"))
                    if not isinstance(bigworld_chat, dict):
                        raise ValueError("--game-bigworld-chat requires a JSON object")
                game = (game_factory or GlobalGameServer)(
                    server, args.game_port, scene, world_id=args.game_world_id,
                    send_mask=load_send_mask(args.game_send_mask_file), extra_scenes=extra_scenes,
                    progression=progression, quest=quest, starting_stats=starting_stats,
                    world_chat_cooldown=args.game_world_chat_cooldown, bag=bag,
                    **({"bigworld_chat": bigworld_chat} if bigworld_chat is not None else {}),
                    **({"title_luck_bonuses": title_luck_bonuses} if title_luck_bonuses is not None else {}),
                    **({"practice": practice} if practice is not None else {}),
                    **({"cultivation": cultivation} if cultivation is not None else {}),
                    **({"voice_input": True} if args.game_voice_input else {}),
                    **({"nearby_chat_radius": args.game_nearby_chat_radius}
                       if args.game_nearby_chat_radius is not None else {}),
                    **({"guild_horn": True} if args.game_guild_horn or args.game_guild_horn_item_id is not None else {}),
                    **({"guild_horn_item_id": args.game_guild_horn_item_id}
                       if args.game_guild_horn_item_id is not None else {}),
                    **({"loudspeaker_item_id": args.game_loudspeaker_item_id}
                       if args.game_loudspeaker_item_id is not None else {}),
                    **({"item_combine": item_combine} if item_combine is not None else {}),
                    **({"meridians": meridians} if meridians is not None else {}),
                    **({"sacred_books": sacred_books} if sacred_books is not None else {}),
                    **({"sacred_book_first_slot_level": args.game_sacred_book_first_slot_level}
                       if args.game_sacred_book_first_slot_level is not None else {}),
                    **({"shop": shop} if shop is not None else {}),
                    **({"level_gate": level_gate} if level_gate is not None else {}),
                    **({"combat": combat} if combat is not None else {}),
                    **({"constellation": constellation} if constellation is not None else {}),
                    **({"mail": mail} if mail is not None else {}),
                    **({"market": market} if market is not None else {}),
                    **({"auction": auction, "auction_tables": args.game_bag_data} if auction is not None else {}),
                    **({"test_bid_credits": args.game_test_bid_credits}
                       if args.game_test_bid_credits is not None else {}),
                    **({"test_guild_auction": True} if args.game_test_guild_auction else {}),
                    **({"test_guild_auction_membership_24h": True}
                       if args.game_test_guild_auction_membership_24h else {}),
                    **({"mall": mall} if mall is not None else {}),
                    **({"exchange": exchange} if exchange is not None else {}),
                    **({"currency_exchange": currency_exchange} if currency_exchange is not None else {}),
                    **({"token_shop": token_shop} if token_shop is not None else {}),
                    **({"common_limit_shop": common_limit_shop} if common_limit_shop is not None else {}),
                    **({"limit_shop": limit_shop} if limit_shop is not None else {}),
                    **({"craft": craft} if craft is not None else {}),
                    **({"activeness": activeness} if activeness is not None else {}),
                    **({"starplate": starplate} if starplate is not None else {}),
                    **({"new_server_gift": new_server_gift} if new_server_gift is not None else {}),
                    **({"daily_sign_in": daily_sign_in} if daily_sign_in is not False else {}),
                    **({"recharge_catalog": True} if args.game_recharge_catalog else {}),
                    **({"vouchers": vouchers} if vouchers is not None else {}),
                    **({"test_recharges": test_recharges} if test_recharges is not None else {}),
                    **({"depot": depot} if depot is not None else {}),
                    **({"guild_storage_slots": args.game_guild_storage_slots}
                       if args.game_guild_storage_slots is not None else {}),
                    **({"account_storage_slots": args.game_account_storage_slots}
                       if args.game_account_storage_slots is not None else {}),
                    **({"kitbag_items": kitbag_items} if kitbag_items is not None else {}),
                    **({"talismans": talismans} if talismans is not None else {}),
                    **({"artifacts": artifacts} if artifacts is not None else {}),
                    **({"airbus": airbus} if airbus is not None else {}),
                    **({"tournament_lottery": tournament_lottery} if tournament_lottery is not None else {}),
                    **({"homestead_map": True} if args.game_homestead_map else {}),
                    **({"guild_training": guild_training} if guild_training is not None else {}),
                    **({"partnership_snapshots": True} if args.game_partnership_snapshots else {}),
                    **({"partnership_share": True} if args.game_partnership_share else {}),
                    **({"fate_presets": True, "fate_min_level": args.game_fate_min_level}
                       if args.game_fate_presets else {}),
                    **({"mount_spirit_mission": args.game_mount_spirit_mission}
                       if args.game_mount_spirit_mission is not None else {}),
                    **({"eidolon_missions": json.loads(args.game_eidolon_missions.read_text(encoding="utf-8-sig"))}
                       if args.game_eidolon_missions is not None else {}),
                    **({"fate_charms": charms} if charms is not None else {}),
                    **({"card_formations": cards} if cards is not None else {}),
                    **({"guild_alliance_accept": True} if args.game_guild_alliance_accept else {}),
                    **({"guild_alliance_propose": True} if args.game_guild_alliance_propose else {}),
                    **({"home_scene": load_scene(args.game_home_scene), "home_min_level": args.game_home_min_level}
                       if args.game_home_scene is not None else {}),
                    **({"scene_players": True} if args.game_scene_players else {}),
                )
        except (OSError, ValueError, sqlite3.Error) as error:
            parser.error(str(error))
        with game as listener:
            server.game = listener
            worker = None
            if listener is not None:
                worker = Thread(target=listener.serve_forever)
                worker.start()
            scheme = "https" if context else "http"
            print(f"{scheme}://localhost:{server.server_port}", flush=True)
            if listener is not None:
                print(f"tcp://127.0.0.1:{listener.server_address[1]}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                if listener is not None:
                    listener.shutdown()
                    worker.join()


if __name__ == "__main__":
    main()
