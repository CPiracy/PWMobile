"""Verify first-order bonuses on the local synthetic checkout endpoint."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from listeners import running_listeners
from test_local_world import request

from pwm.api.local_world import LocalWorldServer
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_shop import BOUND_INGOTS, MAX_BALANCE, save_wallet_balance, wallet_balance

ACCOUNTS = {
    "local": "local-synthetic-checkout-fixture-key",
    "other": "foreign-synthetic-checkout-fixture-key",
}
PRODUCTS = {"paper-pack": 17}
PROFILE = {"products": PRODUCTS, "first_bonus": 9}


class TestRechargeBonusTest(unittest.TestCase):
    def setUp(self):
        """Allocate one test database that can be reopened across runs."""
        self.database = Path(self.enterContext(TemporaryDirectory())) / "checkout.sqlite3"

    @contextmanager
    def serve(self, profile):
        """Run the local HTTP endpoint with the requested test catalog.

        Args:
            profile: Synthetic checkout catalog for this server run.

        Yields:
            The HTTP world and its wallet service.
        """
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS) as world:
            with GlobalGameServer(
                world, 0, Scene(731, (1.0, 2.0, 3.0)), send_mask=b"local-test", test_recharges=profile
            ) as game:
                world.game = game
                with running_listeners(world):
                    yield world, game

    def token(self, world, account="local"):
        """Get a bearer token for one configured test account.

        Args:
            world: Running local HTTP service.
            account: Test account name.

        Returns:
            The bearer token for the configured account.
        """
        status, response = request(world.server_port, "POST", "/session", ACCOUNTS[account])
        self.assertEqual(status, 201, response)
        return response["token"]

    def order(self, world, token, role, action, order_id):
        """Execute a test order request through the existing wallet route.

        Args:
            world: Running local HTTP service.
            token: Bearer token authenticating the caller.
            role: Character selected by the request path.
            action: Order action.
            order_id: Identifier to use for this test order.

        Returns:
            HTTP status and JSON response.
        """
        body = {"action": action, "order_id": order_id}
        if action == "start":
            body["product"] = "paper-pack"
        return request(world.server_port, "POST", f"/characters/{role}/wallet/test-recharges", token, body)

    def test_concurrent_orders_share_one_bonus_and_refund_once_after_restart(self):
        """Race two roles and duplicate requests for each order on the same account."""
        with self.serve(PROFILE) as (world, game):
            owner = self.token(world)
            roles = [game.create_role("local", name, {2: 0, 3: 1}, ())["id"] for name in ("First", "Second")]
            for role in roles:
                self.assertEqual(self.order(world, owner, role, "start", "shared")[0], 200)

        for action in ("confirm", "refund"):
            with self.serve(PROFILE) as (world, _):
                owner = self.token(world)
                ready = Barrier(4, timeout=5)

                def submit(role):
                    ready.wait()
                    return self.order(world, owner, role, action, "shared")

                with ThreadPoolExecutor(max_workers=4) as pool:
                    results = list(pool.map(submit, roles * 2))
                self.assertEqual(results[:2], results[2:])
                self.assertEqual([status for status, _ in results], [200] * 4)
                receipts = [receipt for _, receipt in results[:2]]
                self.assertCountEqual([row["balance_after"] for row in receipts], [17, 26])
                with closing(world.connect()) as database:
                    for role, receipt in zip(roles, receipts):
                        expected = receipt["balance_after"] if action == "confirm" else 0
                        self.assertEqual(wallet_balance(database, role, BOUND_INGOTS, 0), expected)
                        if action == "refund":
                            self.assertEqual(receipt["balance_after_refund"], 0)

    def test_first_confirmation_is_account_wide_and_receipt_survives_restart(self):
        """Credit one account bonus and keep the original receipt when its catalog changes."""
        with self.serve(PROFILE) as (world, game):
            owner, foreign = self.token(world), self.token(world, "other")
            first = game.create_role("local", "Paper Receiver", {2: 0, 3: 1}, ())["id"]
            second = game.create_role("local", "Next Receiver", {2: 0, 3: 1}, ())["id"]
            outsider = game.create_role("other", "Other Receiver", {2: 0, 3: 1}, ())["id"]
            pending = {"order_id": "paper-order", "product": "paper-pack", "amount": 17, "state": "pending"}
            self.assertEqual(self.order(world, owner, first, "start", "paper-order"), (200, pending))
            self.assertEqual(
                self.order(world, owner, first, "cancel", "paper-order"), (200, pending | {"state": "cancelled"})
            )
            self.assertEqual(self.order(world, owner, first, "confirm", "paper-order")[0], 409)
            self.assertEqual(self.order(world, owner, second, "start", "paper-order"), (200, pending))
            self.assertEqual(self.order(world, foreign, second, "confirm", "paper-order")[0], 404)

        with self.serve(PROFILE) as (world, _):
            owner, foreign = self.token(world), self.token(world, "other")
            credited = pending | {"state": "confirmed", "first_bonus": 9, "balance_after": 26}
            self.assertEqual(self.order(world, owner, second, "confirm", "paper-order"), (200, credited))
            self.assertEqual(self.order(world, owner, second, "confirm", "paper-order"), (200, credited))
            self.assertEqual(self.order(world, owner, first, "start", "next-order")[0], 200)
            self.assertEqual(self.order(world, foreign, outsider, "start", "paper-order")[0], 200)
            self.assertEqual(self.order(world, foreign, outsider, "confirm", "paper-order"), (200, credited))

        with self.serve({"products": {}, "first_bonus": 13}) as (world, _):
            owner = self.token(world)
            self.assertEqual(self.order(world, owner, second, "confirm", "paper-order"), (200, credited))
            ordinary = pending | {"order_id": "next-order", "state": "confirmed", "balance_after": 17}
            self.assertEqual(self.order(world, owner, first, "confirm", "next-order"), (200, ordinary))
            with closing(world.connect()) as database:
                self.assertEqual(wallet_balance(database, first, BOUND_INGOTS, 0), 17)
                self.assertEqual(wallet_balance(database, second, BOUND_INGOTS, 0), 26)

    def test_disabled_checkout_rejects_saved_order_at_domain_boundary(self):
        """Disable all domain actions on a previously confirmed test order."""
        from pwm.db import recharges
        from pwm.game.lab_test_recharges import apply_test_recharge
        from pwm.game.local_rules import RuleError

        with self.serve(PROFILE) as (world, game):
            owner = self.token(world)
            role = game.create_role("local", "Retired Checkout", {2: 0, 3: 1}, ())["id"]
            self.assertEqual(self.order(world, owner, role, "start", "paper-order")[0], 200)
            self.assertEqual(self.order(world, owner, role, "confirm", "paper-order")[0], 200)

        with self.serve(None) as (world, game):
            self.assertIsNone(game.test_recharges)
            self.assertIsNone(game.weekly_recharge)
            self.assertFalse(game.recharge_catalog)
            for action in ("start", "confirm", "cancel", "refund"):
                with self.subTest(action=action):
                    body = {"action": action, "order_id": "paper-order"}
                    if action == "start":
                        body["product"] = "paper-pack"
                    with self.assertRaisesRegex(RuleError, "test_recharge_disabled") as error:
                        with world.transaction(write=True) as database:
                            apply_test_recharge(database, "local", role, body, game.test_recharges, 0, world.clock())
                    self.assertEqual(error.exception.status, 404)
            with closing(world.connect()) as database:
                self.assertEqual(wallet_balance(database, role, BOUND_INGOTS, 0), 26)
                saved = recharges.order(database, role, "paper-order")
                self.assertEqual(saved["state"], "confirmed")
                self.assertIsNone(saved["balance_after_refund"])

    def test_failed_write_leaves_order_pending_and_first_bonus_available(self):
        """Roll back the whole credit before another role takes the first bonus."""
        with self.serve(PROFILE) as (world, game):
            owner = self.token(world)
            first = game.create_role("local", "Blocked Receiver", {2: 0, 3: 1}, ())["id"]
            second = game.create_role("local", "Spare Receiver", {2: 0, 3: 1}, ())["id"]
            pending = {"order_id": "paper-order", "product": "paper-pack", "amount": 17, "state": "pending"}
            self.assertEqual(self.order(world, owner, first, "start", "paper-order"), (200, pending))
            self.assertEqual(self.order(world, owner, second, "start", "paper-order"), (200, pending))
            with closing(world.connect()) as database, database:
                save_wallet_balance(database, first, BOUND_INGOTS, MAX_BALANCE - 17)
            self.assertEqual(
                self.order(world, owner, first, "confirm", "paper-order"), (409, {"error": "wallet_balance_limit"})
            )
            self.assertEqual(self.order(world, owner, first, "start", "paper-order"), (200, pending))
            with closing(world.connect()) as database, database:
                self.assertEqual(wallet_balance(database, first, BOUND_INGOTS, 0), MAX_BALANCE - 17)
                save_wallet_balance(database, first, BOUND_INGOTS, 0)
            for write in ("UPDATE ON global_wallet", "UPDATE ON lab_test_recharges WHEN NEW.state = 'confirmed'"):
                with self.subTest(write=write), closing(world.connect()) as database, database:
                    database.execute(f"CREATE TRIGGER skip_credit BEFORE {write} BEGIN SELECT RAISE(IGNORE); END")
                    try:
                        self.assertEqual(
                            self.order(world, owner, first, "confirm", "paper-order"),
                            (503, {"error": "storage_unavailable"}),
                        )
                        self.assertEqual(self.order(world, owner, first, "start", "paper-order"), (200, pending))
                        self.assertEqual(wallet_balance(database, first, BOUND_INGOTS, 0), 0)
                    finally:
                        database.execute("DROP TRIGGER skip_credit")

        with self.serve(PROFILE) as (world, _):
            owner = self.token(world)
            self.assertEqual(
                self.order(world, owner, second, "confirm", "paper-order"),
                (200, pending | {"state": "confirmed", "first_bonus": 9, "balance_after": 26}),
            )
            self.assertEqual(
                self.order(world, owner, first, "confirm", "paper-order"),
                (200, pending | {"state": "confirmed", "balance_after": 17}),
            )

    def test_legacy_checkout_history_migrates_and_keeps_its_receipt(self):
        """Keep old confirmations eligible for replay and ineligible for a first bonus."""
        with self.serve(PRODUCTS) as (world, game):
            owner, other = self.token(world), self.token(world, "other")
            prior = game.create_role("local", "Prior Receiver", {2: 0, 3: 1}, ())["id"]
            sibling = game.create_role("local", "Same Account", {2: 0, 3: 1}, ())["id"]
            fresh = game.create_role("other", "Fresh Receiver", {2: 0, 3: 1}, ())["id"]
            self.assertEqual(self.order(world, owner, prior, "start", "paper-order")[0], 200)
            self.assertEqual(self.order(world, other, fresh, "start", "paper-order")[0], 200)
            legacy = {
                "order_id": "paper-order",
                "product": "paper-pack",
                "amount": 17,
                "state": "confirmed",
                "balance_after": 17,
            }
            self.assertEqual(self.order(world, owner, prior, "confirm", "paper-order"), (200, legacy))
            with closing(world.connect()) as database, database:
                columns = {row["name"] for row in database.execute("PRAGMA table_info(lab_test_recharges)")}
                if "first_bonus" in columns:
                    database.execute("ALTER TABLE lab_test_recharges DROP COLUMN first_bonus")
                if "balance_after_refund" in columns:
                    database.execute("ALTER TABLE lab_test_recharges DROP COLUMN balance_after_refund")

        with self.serve(PROFILE) as (world, _):
            owner, other = self.token(world), self.token(world, "other")
            self.assertEqual(self.order(world, owner, prior, "confirm", "paper-order"), (200, legacy))
            refunded = legacy | {"state": "refunded", "balance_after_refund": 0}
            self.assertEqual(self.order(world, owner, prior, "refund", "paper-order"), (200, refunded))
            self.assertEqual(self.order(world, owner, prior, "refund", "paper-order"), (200, refunded))
            self.assertEqual(self.order(world, owner, sibling, "start", "paper-order")[0], 200)
            self.assertEqual(self.order(world, owner, sibling, "confirm", "paper-order"), (200, legacy))
            self.assertEqual(
                self.order(world, other, fresh, "confirm", "paper-order"),
                (200, legacy | {"first_bonus": 9, "balance_after": 26}),
            )

    def test_refund_reverses_the_original_grant_once_and_keeps_confirmation_history(self):
        """Reverse the saved credit and bonus atomically through the private HTTP route."""
        with self.serve(PROFILE) as (world, game):
            owner, foreign = self.token(world), self.token(world, "other")
            first = game.create_role("local", "Refund Receiver", {2: 0, 3: 1}, ())["id"]
            second = game.create_role("local", "Later Receiver", {2: 0, 3: 1}, ())["id"]
            self.assertEqual(self.order(world, owner, first, "start", "paper-order")[0], 200)
            self.assertEqual(
                self.order(world, owner, first, "refund", "paper-order"),
                (409, {"error": "test_recharge_not_confirmed"}),
            )
            confirmed = {
                "order_id": "paper-order",
                "product": "paper-pack",
                "amount": 17,
                "state": "confirmed",
                "first_bonus": 9,
                "balance_after": 26,
            }
            self.assertEqual(self.order(world, owner, first, "confirm", "paper-order"), (200, confirmed))
            self.assertEqual(self.order(world, foreign, first, "refund", "paper-order")[0], 404)
            with closing(world.connect()) as database, database:
                save_wallet_balance(database, first, BOUND_INGOTS, 25)
            self.assertEqual(
                self.order(world, owner, first, "refund", "paper-order"),
                (409, {"error": "insufficient_test_recharge_balance"}),
            )
            self.assertEqual(self.order(world, owner, first, "start", "paper-order"), (200, confirmed))
            with closing(world.connect()) as database, database:
                self.assertEqual(wallet_balance(database, first, BOUND_INGOTS, 0), 25)
                save_wallet_balance(database, first, BOUND_INGOTS, 31)

        with self.serve({"products": {}, "first_bonus": 13}) as (world, _):
            owner = self.token(world)
            refunded = confirmed | {"state": "refunded", "balance_after_refund": 5}
            with closing(world.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_refund BEFORE UPDATE OF balance_after_refund ON lab_test_recharges
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.order(world, owner, first, "refund", "paper-order"), (503, {"error": "storage_unavailable"})
            )
            with closing(world.connect()) as database, database:
                self.assertEqual(wallet_balance(database, first, BOUND_INGOTS, 0), 31)
                database.execute("DROP TRIGGER skip_refund")
            self.assertEqual(self.order(world, owner, first, "refund", "paper-order"), (200, refunded))

        with self.serve(PROFILE) as (world, _):
            owner = self.token(world)
            self.assertEqual(self.order(world, owner, first, "refund", "paper-order"), (200, refunded))
            self.assertEqual(self.order(world, owner, first, "confirm", "paper-order"), (200, confirmed))
            self.assertEqual(self.order(world, owner, first, "start", "paper-order"), (200, refunded))
            self.assertEqual(self.order(world, owner, second, "start", "later-order")[0], 200)
            ordinary = {
                "order_id": "later-order",
                "product": "paper-pack",
                "amount": 17,
                "state": "confirmed",
                "balance_after": 17,
            }
            self.assertEqual(self.order(world, owner, second, "confirm", "later-order"), (200, ordinary))
            with closing(world.connect()) as database:
                self.assertEqual(wallet_balance(database, first, BOUND_INGOTS, 0), 5)
                self.assertEqual(wallet_balance(database, second, BOUND_INGOTS, 0), 17)
