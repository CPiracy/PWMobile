from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from local_world import LocalWorldServer
from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request


ACCOUNTS = {"sender": TEST_KEY, "recipient": OTHER_KEY, "observer": "local-trade-observer-test-access-key"}


class LocalTradeTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "trade.sqlite3"
        self.now = 2_000
        self.roles = {}
        self.request_number = 0

    @contextmanager
    def serve(self):
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                self.tokens = {}
                for account, key in ACCOUNTS.items():
                    status, session = request(self.port, "POST", "/session", key)
                    self.assertEqual(status, 201, session)
                    self.tokens[account] = session["token"]
                    if account not in self.roles:
                        self.roles[account] = self.call(account, "POST", "/characters", {"name": account},
                                                        status=201)["id"]
                    self.call(account, "POST", "/world/enter", {
                        "character_id": self.roles[account], "locale": "EN",
                    })
                yield
            finally:
                server.shutdown()
                worker.join()

    def call(self, account, method, path, body=None, *, status=200):
        actual, response = request(self.port, method, path, self.tokens.get(account), body)
        self.assertEqual(actual, status, response)
        return response

    def act(self, account, action, target=None, *, key=None, status=200, **extra):
        self.request_number += 1
        body = {"character_id": self.roles[account], "request_id": key or f"trade-{self.request_number}",
                "action": action, "target": target, **extra}
        return self.call(account, "POST", "/world/action", body, status=status)

    def world(self, account):
        return self.call(account, "GET", "/world/state")["campaign"]

    def trades(self, account):
        return self.call(account, "GET", "/world/trades")["trades"]

    def gather_reed(self):
        for x in (1, 2, 3):
            self.act("sender", "move", [x, 0, 0])
        self.act("sender", "travel", "field-path")
        self.act("sender", "move", [1, 0, 0])
        return self.act("sender", "gather", "reed-bank")["campaign"]

    def offer(self):
        terms = {"role_id": self.roles["recipient"], "give": "reed", "receive": "tonic"}
        return self.act("sender", "trade_offer", terms, key="offer")["trade"]

    def test_addressed_offer_is_private_and_transfer_survives_restart(self):
        """Settle two normal tutorial inventories once under the agreed terms."""
        with self.serve():
            self.assertEqual(self.gather_reed()["items"], {"tonic": 1, "reed": 1})
            pending = self.offer()
            self.assertEqual(self.offer(), pending)
            self.assertEqual(pending["status"], "pending")
            self.assertEqual(self.trades("sender"), [pending])
            self.assertEqual(self.trades("recipient"), [pending])
            self.assertEqual(self.trades("observer"), [])
            for account in ("sender", "observer"):
                self.act(account, "trade_accept", pending["id"], status=404)
            self.act("observer", "trade_cancel", pending["id"], status=404)
            self.assertEqual(self.world("sender")["items"], {"tonic": 1, "reed": 1})
            self.assertEqual(self.world("recipient")["items"], {"tonic": 1})

        with self.serve():
            self.assertEqual(self.trades("recipient"), [pending])
            sender_before = self.world("sender")
            accepted = self.act("recipient", "trade_accept", pending["id"], key="accept")
            self.assertEqual(accepted["trade"], {**pending, "status": "accepted"})
            self.assertEqual(accepted["campaign"]["items"], {"reed": 1})
            sender_after = self.world("sender")
            self.assertEqual(sender_after["items"], {"tonic": 2})
            self.assertEqual(sender_after["state_version"], sender_before["state_version"] + 1)
            self.assertEqual(self.act("sender", "wait", state_version=sender_before["state_version"], status=409),
                             {"error": "stale_world_state"})
            for field in ("scene", "position", "quests", "health", "energy", "coins"):
                self.assertEqual(sender_before[field], sender_after[field])

        with self.serve():
            self.assertEqual(self.trades("sender"), [accepted["trade"]])
            self.assertEqual(self.act("recipient", "trade_accept", pending["id"], key="accept"), accepted)
            self.act("recipient", "trade_accept", pending["id"], status=409)
            self.assertEqual(self.world("sender"), sender_after)
            self.assertEqual(self.world("recipient"), accepted["campaign"])

    def test_spent_offer_fails_then_expires_without_a_transfer(self):
        """Keep both bags intact when one promised item is gone or time expires."""
        with self.serve():
            self.gather_reed()
            pending = self.offer()
            self.act("sender", "move", [0, 0, 0])
            self.act("sender", "sell", "reed")
            before = {account: self.world(account) for account in ("sender", "recipient")}
            self.assertEqual(self.act("recipient", "trade_accept", pending["id"], status=409),
                             {"error": "trade_item_unavailable"})
            self.assertEqual(self.trades("recipient"), [pending])
            self.now = pending["expires_at"]
            self.assertEqual(self.trades("recipient"), [{**pending, "status": "expired"}])
            self.assertEqual(self.act("recipient", "trade_accept", pending["id"], status=409),
                             {"error": "trade_closed"})
            self.assertEqual({account: self.world(account) for account in before}, before)

    def test_concurrent_accept_and_cancel_have_one_outcome(self):
        """Serialize both accounts' decisions with the transfer of both items."""
        with self.serve():
            self.gather_reed()
            pending = self.offer()

            def decide(account, action):
                return request(self.port, "POST", "/world/action", self.tokens[account], {
                    "character_id": self.roles[account], "request_id": action,
                    "action": action, "target": pending["id"],
                })

            results = together(lambda: decide("recipient", "trade_accept"),
                               lambda: decide("sender", "trade_cancel"))
            self.assertEqual(sorted(status for status, _ in results), [200, 409])
            outcome = next(response["trade"] for status, response in results if status == 200)
            self.assertEqual(self.trades("sender"), [outcome])
            self.assertEqual(self.trades("recipient"), [outcome])
            bags = [self.world(account)["items"] for account in ("sender", "recipient")]
            if outcome["status"] == "accepted":
                self.assertEqual(bags, [{"tonic": 2}, {"reed": 1}])
            else:
                self.assertEqual(outcome["status"], "cancelled")
                self.assertEqual(bags, [{"tonic": 1, "reed": 1}, {"tonic": 1}])

    def test_failed_recipient_write_rolls_back_both_inventories_and_the_decision(self):
        """Retry the same acceptance after a failed second inventory write."""
        with self.serve():
            self.gather_reed()
            self.act("recipient", "wait")
            pending = self.offer()
            before = {account: self.world(account) for account in ("sender", "recipient")}
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_recipient_trade_state BEFORE UPDATE ON campaign_state
                    WHEN NEW.character_id = (SELECT id FROM characters WHERE name = 'recipient')
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(self.act("recipient", "trade_accept", pending["id"], key="retry", status=503),
                             {"error": "storage_unavailable"})
            self.assertEqual({account: self.world(account) for account in before}, before)
            self.assertEqual(self.trades("sender"), [pending])
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_recipient_trade_state")
            accepted = self.act("recipient", "trade_accept", pending["id"], key="retry")
            self.assertEqual(accepted["campaign"]["items"], {"reed": 1})
            self.assertEqual(self.world("sender")["items"], {"tonic": 2})
            self.assertEqual(self.trades("sender"), [{**pending, "status": "accepted"}])
