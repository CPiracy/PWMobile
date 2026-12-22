import json
import sqlite3
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from unittest.mock import patch
from urllib.parse import urlsplit

from backup_world import backup_world
from listeners import running_listeners
from test_local_world import TEST_KEY, request

from pwm.api.local_world import SESSION_SECONDS, LocalWorldServer, read_account_file
from pwm.game.local_campaign import CONTENT

OTHER_KEY = "different-local-account-key-only-for-tests"
ACCOUNTS = {"local": TEST_KEY, "second": OTHER_KEY}

CRASH_SERVER = '''
import os
import sys

from pwm.api import local_world
from pwm.runtime import start_world

phase = sys.argv.pop(1)
if phase == "before-write":
    save_campaign = local_world.campaign.save

    def save(database, character_id, state):
        """Exit after gathering changes memory and before SQLite writes them."""
        if state.data["items"].get("reed"):
            os._exit(73)
        save_campaign(database, character_id, state)

    local_world.campaign.save = save
elif phase == "before-reply":
    send_reply = local_world.WorldHandler.reply

    def reply(handler, status, response):
        """Exit before sending the committed gather response."""
        if response.get("event") == "gather":
            os._exit(73)
        send_reply(handler, status, response)

    local_world.WorldHandler.reply = reply

start_world()
'''


def together(first, second):
    start = Barrier(2, timeout=5)

    def run(operation):
        start.wait()
        return operation()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(run, operation) for operation in (first, second)]
        return tuple(result.result(timeout=30) for result in results)


class LocalAccountTest(unittest.TestCase):
    endpoint_port = 0

    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = self.directory / "accounts.sqlite3"

    @contextmanager
    def serve(self, database=None, *, accounts=ACCOUNTS, allow_registration=False, plot_presence=False):
        """Expose the account fixture on a temporary port.

        Args:
            database: Optional database override.
            accounts: Test accounts.
            allow_registration: Enable account creation.
            plot_presence: Enable plot presence tracking.

        Yields:
            Control while the account service is listening.
        """
        with LocalWorldServer(
            database or self.database,
            accounts=accounts,
            port=self.endpoint_port,
            allow_registration=allow_registration,
            plot_presence=plot_presence,
        ) as server:
            server.clock = lambda: 5_000
            self.port = server.server_port
            with running_listeners(server):
                yield

    def call(self, method, path, token=None, body=None, *, status=200):
        actual, response = request(self.port, method, path, token, body)
        self.assertEqual(actual, status, response)
        return response

    @contextmanager
    def cli(self, credentials, *, crash_at=None, options=()):
        """Run the loopback CLI, optionally exiting at a gather checkpoint.

        Args:
            credentials: Path to the test account configuration.
            crash_at: Optional checkpoint before the write or reply.
            options: Additional local-world CLI switches.

        Yields:
            The child process after the CLI reports its listening address.
        """
        executable = Path(__file__).resolve().parents[3] / "experiments" / "local_world.py"
        entry = (str(executable),) if crash_at is None else ("-c", CRASH_SERVER, crash_at)
        command = (
            sys.executable,
            "-B",
            *entry,
            "--state",
            str(self.database),
            "--port",
            "0",
            "--accounts-file",
            str(credentials),
            *options,
        )
        with subprocess.Popen(
            command,
            cwd=executable.parent,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as process:
            ready = Queue()
            reader = Thread(target=lambda: ready.put(process.stdout.readline()), daemon=True)
            reader.start()
            try:
                address = urlsplit(ready.get(timeout=8).strip())
                self.assertEqual(address.hostname, "localhost")
                self.port = address.port
                self.assertIsNotNone(self.port)
                yield process
            finally:
                if process.poll() is None:
                    process.kill()

    def login(self, key, account_id):
        session = self.call("POST", "/session", key, status=201)
        self.assertEqual(session["account_id"], account_id)
        return session["token"]

    def login_registered(self, credentials):
        session = self.call("POST", "/session", body=credentials, status=201)
        self.assertEqual(session["account_id"], credentials["account_id"])
        return session["token"]

    def sign_in_both(self):
        return together(lambda: self.login(TEST_KEY, "local"), lambda: self.login(OTHER_KEY, "second"))

    def create(self, token, name):
        return self.call("POST", "/characters", token, {"name": name}, status=201)

    def enter(self, token, character, *, locale="EN", status=200):
        """Select the supplied role and language on the test HTTP session.

        Args:
            token: Test account's bearer token.
            character: Role record from the character endpoint.
            locale: Requested language.
            status: Expected HTTP response status.

        Returns:
            The decoded entry response.
        """
        body = {"character_id": character["id"], "locale": locale}
        return self.call("POST", "/world/enter", token, body, status=status)

    def action(self, token, character, request_id, action, target, *, status=200, **extra):
        body = {"character_id": character["id"], "request_id": request_id, "action": action, "target": target, **extra}
        return self.call("POST", "/world/action", token, body, status=status)

    def access_annex(self, token, character):
        self.enter(token, character)
        self.action(token, character, "greet", "talk", "lab-guide")
        for z in range(1, 5):
            self.action(token, character, f"step-{z}", "move", [0, 0, z])
        return self.action(token, character, "gate", "travel", "annex-gate")["campaign"]

    def access_trail_keeper(self, token, character):
        """Walk the selected role from its starting point to the trail keeper.

        Args:
            token: Test session owning the role.
            character: Role record from the character endpoint.
        """
        self.enter(token, character)
        for x in range(1, 5):
            self.action(token, character, f"trail-step-{x}", "move", [x, 0, 0])
        self.action(token, character, "trail-field-path", "travel", "field-path")

    def test_dialogue_choices_follow_the_current_node_and_close_on_leaving(self):
        """Only offer the current choices and close the conversation on departure."""
        with self.serve():
            token = self.login(TEST_KEY, "local")
            role = self.create(token, "Visitor")
            self.access_trail_keeper(token, role)
            opened = self.action(token, role, "first-talk", "talk", "trail-keeper")["campaign"]
            self.assertEqual(
                opened.get("dialogue"),
                {
                    "npc": "trail-keeper",
                    "node": "welcome",
                    "text": "The marker posts lead through the meadow.",
                    "choices": [{"id": "route", "label": "Ask about the route"}, {"id": "leave", "label": "Leave"}],
                },
            )
            denied = self.action(token, role, "wrong-branch", "dialogue_choose", "take-note", status=409)
            self.assertEqual(denied, {"error": "dialogue_choice_unavailable"})
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"], opened)
            closed = self.action(token, role, "explicit-leave", "dialogue_choose", "leave")["campaign"]
            self.assertNotIn("dialogue", closed)
            self.action(token, role, "second-talk", "talk", "trail-keeper")
            route = self.action(token, role, "ask-route", "dialogue_choose", "route")["campaign"]
            self.assertEqual(route["dialogue"]["node"], "route")
            self.assertEqual([choice["id"] for choice in route["dialogue"]["choices"]], ["take-note", "leave"])
            for x in range(1, 4):
                departed = self.action(token, role, f"leave-step-{x}", "move", [x, 0, 0])["campaign"]
                if x < 3:
                    self.assertEqual(departed["dialogue"], route["dialogue"])
            self.assertNotIn("dialogue", departed)
            denied = self.action(token, role, "after-departure", "dialogue_choose", "take-note", status=409)
            self.assertEqual(denied, {"error": "dialogue_not_open"})
            self.assertNotIn("trail-note", self.call("GET", "/world/state", token)["campaign"]["items"])

    def test_dialogue_close_rejects_delayed_choice_and_reopens_at_start(self):
        """Close a branch without claiming its reward or changing quest progress."""
        with self.serve():
            token = self.login(TEST_KEY, "local")
            role = self.create(token, "Reader")
            self.enter(token, role)
            self.action(token, role, "greet-guide", "talk", "lab-guide")
            self.action(token, role, "accept-log", "accept", "field-log")
            self.access_trail_keeper(token, role)
            self.action(token, role, "welcome", "talk", "trail-keeper")
            branch = self.action(token, role, "route", "dialogue_choose", "route")["campaign"]
            self.assertEqual(branch["quests"]["field-log"]["progress"], [1])
            self.assertEqual(branch["items"], {"tonic": 1})
            self.assertIn("take-note", [choice["id"] for choice in branch["dialogue"]["choices"]])

            closed = self.call(
                "POST",
                "/world/action",
                token,
                {
                    "character_id": role["id"],
                    "request_id": "close-route",
                    "action": "dialogue_close",
                },
            )["campaign"]
            self.assertNotIn("dialogue", closed)
            self.assertEqual(closed["items"], branch["items"])
            self.assertEqual(closed["quests"], branch["quests"])

            delayed = self.action(token, role, "delayed-choice", "dialogue_choose", "take-note", status=409)
            self.assertEqual(delayed, {"error": "dialogue_not_open"})
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"], closed)

            reopened = self.action(token, role, "reopen", "talk", "trail-keeper")["campaign"]
            self.assertEqual(reopened["dialogue"]["node"], "welcome")
            self.assertEqual([choice["id"] for choice in reopened["dialogue"]["choices"]], ["route", "leave"])

    def test_dialogue_locale_changes_text_without_changing_branch_or_receipts(self):
        """Render the saved branch in the chosen language and keep exact action replies."""
        with self.serve():
            token = self.login(TEST_KEY, "local")
            role = self.create(token, "Meadow Reader")
            self.access_trail_keeper(token, role)
            self.action(token, role, "first-talk", "talk", "trail-keeper")
            original = self.action(token, role, "saved-route", "dialogue_choose", "route")
            english = original["campaign"]["dialogue"]
            self.assertEqual(
                english,
                {
                    "npc": "trail-keeper",
                    "node": "route",
                    "text": "I have a note with the quiet route back.",
                    "choices": [{"id": "take-note", "label": "Take the route note"}, {"id": "leave", "label": "Leave"}],
                },
            )
            self.assertEqual(self.enter(token, role, locale="XX", status=400), {"error": "unsupported_locale"})
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"], original["campaign"])

            switched = self.enter(token, role, locale="RU")
            self.assertEqual(switched["locale"], "RU")
            self.assertIn("RU", self.call("GET", "/bootstrap")["locales"])
            russian = english | {
                "text": "В записке я отметил тихую тропу обратно.",
                "choices": [{"id": "take-note", "label": "Взять записку о тропе"}, {"id": "leave", "label": "Уйти"}],
            }
            self.assertEqual(switched["campaign"], original["campaign"] | {"dialogue": russian})
            later = self.action(token, role, "pause-route", "wait", None)["campaign"]
            self.assertEqual(later["dialogue"], russian)
            self.assertEqual(self.action(token, role, "saved-route", "dialogue_choose", "route"), original)
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"], later)
            self.assertEqual(self.enter(token, role, locale="ES")["campaign"], later | {"dialogue": english})

        with self.serve():
            token = self.login(TEST_KEY, "local")
            self.assertEqual(self.enter(token, role, locale="RU")["campaign"], later)
            claim = self.action(token, role, "claim-translated-note", "dialogue_choose", "take-note")
            self.assertEqual(claim["campaign"]["items"], {"tonic": 1, "trail-note": 1})
            self.assertNotIn("dialogue", claim["campaign"])
            self.assertEqual(self.enter(token, role, locale="EN")["campaign"], claim["campaign"])
            self.assertEqual(self.action(token, role, "claim-translated-note", "dialogue_choose", "take-note"), claim)
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"], claim["campaign"])
            self.enter(token, role, locale="RU")
            reopened = self.action(token, role, "new-talk", "talk", "trail-keeper")["campaign"]
            self.assertEqual(reopened["dialogue"]["text"], "Столбики подскажут дорогу через луг.")
            branch = self.action(token, role, "new-route", "dialogue_choose", "route")["campaign"]
            self.assertEqual(branch["dialogue"]["choices"], [{"id": "leave", "label": "Уйти"}])
            self.assertEqual(branch["items"]["trail-note"], 1)

    def test_dialogue_reward_and_available_choices_persist_per_role(self):
        """Restore the note and show the grant only to the role that needs it."""
        with self.serve():
            first, second = self.sign_in_both()
            reader = self.create(first, "Reader")
            visitor = self.create(second, "Independent Visitor")
            for token, role in ((first, reader), (second, visitor)):
                self.access_trail_keeper(token, role)
                self.action(token, role, "welcome", "talk", "trail-keeper")
                self.action(token, role, "route", "dialogue_choose", "route")
            received = self.action(first, reader, "claim-note", "dialogue_choose", "take-note")
            self.assertEqual(received["campaign"]["items"]["trail-note"], 1)
            self.assertNotIn("dialogue", received["campaign"])
            self.assertEqual(self.action(first, reader, "claim-note", "dialogue_choose", "take-note"), received)
            pending = self.call("GET", "/world/state", second)["campaign"]
            self.assertNotIn("trail-note", pending["items"])
            self.assertEqual([choice["id"] for choice in pending["dialogue"]["choices"]], ["take-note", "leave"])

        with self.serve():
            first, second = self.sign_in_both()
            self.assertEqual(self.enter(first, reader)["campaign"], received["campaign"])
            self.assertEqual(self.enter(second, visitor)["campaign"], pending)
            self.action(first, reader, "welcome-again", "talk", "trail-keeper")
            reopened = self.action(first, reader, "route-again", "dialogue_choose", "route")["campaign"]
            self.assertEqual([choice["id"] for choice in reopened["dialogue"]["choices"]], ["leave"])
            denied = self.action(first, reader, "new-claim", "dialogue_choose", "take-note", status=409)
            self.assertEqual(denied, {"error": "dialogue_choice_unavailable"})
            self.assertEqual(self.call("GET", "/world/state", first)["campaign"], reopened)

    def test_move_with_lost_reply_does_not_rewind_the_role_after_reentry(self):
        """Recover the last committed position even after a delayed movement retry."""
        with self.serve():
            token = self.login(TEST_KEY, "local")
            role = self.create(token, "Walker")
            self.enter(token, role)
            with patch("pwm.api.local_world.WorldHandler.reply") as dropped:
                with self.assertRaises(Exception):
                    self.action(token, role, "first", "move", [1, 0, 0])
                dropped.assert_called_once()
                status, original = dropped.call_args.args
                self.assertEqual(status, 200)

        with self.serve():
            token = self.login(TEST_KEY, "local")
            self.assertEqual(self.call("GET", "/characters", token), {"characters": [role]})
            self.assertEqual(self.enter(token, role)["campaign"]["position"], [1, 0, 0])
            self.action(token, role, "second", "move", [2, 0, 0])
            replay = self.action(token, role, "first", "move", [1, 0, 0])
            self.assertEqual(replay, original)
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"]["position"], [2, 0, 0])

        with self.serve():
            token = self.login(TEST_KEY, "local")
            self.assertEqual(self.enter(token, role)["campaign"]["position"], [2, 0, 0])

    def test_registration_and_role_creation_do_not_confirm_skipped_rows(self):
        """Keep ignored writes distinct from conflicts and allow a clean retry."""
        credentials = {"account_id": "traveler", "password": "only-a-local-test"}
        with self.serve(allow_registration=True):
            token = self.login(TEST_KEY, "local")
            for table, path, key, body in (
                ("registered_accounts", "/accounts", None, credentials),
                ("characters", "/characters", token, {"name": "Scout"}),
            ):
                with self.subTest(table=table), closing(sqlite3.connect(self.database)) as db:
                    db.execute(f"CREATE TRIGGER skip BEFORE INSERT ON {table} BEGIN SELECT RAISE(IGNORE); END")
                    try:
                        rejected = self.call("POST", path, key, body, status=503)
                        self.assertEqual(rejected, {"error": "storage_unavailable"})
                    finally:
                        db.execute("DROP TRIGGER skip")
            self.call("POST", "/session", body=credentials, status=401)
            self.assertEqual(self.call("GET", "/characters", token), {"characters": []})
            self.call("POST", "/accounts", body=credentials, status=201)
            self.assertEqual(self.create(token, "Scout"), {"id": 1, "name": "Scout"})
            self.call("POST", "/accounts", body=credentials, status=409)
            self.call("POST", "/characters", token, {"name": "scout"}, status=409)

    def test_registered_accounts_can_create_roles_and_return_after_restart(self):
        first = {"account_id": "explorer", "password": "winter-at-the-harbor"}
        second = {"account_id": "cartographer", "password": "winter-at-the-harbor"}
        with self.serve(accounts=None, allow_registration=True):
            for credentials in (first, second):
                result = self.call("POST", "/accounts", body=credentials, status=201)
                self.assertEqual(result, {"account_id": credentials["account_id"]})
            self.call("POST", "/session", body={**first, "password": "the-wrong-password"}, status=401)
            token = self.login_registered(first)
            other_token = self.login_registered(second)
            role = self.create(token, "Explorer")
            self.assertEqual(self.call("GET", "/characters", other_token), {"characters": []})
            self.enter(other_token, role, status=404)
            self.assertEqual(self.enter(token, role)["scene"], "lab-entry")
            move = self.action(token, role, "first-step", "move", [1, 0, 0])
            self.assertEqual(move["campaign"]["position"], [1, 0, 0])
        with closing(sqlite3.connect(self.database)) as database:
            hashes = database.execute("SELECT salt, password_hash FROM registered_accounts").fetchall()
        self.assertEqual(len(hashes), 2)
        self.assertEqual(len({salt for salt, _ in hashes}), 2)
        self.assertEqual(len({digest for _, digest in hashes}), 2)
        self.assertTrue(all(len(digest) == 32 for _, digest in hashes))
        self.assertNotIn(first["password"].encode(), self.database.read_bytes())
        with self.serve(accounts=None):
            self.call("POST", "/accounts", body=first, status=404)
            self.call("GET", "/characters", token, status=401)
            token = self.login_registered(first)
            self.assertEqual(self.call("GET", "/characters", token), {"characters": [role]})
            self.assertEqual(self.enter(token, role)["campaign"]["position"], [1, 0, 0])
        with self.assertRaisesRegex(ValueError, "registered account id"):
            LocalWorldServer(self.database, accounts={"explorer": TEST_KEY}, port=0)

    def test_registration_reserves_existing_character_owners_and_configured_ids(self):
        def credentials(account_id, password="the-user-password"):
            return {"account_id": account_id, "password": password}

        with self.serve():
            self.call("POST", "/accounts", body=credentials("new-user"), status=404)
            self.create(self.login(OTHER_KEY, "second"), "Existing owner")
        with self.serve(accounts={"first": TEST_KEY}, allow_registration=True):
            for account_id in ("local", "first", "second"):
                with self.subTest(account_id=account_id):
                    self.call("POST", "/accounts", body=credentials(account_id), status=409)
            for invalid in (credentials("with.dot"), credentials("new-user", "short")):
                self.call("POST", "/accounts", body=invalid, status=400)
            self.login(TEST_KEY, "first")

    def test_duplicate_registration_cannot_change_existing_credentials(self):
        left = {"account_id": "new-user", "password": "the-first-password"}
        right = {**left, "password": "the-second-password"}
        with self.serve(allow_registration=True):
            outcomes = together(
                lambda: request(self.port, "POST", "/accounts", body=left),
                lambda: request(self.port, "POST", "/accounts", body=right),
            )
            self.assertEqual(sorted(status for status, _ in outcomes), [201, 409])
            for credentials, (status, _) in zip((left, right), outcomes):
                if status == 201:
                    self.login_registered(credentials)
                else:
                    self.call("POST", "/session", body=credentials, status=401)

    def test_two_accounts_are_isolated_and_reauthentication_is_scoped(self):
        with self.serve():
            first, second = self.sign_in_both()
            left, right = together(lambda: self.create(first, "Left"), lambda: self.create(second, "Right"))
            self.assertEqual(self.call("GET", "/characters", first)["characters"], [left])
            self.assertEqual(self.call("GET", "/characters", second)["characters"], [right])
            self.assertEqual(self.enter(first, right, status=404), {"error": "character_not_found"})
            self.assertEqual(self.enter(second, left, status=404), {"error": "character_not_found"})
            together(lambda: self.enter(first, left), lambda: self.enter(second, right))
            first_move, second_move = together(
                lambda: self.action(first, left, "own-move", "move", [1, 0, 0]),
                lambda: self.action(second, right, "own-move", "move", [0, 0, 1]),
            )
            self.assertEqual(first_move["campaign"]["position"], [1, 0, 0])
            self.assertEqual(second_move["campaign"]["position"], [0, 0, 1])
            self.action(first, right, "foreign-move", "move", [0, 0, 2], status=409)
            self.action(second, left, "foreign-move", "move", [2, 0, 0], status=409)

            next_first = self.login(TEST_KEY, "local")
            self.call("GET", "/characters", first, status=401)
            self.action(next_first, left, "after-refresh", "move", [2, 0, 0], status=409)
            self.assertEqual(self.enter(next_first, left)["campaign"]["position"], [1, 0, 0])
            moved = self.action(second, right, "after-other-refresh", "move", [0, 0, 2])
            self.assertEqual(moved["campaign"]["position"], [0, 0, 2])
            self.call("DELETE", "/session", second)
            self.call("GET", "/characters", second, status=401)
            moved = self.action(next_first, left, "after-other-logout", "move", [2, 0, 0])
            self.assertEqual(moved["campaign"]["position"], [2, 0, 0])

    def test_expired_session_cannot_read_or_change_world_and_other_session_survives(self):
        clock = 100
        with self.serve(), patch("pwm.api.local_world.monotonic", lambda: clock):
            first = self.login(TEST_KEY, "local")
            left = self.create(first, "North")
            self.call("GET", "/world/state", first, status=409)
            self.enter(first, left)
            first_move = self.action(first, left, "north", "move", [1, 0, 0])["campaign"]
            self.assertEqual(self.call("GET", "/world/state", first)["campaign"], first_move)

            clock += 10
            second = self.login(OTHER_KEY, "second")
            right = self.create(second, "South")
            self.enter(second, right)

            clock = 100 + SESSION_SECONDS - 1
            self.call("GET", "/world/state", first)
            clock += 1
            self.call("GET", "/world/state", first, status=401)
            self.action(first, left, "expired", "move", [2, 0, 0], status=401)
            self.action(second, right, "south", "move", [0, 0, 1])
            self.assertEqual(self.call("GET", "/world/state", second)["campaign"]["position"], [0, 0, 1])

            renewed = self.login(TEST_KEY, "local")
            self.call("GET", "/world/state", renewed, status=409)
            self.assertEqual(self.enter(renewed, left)["campaign"], first_move)

    def test_two_instances_and_sqlite_backup_restore_for_both_accounts(self):
        """Restore both roles from a live database with a rollback journal."""
        self.check_two_account_backup("delete")

    def test_sqlite_backup_includes_uncheckpointed_wal_for_both_accounts(self):
        """Restore both roles whose latest state exists only in the live WAL."""
        self.check_two_account_backup("wal")

    def check_two_account_backup(self, journal_mode):
        """Restore a complete online backup with one active and one offline role.

        For WAL, keep an older read snapshot open to prevent checkpointing
        the frames written by the test accounts before the backup.

        Args:
            journal_mode: SQLite journal mode for the temporary source database.
        """
        backup = self.directory / "backup.sqlite3"
        with self.serve(), closing(sqlite3.connect(self.database)) as reader:
            self.assertEqual(reader.execute(f"PRAGMA journal_mode = {journal_mode}").fetchone()[0], journal_mode)
            if journal_mode == "wal":
                reader.execute("BEGIN")
                self.assertEqual(reader.execute("SELECT COUNT(*) FROM campaign_state").fetchone(), (0,))
            first, second = self.sign_in_both()
            left, right = together(lambda: self.create(first, "North"), lambda: self.create(second, "South"))
            left_state, right_state = together(
                lambda: self.access_annex(first, left),
                lambda: self.access_annex(second, right),
            )
            left_id, right_id = left_state["instance"]["id"], right_state["instance"]["id"]
            self.assertNotEqual(left_id, right_id)
            self.action(first, left, "approach", "move", [1, 0, 0])
            cleared = self.action(first, left, "fight", "use_skill", "annex-guard", skill="strike")["campaign"]
            self.assertEqual(cleared["last_instance"], {"id": left_id, "status": "cleared"})
            self.assertEqual(self.enter(second, right)["campaign"], right_state)
            self.call("DELETE", "/session", second)
            self.call("GET", "/characters", second, status=401)
            self.assertEqual(self.call("GET", "/characters", first), {"characters": [left]})
            if journal_mode == "wal":
                self.assertTrue(self.database.with_name(self.database.name + "-wal").is_file())
                main_file_uri = f"{self.database.as_uri()}?immutable=1"
                with closing(sqlite3.connect(main_file_uri, uri=True)) as main_only:
                    self.assertEqual(main_only.execute("SELECT COUNT(*) FROM campaign_state").fetchone(), (0,))
            with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as source:
                source.execute("BEGIN")
                expected = sorted(source.iterdump())
            backup_world(self.database, backup)
            with closing(sqlite3.connect(backup.as_uri() + "?immutable=1", uri=True)) as target:
                self.assertTrue(
                    target.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Backup integrity check failed"
                )
                self.assertTrue(
                    not target.execute("PRAGMA foreign_key_check").fetchall(), "Backup foreign key check failed"
                )
                self.assertTrue(expected == sorted(target.iterdump()), "Backup differs from the committed snapshot")
            live_second = self.login(OTHER_KEY, "second")
            self.assertEqual(self.enter(live_second, right)["campaign"], right_state)
            live = self.action(live_second, right, "exit-after-backup", "travel", "annex-exit")["campaign"]
            self.assertEqual(live["scene"], "lab-entry")

        for suffix in ("-wal", "-shm"):
            self.assertFalse(backup.with_name(backup.name + suffix).exists())
        with self.serve(backup):
            for previous_token in (first, second, live_second):
                self.call("GET", "/characters", previous_token, status=401)
            restored_first, restored_second = self.sign_in_both()
            for token, own, other in ((restored_first, left, right), (restored_second, right, left)):
                self.assertEqual(self.call("GET", "/characters", token), {"characters": [own]})
                self.assertEqual(self.enter(token, other, status=404), {"error": "character_not_found"})
            first_scene, second_scene = together(
                lambda: self.enter(restored_first, left),
                lambda: self.enter(restored_second, right),
            )
            returned = first_scene["campaign"]
            self.assertIsNone(returned["instance"])
            origin = left_state["instance"]["return_to"]
            self.assertEqual((returned["scene"], returned["position"]), (origin["scene"], origin["position"]))
            for field in ("last_instance", "xp", "items", "quests", "coins", "health", "energy", "equipment"):
                self.assertEqual(returned[field], cleared[field], field)
            self.assertEqual(second_scene["campaign"], right_state)

    def test_public_parcel_claim_has_one_winner_across_accounts_and_restarts(self):
        """Verify exclusive entry and idempotent claims after the world restarts."""
        keys = (TEST_KEY, OTHER_KEY)
        accounts = ("local", "second")
        path = "/world/plots/public/lab-public-parcel"
        claimed = {"parcel_id": "lab-public-parcel"}
        missing = {"error": "public_parcel_not_found"}
        unavailable = {"error": "public_parcel_unavailable"}

        with self.serve():
            tokens = self.sign_in_both()
            self.assertEqual(self.call("GET", path, tokens[0], status=404), missing)
            outcomes = together(
                lambda: request(self.port, "POST", path, tokens[0], {}),
                lambda: request(self.port, "POST", path, tokens[1], {}),
            )
            self.assertCountEqual(outcomes, [(200, claimed), (409, unavailable)])
            winner = outcomes.index((200, claimed))
            self.assertEqual(self.call("GET", path, tokens[winner]), claimed)
            self.assertEqual(self.call("GET", path, tokens[1 - winner], status=404), missing)

        with self.serve():
            owner = self.login(keys[winner], accounts[winner])
            other = self.login(keys[1 - winner], accounts[1 - winner])
            self.assertEqual(self.call("GET", path, owner), claimed)
            self.assertEqual(self.call("POST", path, owner, {}), claimed)
            self.assertEqual(self.call("POST", path, other, {}, status=409), unavailable)
            self.assertEqual(self.call("GET", path, other, status=404), missing)

    def test_public_parcel_claim_limits_an_account_to_one_configured_parcel(self):
        """Keep the rejected second parcel unclaimed for another player."""
        meadow = "/world/plots/public/meadow"
        orchard = "/world/plots/public/orchard"
        with patch.dict(CONTENT, {"public_parcels": ["meadow", "orchard"]}), self.serve():
            first, second = self.sign_in_both()
            self.enter(first, self.create(first, "Meadow Explorer"))
            self.assertEqual(self.call("POST", meadow, first, {}), {"parcel_id": "meadow"})
            self.enter(first, self.create(first, "Orchard Explorer"))
            self.assertEqual(self.call("POST", orchard, first, {}, status=409), {"error": "public_parcel_unavailable"})
            self.assertEqual(self.call("POST", orchard, second, {}), {"parcel_id": "orchard"})

    def test_personal_plot_stays_accessible_without_public_parcels(self):
        """Open a personal plot with the public catalog disabled."""
        path = "/world/plots/public/lab-public-parcel"
        with patch.dict(CONTENT, {"public_parcels": []}), self.serve():
            token = self.login(TEST_KEY, "local")
            owner = self.create(token, "Personal Plot Owner")
            self.enter(token, owner)
            self.action(token, owner, "enter-personal-plot", "plot_enter", owner["id"])
            self.assertEqual(
                self.call("GET", "/world/plots/current", token),
                {"owner_id": owner["id"], "size": [3, 2], "objects": []},
            )
            self.assertEqual(self.call("POST", path, token, {}, status=404), {"error": "public_parcel_not_found"})

    def test_plot_claim_is_explicit_and_preserves_a_legacy_layout_and_guest(self):
        """Issue one personal plot after the authored quest and retain old access."""
        build = {"kind": "waypost", "cell": [1, 0]}
        with self.serve():
            first, second = self.sign_in_both()
            owner, legacy = (self.create(first, name) for name in ("New Plot Owner", "Old Plot Owner"))
            guest = self.create(second, "Plot Visitor")
            self.assertNotIn("plot_unlocked", self.enter(first, owner)["campaign"])
            self.action(first, owner, "claim-disabled", "plot_claim", None, status=400)
            self.enter(first, legacy)
            self.action(first, legacy, "build-legacy", "plot_place", build)
            grant = {"role_id": guest["id"], "allowed": True}
            self.action(first, legacy, "share-legacy", "plot_guest", grant)
            legacy_path = f"/world/plots/{legacy['id']}"
            saved = self.call("GET", legacy_path, first)

        owner_path = f"/world/plots/{owner['id']}"
        rule = {"plot": CONTENT["plot"] | {"requires": "lab-meet-guide"}}
        with patch.dict(CONTENT, rule), self.serve():
            first, second = self.sign_in_both()
            self.enter(second, guest)
            self.assertEqual(self.call("GET", legacy_path, second), saved)
            self.assertEqual(
                self.action(second, guest, "legacy-visit", "plot_enter", legacy["id"])["event"], "plot_enter"
            )
            old_state = self.enter(first, legacy)["campaign"]
            initial = self.enter(first, owner)["campaign"]
            locked = {"error": "plot_locked"}
            self.assertEqual(self.call("GET", owner_path, first, status=409), locked)
            self.assertTrue(old_state["plot_unlocked"])
            self.assertFalse(initial["plot_unlocked"])
            self.assertEqual(self.call("GET", owner_path, second, status=404), {"error": "plot_not_found"})
            for action, target in (("plot_place", build), ("plot_enter", owner["id"]), ("plot_guest", grant)):
                self.assertEqual(self.action(first, owner, action, action, target, status=409), locked)
            self.assertEqual(
                self.action(first, owner, "claim", "plot_claim", None, status=409), {"error": "prerequisite_missing"}
            )
            self.assertEqual(self.enter(first, owner)["campaign"], initial)

            guided = self.action(first, owner, "greet", "talk", "lab-guide")["campaign"]
            self.assertFalse(guided["plot_unlocked"])
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_plot_claim_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'claim' BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.action(first, owner, "claim", "plot_claim", None, status=503), {"error": "storage_unavailable"}
            )
            self.assertEqual(self.enter(first, owner)["campaign"], guided)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_plot_claim_receipt")
            receipt = self.action(first, owner, "claim", "plot_claim", None)
            self.assertTrue(receipt["campaign"]["plot_unlocked"])
            self.assertEqual(receipt["campaign"]["coins"], guided["coins"])
            self.assertEqual(
                self.call("GET", owner_path, first), {"owner_id": owner["id"], "size": [3, 2], "objects": []}
            )
            self.action(first, owner, "plot_place", "plot_place", build)
            self.action(first, owner, "plot_enter", "plot_enter", owner["id"])
            built = self.call("GET", "/world/plots/current", first)
            self.assertEqual(built["objects"], [build | {"level": 1}])

        with patch.dict(CONTENT, rule), self.serve():
            first, second = self.sign_in_both()
            self.assertFalse(self.enter(second, guest)["campaign"]["plot_unlocked"])
            self.assertTrue(self.enter(first, owner)["campaign"]["plot_unlocked"])
            self.assertEqual(self.action(first, owner, "claim", "plot_claim", None), receipt)
            self.assertEqual(
                self.action(first, owner, "fresh-claim", "plot_claim", None, status=409),
                {"error": "plot_already_claimed"},
            )
            self.assertEqual(self.call("GET", "/world/plots/current", first), built)

        with self.serve():
            first, _ = self.sign_in_both()
            self.assertNotIn("plot_unlocked", self.enter(first, owner)["campaign"])
            self.assertEqual(self.action(first, owner, "claim", "plot_claim", None), receipt)
            self.assertEqual(
                self.action(first, owner, "claim-after-disable", "plot_claim", None, status=400),
                {"error": "unknown_action"},
            )
            self.assertEqual(self.call("GET", "/world/plots/current", first), built)

    def test_plot_placement_and_upgrade_spend_coins_once_and_restore(self):
        """Build and upgrade on a saved role's plot using its existing coins."""
        with self.serve():
            token = self.login(TEST_KEY, "local")
            owner = self.create(token, "Plot Builder")
            self.enter(token, owner)
            self.action(token, owner, "walk-before-plot", "move", [1, 0, 0])
            path = f"/world/plots/{owner['id']}"
            empty = {"owner_id": owner["id"], "size": [3, 2], "objects": []}
            target = {"kind": "waypost", "cell": [1, 1]}
            outside = {"kind": "waypost", "cell": [3, 1]}
            self.assertEqual(
                self.action(token, owner, "outside", "plot_place", outside, status=409),
                {"error": "plot_cell_out_of_bounds"},
            )
            with closing(sqlite3.connect(self.database)) as database:
                state_query = "SELECT state FROM campaign_state WHERE character_id = ?"
                (before,) = database.execute(state_query, (owner["id"],)).fetchone()
                self.assertNotIn("plot", json.loads(before))
                self.assertEqual(self.call("GET", path, token), empty)
                self.assertEqual(database.execute(state_query, (owner["id"],)).fetchone(), (before,))

            placed = self.action(token, owner, "install", "plot_place", target)
            self.assertEqual(placed["campaign"]["coins"], 3)
            replay = {"cell": [1, 1], "kind": "waypost"}
            self.assertEqual(self.action(token, owner, "install", "plot_place", replay), placed)
            level_one = empty | {"objects": [target | {"level": 1}]}
            self.assertEqual(self.call("GET", path, token), level_one)
            self.assertEqual(
                self.action(token, owner, "occupied", "plot_place", target, status=409), {"error": "plot_cell_occupied"}
            )
            free = {"kind": "waypost", "cell": [0, 1]}
            self.assertEqual(
                self.action(token, owner, "empty-upgrade", "plot_upgrade", free, status=409),
                {"error": "plot_cell_empty"},
            )
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"], placed["campaign"])
            self.assertEqual(self.call("GET", path, token), level_one)

            upgraded = self.action(token, owner, "upgrade", "plot_upgrade", target)
            self.assertEqual(upgraded["campaign"]["coins"], 0)
            self.assertEqual(self.action(token, owner, "upgrade", "plot_upgrade", target), upgraded)
            self.assertEqual(
                self.action(token, owner, "max-level", "plot_upgrade", target, status=409), {"error": "plot_level_max"}
            )
            self.assertEqual(
                self.action(token, owner, "low-funds", "plot_place", free, status=409), {"error": "insufficient_coins"}
            )
            level_two = empty | {"objects": [target | {"level": 2}]}
            self.assertEqual(self.call("GET", path, token), level_two)
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"], upgraded["campaign"])

        with self.serve():
            token = self.login(TEST_KEY, "local")
            self.assertEqual(self.enter(token, owner)["campaign"], upgraded["campaign"])
            self.assertEqual(self.call("GET", path, token), level_two)

    def test_plot_owner_visits_stay_independent_after_restart(self):
        """Restore each owner's visit after an attempt to open the other's plot."""
        current = "/world/plots/current"
        with self.serve():
            first, second = self.sign_in_both()
            owner = self.create(first, "North Parcel")
            neighbor = self.create(second, "South Parcel")
            self.enter(first, owner)
            self.enter(second, neighbor)

            together(
                lambda: self.action(first, owner, "home", "plot_enter", owner["id"]),
                lambda: self.action(second, neighbor, "home", "plot_enter", neighbor["id"]),
            )
            rejected = together(
                lambda: self.action(first, owner, "visit", "plot_enter", neighbor["id"], status=404),
                lambda: self.action(second, neighbor, "visit", "plot_enter", owner["id"], status=404),
            )
            denied = {"error": "plot_not_found"}
            self.assertEqual(rejected, (denied, denied))
            for token, role in ((first, owner), (second, neighbor)):
                self.assertEqual(
                    self.call("GET", current, token),
                    {
                        "owner_id": role["id"],
                        "size": [3, 2],
                        "objects": [],
                    },
                )

        with self.serve():
            first, second = self.sign_in_both()
            for token, role in ((first, owner), (second, neighbor)):
                self.assertEqual(self.enter(token, role)["campaign"]["plot_visit"], {"owner_id": role["id"]})
                self.assertEqual(self.call("GET", current, token)["owner_id"], role["id"])

    def test_plot_move_preserves_the_building_and_reaches_the_guest_after_restart(self):
        """Move one owned building without spending coins or overwriting another."""
        with self.serve():
            first, second = self.sign_in_both()
            owner = self.create(first, "Moving Host")
            guest = self.create(second, "Moving Guest")
            self.enter(first, owner)
            self.enter(second, guest)
            path = f"/world/plots/{owner['id']}"
            self.action(first, owner, "build-a", "plot_place", {"kind": "waypost", "cell": [1, 0]})
            self.action(first, owner, "build-b", "plot_place", {"kind": "waypost", "cell": [2, 0]})
            self.action(first, owner, "invite", "plot_guest", {"role_id": guest["id"], "allowed": True})
            before = self.call("GET", path, first)
            funds = self.call("GET", "/world/state", first)["campaign"]["coins"]
            movement = {"from": [1, 0], "to": [1, 1]}
            self.assertEqual(
                self.action(second, owner, "guest-move", "plot_move", movement, status=409),
                {"error": "enter_world_first"},
            )
            for name, target, reason in (
                ("occupied", movement | {"to": [2, 0]}, "plot_cell_occupied"),
                ("outside", movement | {"to": [3, 0]}, "plot_cell_out_of_bounds"),
                ("missing", movement | {"from": [0, 0]}, "plot_cell_empty"),
            ):
                with self.subTest(name=name):
                    self.assertEqual(
                        self.action(first, owner, name, "plot_move", target, status=409), {"error": reason}
                    )
                    self.assertEqual(self.call("GET", path, first), before)
            moved = self.action(first, owner, "move", "plot_move", movement)
            after = self.call("GET", path, first)
            self.assertEqual(after["objects"], [before["objects"][0] | {"cell": [1, 1]}, before["objects"][1]])
            self.assertEqual(moved["campaign"]["coins"], funds)
            self.assertEqual(self.call("GET", path, second), after)

        with self.serve():
            first, second = self.sign_in_both()
            self.enter(first, owner)
            self.enter(second, guest)
            self.assertEqual(self.action(first, owner, "move", "plot_move", movement), moved)
            self.assertEqual(self.call("GET", path, second), after)

    def test_plot_remove_frees_the_cell_without_replaying_against_a_replacement(self):
        """Remove an exact building only for its owner and retain the original receipt."""
        target = {"kind": "waypost", "cell": [1, 0]}
        with patch.dict(CONTENT["plot"], allow_remove=True), self.serve():
            first, second = self.sign_in_both()
            owner = self.create(first, "Removing Host")
            guest = self.create(second, "Visiting Guest")
            self.enter(first, owner)
            self.enter(second, guest)
            path = f"/world/plots/{owner['id']}"
            self.action(first, owner, "build", "plot_place", target)
            self.action(first, owner, "invite", "plot_guest", {"role_id": guest["id"], "allowed": True})
            before = self.call("GET", path, first)
            coins = self.call("GET", "/world/state", first)["campaign"]["coins"]
            self.assertEqual(
                self.action(second, owner, "guest-remove", "plot_remove", target, status=409),
                {"error": "enter_world_first"},
            )
            for name, argument, error in (
                ("empty", target | {"cell": [0, 0]}, "plot_cell_empty"),
                ("outside", target | {"cell": [3, 0]}, "plot_cell_out_of_bounds"),
                ("mismatch", target | {"kind": "test-other"}, "plot_object_changed"),
            ):
                with self.subTest(name=name):
                    self.assertEqual(
                        self.action(first, owner, name, "plot_remove", argument, status=409), {"error": error}
                    )
                    self.assertEqual(self.call("GET", path, second), before)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_plot_removal_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'remove' BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.action(first, owner, "remove", "plot_remove", target, status=503), {"error": "storage_unavailable"}
            )
            self.assertEqual(self.call("GET", path, second), before)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_plot_removal_receipt")
            removed = self.action(first, owner, "remove", "plot_remove", target)
            self.assertEqual(removed["campaign"]["coins"], coins)
            self.assertEqual(self.call("GET", path, second), before | {"objects": []})
            self.action(first, owner, "replace", "plot_place", target)

        with self.serve():
            first, second = self.sign_in_both()
            self.enter(first, owner)
            self.enter(second, guest)
            self.assertEqual(self.action(first, owner, "remove", "plot_remove", target), removed)
            self.assertEqual(
                self.action(first, owner, "remove", "plot_remove", target | {"cell": [0, 0]}, status=409),
                {"error": "request_id_reused"},
            )
            self.assertEqual(
                self.action(first, owner, "fresh-remove", "plot_remove", target, status=400),
                {"error": "unknown_action"},
            )
            self.assertEqual(self.call("GET", path, second), before)

    def test_plot_guest_access_is_role_specific_and_can_be_revoked(self):
        """Share a live layout with one selected guest and keep writes private."""
        denied = {"error": "plot_not_found"}
        with self.serve():
            first, second = self.sign_in_both()
            owner = self.create(first, "Host")
            guest = self.create(second, "Invited Guest")
            alternate = self.create(second, "Other Role")
            path = f"/world/plots/{owner['id']}"
            self.assertEqual(self.call("GET", path, second, status=409), {"error": "enter_world_first"})
            self.enter(first, owner)
            self.enter(second, guest)
            self.assertEqual(self.call("GET", path, second, status=404), denied)
            target = {"kind": "waypost", "cell": [1, 0]}
            self.action(first, owner, "install", "plot_place", target)
            invalid = {"role_id": 1_000_000, "allowed": True}
            self.assertEqual(
                self.action(first, owner, "unknown-guest", "plot_guest", invalid, status=404),
                {"error": "character_not_found"},
            )
            grant = {"role_id": guest["id"], "allowed": True}
            self.action(first, owner, "allow-guest", "plot_guest", grant)
            layout = self.call("GET", path, first)
            self.assertEqual(set(layout), {"owner_id", "size", "objects"})
            self.assertEqual(self.call("GET", path, second), layout)
            host_state = self.call("GET", "/world/state", first)
            for action, attempted in (("plot_place", target), ("plot_upgrade", target), ("plot_guest", grant)):
                self.assertEqual(
                    self.action(second, owner, action, action, attempted, status=409), {"error": "enter_world_first"}
                )
            self.assertEqual(self.call("GET", path, first), layout)
            self.assertEqual(self.call("GET", "/world/state", first), host_state)
            self.enter(second, alternate)
            self.assertEqual(self.call("GET", path, second, status=404), denied)

        with self.serve():
            first, second = self.sign_in_both()
            self.enter(first, owner)
            self.enter(second, guest)
            self.assertEqual(self.call("GET", path, second), layout)
            self.action(first, owner, "upgrade", "plot_upgrade", target)
            upgraded = self.call("GET", path, first)
            self.assertEqual(upgraded["objects"], [target | {"level": 2}])
            self.assertEqual(self.call("GET", path, second), upgraded)
            self.action(first, owner, "revoke-guest", "plot_guest", grant | {"allowed": False})
            self.assertEqual(self.call("GET", path, second, status=404), denied)
            self.assertEqual(self.call("GET", path, first), upgraded)

        with self.serve():
            first, second = self.sign_in_both()
            self.assertEqual(self.enter(first, owner)["campaign"]["coins"], 0)
            self.assertEqual(self.enter(second, guest)["campaign"]["coins"], 5)
            self.assertEqual(self.call("GET", path, first), upgraded)
            self.assertEqual(self.call("GET", path, second, status=404), denied)

    def test_plot_visit_restores_one_role_and_revocation_prevents_an_old_receipt(self):
        """Restore an active visit without transferring it to another role or account."""
        current = "/world/plots/current"
        no_visit = {"error": "plot_not_entered"}
        no_access = {"error": "plot_not_found"}
        with self.serve():
            first, second = self.sign_in_both()
            host = self.create(first, "Visit Host")
            other_host = self.create(first, "Other Plot Owner")
            guest = self.create(second, "Visitor")
            alternate = self.create(second, "Other Visitor")
            owner_id = host["id"]
            path = f"/world/plots/{owner_id}"
            self.enter(first, host)
            guest_state = self.enter(second, guest)["campaign"]
            self.assertEqual(self.action(second, guest, "denied-visit", "plot_enter", owner_id, status=404), no_access)
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            target = {"kind": "waypost", "cell": [1, 0]}
            grant = {"role_id": guest["id"], "allowed": True}
            self.action(first, host, "install", "plot_place", target)
            self.action(first, host, "invite-guest", "plot_guest", grant)
            self.assertEqual(self.call("GET", path, second), self.call("GET", path, first))

            entered = self.action(second, guest, "first-visit", "plot_enter", owner_id)
            self.assertEqual(entered["campaign"]["plot_visit"], {"owner_id": owner_id})
            for name in ("scene", "position", "coins", "items"):
                self.assertEqual(entered["campaign"][name], guest_state[name], name)
            self.assertEqual(self.call("GET", current, second), self.call("GET", path, first))
            self.assertEqual(
                self.action(second, host, "guest-build", "plot_place", target, status=409),
                {"error": "enter_world_first"},
            )
            self.action(first, host, "upgrade", "plot_upgrade", target)
            upgraded = self.call("GET", path, first)
            self.assertEqual(upgraded["objects"], [target | {"level": 2}])
            self.assertEqual(self.call("GET", current, second), upgraded)

            self.call("DELETE", "/session", second)
            self.call("GET", current, second, status=401)
            second = self.login(OTHER_KEY, "second")
            self.assertEqual(self.call("GET", current, second, status=409), {"error": "enter_world_first"})
            self.assertNotIn("plot_visit", self.enter(second, alternate)["campaign"])
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            self.assertEqual(self.call("GET", path, second, status=404), no_access)
            self.enter(first, other_host)
            self.assertEqual(self.call("GET", current, first, status=404), no_visit)
            self.assertEqual(self.call("GET", path, first, status=404), no_access)

        with self.serve():
            first, second = self.sign_in_both()
            self.enter(first, host)
            self.assertEqual(self.enter(second, guest)["campaign"]["plot_visit"], {"owner_id": owner_id})
            self.assertEqual(self.call("GET", current, second), upgraded)
            self.assertEqual(self.action(second, guest, "first-visit", "plot_enter", owner_id), entered)
            left = self.action(second, guest, "leave-visit", "plot_leave", None)
            self.assertNotIn("plot_visit", left["campaign"])
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            self.assertEqual(self.call("GET", path, second), upgraded)
            self.assertEqual(self.action(second, guest, "first-visit", "plot_enter", owner_id), entered)
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            self.action(second, guest, "return-visit", "plot_enter", owner_id)
            self.assertEqual(self.action(second, guest, "leave-visit", "plot_leave", None), left)
            self.assertEqual(self.call("GET", current, second), upgraded)

            self.enter(first, other_host)
            self.action(first, other_host, "invite-guest", "plot_guest", grant)
            other_plot = self.action(second, guest, "other-visit", "plot_enter", other_host["id"])
            self.assertEqual(other_plot["campaign"]["plot_visit"], {"owner_id": other_host["id"]})
            self.enter(first, host)
            self.action(first, host, "revoke-other-visit", "plot_guest", grant | {"allowed": False})
            self.assertEqual(self.call("GET", current, second)["owner_id"], other_host["id"])
            self.action(first, host, "restore-grant", "plot_guest", grant)
            self.action(second, guest, "last-visit", "plot_enter", owner_id)
            self.action(first, host, "revoke-guest", "plot_guest", grant | {"allowed": False})
            self.assertNotIn("plot_visit", self.call("GET", "/world/state", second)["campaign"])
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            self.assertEqual(self.call("GET", path, second, status=404), no_access)
            self.assertEqual(self.action(second, guest, "return-visit", "plot_enter", owner_id, status=404), no_access)

        with self.serve():
            first, second = self.sign_in_both()
            self.enter(first, host)
            self.assertNotIn("plot_visit", self.enter(second, guest)["campaign"])
            self.assertEqual(self.action(second, guest, "first-visit", "plot_enter", owner_id, status=404), no_access)
            self.assertEqual(self.call("GET", path, first), upgraded)

    def test_plot_regrant_rejects_an_entry_receipt_from_before_revocation(self):
        """Require a fresh visit after access returns to a relocated layout."""
        current = "/world/plots/current"
        before = {"kind": "waypost", "cell": [1, 0]}
        after = before | {"cell": [1, 1], "level": 1}
        with self.serve(plot_presence=True):
            first, second = self.sign_in_both()
            host = self.create(first, "Relocating Owner")
            guest = self.create(second, "Returning Guest")
            owner_id = host["id"]
            path = f"/world/plots/{owner_id}"
            self.enter(first, host)
            self.enter(second, guest)
            grant = {"role_id": guest["id"], "allowed": True}
            self.action(first, host, "place", "plot_place", before)
            self.action(first, host, "grant", "plot_guest", grant)
            entered = self.action(second, guest, "old-visit", "plot_enter", owner_id)
            self.action(first, host, "repeat-grant", "plot_guest", grant)
            self.assertEqual(self.action(second, guest, "old-visit", "plot_enter", owner_id), entered)
            self.assertEqual(self.call("GET", current, second)["objects"], [before | {"level": 1}])
            self.action(first, host, "revoke", "plot_guest", grant | {"allowed": False})
            self.action(first, host, "move", "plot_move", {"from": before["cell"], "to": after["cell"]})
            self.assertEqual(self.call("GET", path, second, status=404), {"error": "plot_not_found"})
            self.action(first, host, "regrant", "plot_guest", grant)

        with self.serve(plot_presence=True):
            first, second = self.sign_in_both()
            self.enter(first, host)
            guest_state = self.enter(second, guest)["campaign"]
            layout = self.call("GET", path, first)
            self.assertEqual(layout["objects"], [after])
            self.assertEqual(self.call("GET", path, second), layout)
            self.assertEqual(
                self.action(second, guest, "old-visit", "plot_enter", owner_id, status=409),
                {"error": "stale_plot_access"},
            )
            self.assertEqual(self.call("GET", "/world/state", second)["campaign"], guest_state)
            self.assertEqual(self.call("GET", current, second, status=404), {"error": "plot_not_entered"})
            self.assertEqual(layout["presence"], {"guest_role_ids": []})
            entered = self.action(second, guest, "fresh-visit", "plot_enter", owner_id)
            self.assertEqual(entered["campaign"]["plot_visit"], {"owner_id": owner_id})
            self.assertEqual(self.action(second, guest, "fresh-visit", "plot_enter", owner_id), entered)
            self.assertEqual(
                self.call("GET", current, second),
                layout
                | {
                    "presence": {"guest_role_ids": [guest["id"]]},
                },
            )

    def test_plot_presence_follows_the_selected_guest_and_ignores_old_receipts(self):
        """Show active visitors to an authorized viewer after role and session changes."""
        current = "/world/plots/current"
        no_access = {"error": "plot_not_found"}
        no_visit = {"error": "plot_not_entered"}
        build = {"kind": "waypost", "cell": [1, 0]}
        with self.serve(plot_presence=True):
            first, second = self.sign_in_both()
            owner = self.create(first, "Presence Owner")
            guest = self.create(second, "Presence Guest")
            alternate = self.create(second, "Alternate Guest")
            path = f"/world/plots/{owner['id']}"
            self.enter(first, owner)
            self.enter(second, guest)
            self.action(first, owner, "place", "plot_place", build)
            self.assertEqual(self.call("GET", path, first).get("presence"), {"guest_role_ids": []})
            self.assertEqual(self.call("GET", path, second, status=404), no_access)
            grant = {"role_id": guest["id"], "allowed": True}
            self.action(first, owner, "grant", "plot_guest", grant)
            self.assertEqual(self.call("GET", path, second).get("presence"), {"guest_role_ids": []})

            receipt = self.action(second, guest, "visit", "plot_enter", owner["id"])
            self.assertNotIn("presence", receipt)
            active = self.call("GET", path, first)
            self.assertEqual(active["presence"], {"guest_role_ids": [guest["id"]]})
            self.assertEqual(self.call("GET", current, second), active)
            self.assertEqual(
                self.action(second, owner, "guest-edit", "plot_upgrade", build, status=409),
                {"error": "enter_world_first"},
            )
            self.action(first, owner, "upgrade", "plot_upgrade", build)
            upgraded = self.call("GET", path, first)
            self.assertEqual(upgraded["objects"], [build | {"level": 2}])
            self.assertEqual(self.call("GET", current, second), upgraded)

            self.enter(second, alternate)
            self.assertEqual(self.call("GET", path, first)["presence"], {"guest_role_ids": []})
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            self.assertEqual(self.call("GET", path, second, status=404), no_access)
            self.action(first, owner, "grant-alternate", "plot_guest", grant | {"role_id": alternate["id"]})
            self.assertEqual(self.call("GET", path, second)["presence"], {"guest_role_ids": []})
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            self.enter(second, guest)
            self.assertEqual(self.call("GET", current, second), upgraded)
            self.call("DELETE", "/session", second)
            self.assertEqual(self.call("GET", path, first)["presence"], {"guest_role_ids": []})

        with self.serve(plot_presence=True):
            first, second = self.sign_in_both()
            self.enter(first, owner)
            self.assertEqual(self.call("GET", path, first)["presence"], {"guest_role_ids": []})
            self.enter(second, guest)
            self.assertEqual(self.call("GET", current, second), upgraded)
            self.action(second, guest, "leave", "plot_leave", None)
            self.assertEqual(self.action(second, guest, "visit", "plot_enter", owner["id"]), receipt)
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            self.assertEqual(self.call("GET", path, first)["presence"], {"guest_role_ids": []})

            self.action(second, guest, "fresh-visit", "plot_enter", owner["id"])
            self.action(first, owner, "revoke", "plot_guest", grant | {"allowed": False})
            self.assertEqual(self.action(second, guest, "visit", "plot_enter", owner["id"], status=404), no_access)
            self.assertEqual(self.call("GET", path, second, status=404), no_access)
            self.assertEqual(self.call("GET", current, second, status=404), no_visit)
            self.assertEqual(self.call("GET", path, first), upgraded | {"presence": {"guest_role_ids": []}})

    def test_plot_presence_drops_only_the_expired_guest_and_restores_the_visit(self):
        """Share an upgrade with two guests and preserve visits across session expiry."""
        third_key = "third-plot-presence-test-account-key"
        current = "/world/plots/current"
        build = {"kind": "waypost", "cell": [1, 0]}
        start = 100
        clock = start
        with (
            self.serve(accounts=ACCOUNTS | {"third": third_key}, plot_presence=True),
            patch("pwm.api.local_world.monotonic", lambda: clock),
        ):
            first = self.login(OTHER_KEY, "second")
            first_guest = self.create(first, "First Visitor")
            self.enter(first, first_guest)

            clock += 10
            owner_token = self.login(TEST_KEY, "local")
            owner = self.create(owner_token, "Hosting Owner")
            self.enter(owner_token, owner)
            second = self.login(third_key, "third")
            second_guest = self.create(second, "Second Visitor")
            self.enter(second, second_guest)
            path = f"/world/plots/{owner['id']}"
            self.action(owner_token, owner, "place", "plot_place", build)
            for token, guest in ((first, first_guest), (second, second_guest)):
                self.assertEqual(self.call("GET", path, token, status=404), {"error": "plot_not_found"})
                self.action(
                    owner_token, owner, f"invite-{guest['id']}", "plot_guest", {"role_id": guest["id"], "allowed": True}
                )
                self.action(token, guest, "visit", "plot_enter", owner["id"])

            clock = start + SESSION_SECONDS - 1
            guests = {"guest_role_ids": [first_guest["id"], second_guest["id"]]}
            hosts_view = self.call("GET", path, owner_token)
            self.assertEqual(hosts_view["presence"], guests)
            self.assertEqual(self.call("GET", current, first), hosts_view)
            self.assertEqual(self.call("GET", current, second), hosts_view)

            clock += 1
            self.assertEqual(self.call("GET", current, first, status=401), {"error": "session_required"})
            spent = self.action(owner_token, owner, "upgrade", "plot_upgrade", build)["campaign"]
            self.assertEqual(spent["coins"], 0)
            upgraded = hosts_view | {
                "objects": [build | {"level": 2}],
                "presence": {"guest_role_ids": [second_guest["id"]]},
            }
            self.assertEqual(self.call("GET", path, owner_token), upgraded)
            self.assertEqual(self.call("GET", current, second), upgraded)

            first = self.login(OTHER_KEY, "second")
            self.assertEqual(self.call("GET", current, first, status=409), {"error": "enter_world_first"})
            state = self.enter(first, first_guest)["campaign"]
            self.assertEqual(state["plot_visit"], {"owner_id": owner["id"]})
            self.assertEqual(state["coins"], 5)
            returned = upgraded | {"presence": guests}
            self.assertEqual(self.call("GET", path, owner_token), returned)
            self.assertEqual(self.call("GET", current, first), returned)
            self.assertEqual(self.call("GET", current, second), returned)

    def test_plot_presence_cli_is_opt_in(self):
        """Keep the original plot response when the launcher flag is absent."""
        credentials = self.directory / "accounts.json"
        credentials.write_text(json.dumps(ACCOUNTS), encoding="utf-8")
        with self.cli(credentials):
            token = self.login(TEST_KEY, "local")
            role = self.create(token, "Presence CLI Owner")
            self.enter(token, role)
            path = f"/world/plots/{role['id']}"
            layout = self.call("GET", path, token)
            self.assertNotIn("presence", layout)

        with self.cli(credentials, options=("--plot-presence",)):
            token = self.login(TEST_KEY, "local")
            self.enter(token, role)
            self.assertEqual(self.call("GET", path, token), layout | {"presence": {"guest_role_ids": []}})

    def test_plot_revocation_rolls_back_if_receipt_is_not_saved(self):
        """Keep both the permission and open visit when revocation cannot commit."""
        current = "/world/plots/current"
        for enabled in (False, True):
            database_path = self.directory / f"rollback-{enabled}.sqlite3"
            with self.subTest(plot_presence=enabled), self.serve(database_path, plot_presence=enabled):
                first, second = self.sign_in_both()
                host = self.create(first, "Rollback Host")
                guest = self.create(second, "Rollback Guest")
                plot = f"/world/plots/{host['id']}"
                self.enter(first, host)
                self.enter(second, guest)
                self.action(first, host, "install", "plot_place", {"kind": "waypost", "cell": [1, 0]})
                grant = {"role_id": guest["id"], "allowed": True}
                self.action(first, host, "invite-guest", "plot_guest", grant)
                visit = self.action(second, guest, "open-visit", "plot_enter", host["id"])
                layout = self.call("GET", plot, first)
                if enabled:
                    self.assertEqual(layout["presence"], {"guest_role_ids": [guest["id"]]})
                revocation = grant | {"allowed": False}
                with closing(sqlite3.connect(database_path, isolation_level=None)) as database:
                    database.execute("""
                        CREATE TRIGGER skip_plot_revocation_receipt BEFORE INSERT ON campaign_requests
                        WHEN NEW.request_id = 'revoke-guest' BEGIN SELECT RAISE(IGNORE); END
                    """)
                    self.assertEqual(
                        self.action(first, host, "revoke-guest", "plot_guest", revocation, status=503),
                        {"error": "storage_unavailable"},
                    )
                    self.assertEqual(self.call("GET", plot, second), layout)
                    self.assertEqual(self.call("GET", current, second), layout)
                    self.assertEqual(self.action(second, guest, "open-visit", "plot_enter", host["id"]), visit)
                    database.execute("DROP TRIGGER skip_plot_revocation_receipt")

                self.action(first, host, "revoke-guest", "plot_guest", revocation)
                self.assertEqual(self.call("GET", plot, second, status=404), {"error": "plot_not_found"})
                self.assertEqual(self.call("GET", current, second, status=404), {"error": "plot_not_entered"})
                if enabled:
                    self.assertEqual(self.call("GET", plot, first)["presence"], {"guest_role_ids": []})

    def test_field_victory_places_one_private_drop_for_the_winner(self):
        """Recover the opponent's drop once while a nearby role keeps its own encounter."""
        state = "/world/state"
        with self.serve():
            first, second = self.sign_in_both()
            winner = self.create(first, "Overlook Winner")
            visitor = self.create(second, "Overlook Visitor")
            for token, role in ((first, winner), (second, visitor)):
                self.access_trail_keeper(token, role)
                for z in (1, 2):
                    self.action(token, role, f"overlook-step-{z}", "move", [0, 0, z])
                self.action(token, role, "open-overlook", "travel", "overlook-path")
            before = self.call("GET", state, first)["campaign"]
            victory = self.action(first, winner, "defeat-lantern", "use_skill", "trail-lantern", skill="spark")
            result = victory["campaign"]
            self.assertEqual((result["xp"], result["items"]), (before["xp"] + 2, before["items"]))
            self.assertEqual(result["monsters"], [])
            (drop,) = result["ground_items"]
            self.assertEqual(drop, {"id": drop["id"], "item": "fiber", "position": [2, 0, 0]})
            self.assertEqual(result["position"], [0, 0, 0])
            self.assertEqual(
                self.action(first, winner, "distant-pick", "pick_item", drop["id"], status=409),
                {"error": "ground_item_out_of_range"},
            )
            self.assertEqual(self.call("GET", state, first)["campaign"], result)

            other = self.action(second, visitor, "nearby", "move", [1, 0, 0])["campaign"]
            self.assertEqual(other["monsters"], [{"id": "trail-lantern", "position": [2, 0, 0], "health": 4}])
            self.assertNotIn("ground_items", other)
            self.assertEqual(
                self.action(second, visitor, "foreign-pick", "pick_item", drop["id"], status=404),
                {"error": "ground_item_not_found"},
            )
            self.assertEqual(self.call("GET", state, second)["campaign"], other)

        with self.serve():
            first, second = self.sign_in_both()
            self.assertEqual(self.enter(first, winner)["campaign"], result)
            self.assertEqual(self.enter(second, visitor)["campaign"], other)
            self.assertEqual(
                self.action(first, winner, "defeat-lantern", "use_skill", "trail-lantern", skill="spark"), victory
            )
            self.assertEqual(self.call("GET", state, first)["campaign"], result)
            self.action(first, winner, "nearby", "move", [1, 0, 0])
            receipt = self.action(first, winner, "pick-fiber", "pick_item", drop["id"])
            picked = receipt["campaign"]
            self.assertEqual(picked["items"], before["items"] | {"fiber": 1})
            self.assertEqual(picked["xp"], result["xp"])
            self.assertNotIn("ground_items", picked)
            self.assertEqual(
                self.action(first, winner, "pick-again", "pick_item", drop["id"], status=404),
                {"error": "ground_item_not_found"},
            )

        with self.serve():
            first, _ = self.sign_in_both()
            self.assertEqual(self.enter(first, winner)["campaign"], picked)
            self.assertEqual(self.action(first, winner, "pick-fiber", "pick_item", drop["id"]), receipt)
            self.assertEqual(self.call("GET", state, first)["campaign"], picked)

    def test_private_ground_items_restore_and_can_each_be_reclaimed_once(self):
        """Recover two personal ground items through the original or a retried request."""
        state = "/world/state"
        with self.serve():
            first, second = self.sign_in_both()
            owner = self.create(first, "Item Owner")
            visitor = self.create(second, "Item Visitor")
            self.access_trail_keeper(first, owner)
            self.access_trail_keeper(second, visitor)
            self.action(first, owner, "buy-tonic", "buy", "tonic")
            self.action(first, owner, "walk-to-bank", "move", [1, 0, 0])
            self.action(first, owner, "gather", "gather", "reed-bank")
            self.action(first, owner, "walk-to-mote", "move", [2, 0, 0])
            self.action(first, owner, "spark", "use_skill", "field-mote", skill="spark")
            self.action(first, owner, "walk-closer", "move", [3, 0, 0])
            self.action(first, owner, "strike", "use_skill", "field-mote", skill="strike")

            dropped = self.action(first, owner, "drop-tonic", "drop_item", "tonic")
            (tonic,) = dropped["campaign"]["ground_items"]
            self.assertEqual(tonic, {"id": tonic["id"], "item": "tonic", "position": [3, 0, 0]})
            self.assertEqual(dropped["campaign"]["items"], {"tonic": 1, "reed": 1, "fiber": 1})
            second_drop = self.action(first, owner, "drop-fiber", "drop_item", "fiber")["campaign"]
            (fiber,) = [item for item in second_drop["ground_items"] if item["item"] == "fiber"]
            self.assertNotEqual(fiber["id"], tonic["id"])
            self.assertEqual(second_drop["items"], {"tonic": 1, "reed": 1})
            self.assertEqual(
                self.action(first, owner, "drop-quest-item", "drop_item", "reed", status=409),
                {"error": "item_not_droppable"},
            )
            self.assertEqual(self.call("GET", state, first)["campaign"], second_drop)

            for x in range(1, 4):
                self.action(second, visitor, f"visitor-step-{x}", "move", [x, 0, 0])
            peer = self.call("GET", state, second)["campaign"]
            self.assertNotIn("ground_items", peer)
            self.assertEqual(
                self.action(second, visitor, "try-foreign-pick", "pick_item", tonic["id"], status=404),
                {"error": "ground_item_not_found"},
            )
            self.assertEqual(self.call("GET", state, second)["campaign"], peer)
            self.action(first, owner, "walk-one-away", "move", [4, 0, 0])
            self.action(first, owner, "walk-two-away", "move", [5, 0, 0])

        with self.serve():
            first, _ = self.sign_in_both()
            restored = self.enter(first, owner)["campaign"]
            self.assertEqual(restored["position"], [5, 0, 0])
            self.assertEqual(restored["ground_items"], [tonic, fiber])
            self.assertEqual(
                self.action(first, owner, "too-far", "pick_item", tonic["id"], status=409),
                {"error": "ground_item_out_of_range"},
            )
            self.assertEqual(self.action(first, owner, "drop-tonic", "drop_item", "tonic"), dropped)
            self.assertEqual(self.call("GET", state, first)["campaign"], restored)
            self.action(first, owner, "return-nearby", "move", [4, 0, 0])
            before_pick = self.call("GET", state, first)["campaign"]
            with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
                database.execute("""
                    CREATE TRIGGER skip_local_pickup_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'pick-tonic' BEGIN SELECT RAISE(IGNORE); END
                """)
                self.action(first, owner, "pick-tonic", "pick_item", tonic["id"], status=503)
                self.assertEqual(self.call("GET", state, first)["campaign"], before_pick)
                database.execute("DROP TRIGGER skip_local_pickup_receipt")

            picked = self.action(first, owner, "pick-tonic", "pick_item", tonic["id"])
            self.assertEqual(picked["campaign"]["items"], {"tonic": 2, "reed": 1})
            self.assertEqual(picked["campaign"]["ground_items"], [fiber])
            full = self.action(first, owner, "pick-fiber", "pick_item", fiber["id"])["campaign"]
            self.assertEqual(full["items"], {"tonic": 2, "reed": 1, "fiber": 1})
            self.assertNotIn("ground_items", full)

        with self.serve():
            first, _ = self.sign_in_both()
            self.assertEqual(self.enter(first, owner)["campaign"], full)
            self.assertEqual(self.action(first, owner, "pick-tonic", "pick_item", tonic["id"]), picked)
            self.action(first, owner, "pick-again", "pick_item", tonic["id"], status=404)
            self.assertEqual(self.call("GET", state, first)["campaign"], full)

    def test_private_ground_items_stay_in_their_scene_and_instance(self):
        """Recover the public scene's item without inheriting a closed instance's drop."""
        with self.serve():
            token = self.login(TEST_KEY, "local")
            role = self.create(token, "Scene Keeper")
            self.enter(token, role)
            (outdoor,) = self.action(token, role, "outdoor-drop", "drop_item", "tonic")["campaign"]["ground_items"]
            annex = self.access_annex(token, role)
            self.assertNotIn("ground_items", annex)
            self.action(token, role, "pick-outside", "pick_item", outdoor["id"], status=404)
            self.action(token, role, "daily", "claim_daily_reward", "daily-supplies")
            (indoor,) = self.action(token, role, "inside-drop", "drop_item", "tonic")["campaign"]["ground_items"]
            self.assertNotEqual(indoor["id"], outdoor["id"])

        with self.serve():
            token = self.login(TEST_KEY, "local")
            restored = self.enter(token, role)["campaign"]
            self.assertEqual(restored["instance"]["id"], annex["instance"]["id"])
            self.assertEqual(restored["ground_items"], [indoor])
            first_return = self.action(token, role, "leave-annex", "travel", "annex-exit")["campaign"]
            self.assertEqual(first_return["ground_items"], [outdoor])
            second_annex = self.action(token, role, "new-annex", "travel", "annex-gate")["campaign"]
            self.assertNotEqual(second_annex["instance"]["id"], annex["instance"]["id"])
            self.assertNotIn("ground_items", second_annex)
            self.action(token, role, "pick-old-annex", "pick_item", indoor["id"], status=404)
            self.action(token, role, "leave-again", "travel", "annex-exit")
            for z in range(4, 0, -1):
                self.action(token, role, f"walk-back-{z}", "move", [0, 0, z])
            result = self.action(token, role, "pick-outdoor", "pick_item", outdoor["id"])["campaign"]
            self.assertEqual(result["items"], {"tonic": 1})
            self.assertNotIn("ground_items", result)

    def test_parallel_creation_reserves_a_normalized_name_once(self):
        with self.serve():
            first, second = self.sign_in_both()
            results = together(
                lambda: request(self.port, "POST", "/characters", first, {"name": "Áster"}),
                lambda: request(self.port, "POST", "/characters", second, {"name": "A\u0301STER"}),
            )
            self.assertEqual(sorted(status for status, _ in results), [201, 409])
            lists = together(
                lambda: self.call("GET", "/characters", first)["characters"],
                lambda: self.call("GET", "/characters", second)["characters"],
            )
            self.assertEqual(sorted(map(len, lists)), [0, 1])

    def test_same_account_login_race_and_concurrent_retry(self):
        with self.serve():
            other = self.login(OTHER_KEY, "second")
            first, second = together(lambda: self.login(TEST_KEY, "local"), lambda: self.login(TEST_KEY, "local"))
            first_status, second_status = together(
                lambda: request(self.port, "GET", "/characters", first)[0],
                lambda: request(self.port, "GET", "/characters", second)[0],
            )
            self.assertEqual(sorted((first_status, second_status)), [200, 401])
            active = first if first_status == 200 else second
            role = self.create(active, "Gatherer")
            self.enter(active, role)
            for x in range(1, 5):
                self.action(active, role, f"field-step-{x}", "move", [x, 0, 0])
            self.action(active, role, "enter-field", "travel", "field-path")
            self.action(active, role, "approach-node", "move", [1, 0, 0])

            def gather():
                return self.action(active, role, "same-gather", "gather", "reed-bank")

            left, right = together(gather, gather)
            self.assertEqual(left, right)
            self.assertEqual(self.enter(active, role)["campaign"]["items"]["reed"], 1)
            self.assertEqual(self.call("GET", "/characters", other), {"characters": []})

    def test_gather_replay_after_process_stops_at_each_write_and_reply_checkpoint(self):
        """Verify one durable gather result after restarting from each checkpoint."""
        credentials = self.directory / "accounts.json"
        credentials.write_text(json.dumps(ACCOUNTS), encoding="utf-8")
        prepared = self.database
        with self.serve():
            token = self.login(TEST_KEY, "local")
            role = self.create(token, "Gatherer")
            self.enter(token, role)
            for x in range(1, 5):
                self.action(token, role, f"field-step-{x}", "move", [x, 0, 0])
            self.action(token, role, "enter-field", "travel", "field-path")
            before = self.action(token, role, "approach-node", "move", [1, 0, 0])["campaign"]

        for phase in ("before-write", "before-reply", "after-reply"):
            with self.subTest(phase=phase):
                self.database = self.directory / f"{phase}.sqlite3"
                with (
                    closing(sqlite3.connect(prepared.as_uri() + "?mode=ro", uri=True)) as source,
                    closing(sqlite3.connect(self.database)) as destination,
                ):
                    source.backup(destination)

                crash_at = None if phase == "after-reply" else phase
                acknowledged = None
                with self.cli(credentials, crash_at=crash_at) as process:
                    token = self.login(TEST_KEY, "local")
                    self.enter(token, role)
                    if crash_at is not None:
                        with self.assertRaises(ConnectionResetError):
                            self.action(token, role, "collect", "gather", "reed-bank")
                        self.assertEqual(process.wait(timeout=5), 73)
                    else:
                        acknowledged = self.action(token, role, "collect", "gather", "reed-bank")

                with closing(sqlite3.connect(self.database)) as database:
                    row = database.execute(
                        """
                        SELECT response FROM campaign_requests WHERE character_id = ? AND request_id = 'collect'
                    """,
                        (role["id"],),
                    ).fetchone()
                receipt = json.loads(row[0]) if row is not None else None
                self.assertEqual(receipt is None, phase == "before-write")

                with self.cli(credentials):
                    token = self.login(TEST_KEY, "local")
                    restored = self.enter(token, role)["campaign"]
                    self.assertEqual(restored, before if receipt is None else receipt["campaign"])
                    replayed = self.action(token, role, "collect", "gather", "reed-bank")
                    if receipt is not None:
                        self.assertEqual(replayed, receipt)
                    if acknowledged is not None:
                        self.assertEqual(replayed, acknowledged)
                    self.assertEqual(self.action(token, role, "collect", "gather", "reed-bank"), replayed)
                    self.assertEqual(replayed["campaign"]["state_version"], before["state_version"] + 1)
                    self.assertEqual(replayed["campaign"]["items"]["reed"], 1)
                    self.assertEqual(self.enter(token, role)["campaign"], replayed["campaign"])

    def test_legacy_roles_belong_to_local_account_only(self):
        with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
            database.executescript("""
                CREATE TABLE characters (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE
                );
                INSERT INTO characters VALUES (7, 'Existing', 'existing');
                CREATE TABLE met_guide (character_id INTEGER PRIMARY KEY REFERENCES characters (id));
                INSERT INTO met_guide VALUES (7);
            """)
        role = {"id": 7, "name": "Existing"}
        with self.serve():
            first, second = self.sign_in_both()
            self.assertEqual(self.call("GET", "/characters", first)["characters"], [role])
            self.assertEqual(self.call("GET", "/characters", second)["characters"], [])
            self.assertTrue(self.enter(first, role)["quest"]["complete"])
            self.enter(second, role, status=404)
        with self.serve():
            first = self.login(TEST_KEY, "local")
            self.assertEqual(self.call("GET", "/characters", first)["characters"], [role])

    def test_account_config_validation(self):
        invalid = ({}, {"first": TEST_KEY, "second": TEST_KEY}, {"with.dot": TEST_KEY}, {"valid": "too-short"})
        for accounts in invalid:
            with self.subTest(count=len(accounts)), self.assertRaises(ValueError):
                LocalWorldServer(self.database, accounts=accounts, port=0)

        credentials = self.directory / "duplicate-id.json"
        credentials.write_text(f'{{"local":"{TEST_KEY}","local":"{OTHER_KEY}"}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate account id"):
            read_account_file(credentials)

    def test_cli_recovers_both_accounts_after_process_stop_and_key_rotation(self):
        credentials = self.directory / "accounts.json"
        credentials.write_text(json.dumps(ACCOUNTS), encoding="utf-8")
        with self.cli(credentials):
            first, second = self.sign_in_both()
            left, right = together(lambda: self.create(first, "East"), lambda: self.create(second, "West"))
            together(lambda: self.enter(first, left), lambda: self.enter(second, right))
            first_move, second_move = together(
                lambda: self.action(first, left, "east", "move", [1, 0, 0]),
                lambda: self.action(second, right, "west", "move", [0, 0, 1]),
            )

        new_key = "replacement-key-only-for-the-restart-test"
        credentials.write_text(json.dumps({"local": TEST_KEY, "second": new_key}), encoding="utf-8")
        with self.cli(credentials):
            self.call("GET", "/characters", first, status=401)
            self.call("GET", "/characters", second, status=401)
            self.call("POST", "/session", OTHER_KEY, status=401)
            new_first, new_second = together(
                lambda: self.login(TEST_KEY, "local"),
                lambda: self.login(new_key, "second"),
            )
            self.assertEqual(self.enter(new_first, left)["campaign"], first_move["campaign"])
            self.assertEqual(self.enter(new_second, right)["campaign"], second_move["campaign"])


if __name__ == "__main__":
    unittest.main()
