import sqlite3
import unittest
from unittest.mock import patch

from pwm.game import local_guild
from pwm.game.global_inventory import BAG_SCHEMA, KITBAG_SCHEMA, add_items, load_bag, parse_bag
from pwm.game.global_shop import WALLET_SCHEMA, YUANBAO, save_wallet_balance, wallet_balance
from pwm.game.local_auction_bid import (
    BID_CREDIT_CURRENCY,
    MAX_BID_CREDITS,
    active_world_item_lots,
    advance_event_rewards,
    close_bid_lot,
    create_bid_lot,
    create_event_reward,
    event_payouts,
    initialize,
    place_bid,
    read_bid_lot,
    sale_history,
)
from pwm.game.local_rules import RuleError


class LocalAuctionBidTest(unittest.TestCase):
    def setUp(self):
        """Create a synthetic lot with two independently funded bidders."""
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY)")
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY REFERENCES characters (id))")
        self.database.execute(WALLET_SCHEMA)
        initialize(self.database)
        with self.database:
            self.database.execute("INSERT INTO characters VALUES (1), (2), (3)")
            self.database.execute("INSERT INTO global_roles VALUES (1), (2), (3)")
            save_wallet_balance(self.database, 2, BID_CREDIT_CURRENCY, 70)
            save_wallet_balance(self.database, 3, BID_CREDIT_CURRENCY, 100)
            save_wallet_balance(self.database, 2, YUANBAO, 700)
            save_wallet_balance(self.database, 3, YUANBAO, 1000)
        self.lot_id = create_bid_lot(self.database, 1, 200, lambda: 90)

    def balances(self):
        """Read the available balances of the two funded bidders."""
        return tuple(wallet_balance(self.database, role_id, BID_CREDIT_CURRENCY, 0) for role_id in (2, 3))

    def test_create_and_read_bid_lot(self):
        """Expose a persisted lot and reject invalid deadlines and owners."""
        self.assertEqual(
            read_bid_lot(self.database, self.lot_id),
            {
                "lot_id": self.lot_id,
                "owner_id": 1,
                "expires_at": 200,
                "bidder_id": None,
                "amount": 0,
                "closed_at": None,
            },
        )
        self.assertIsNone(read_bid_lot(self.database, self.lot_id + 1))
        expected = tuple(self.database.iterdump())
        for owner_id, expires_at, error in (
            (1, 90, "invalid_auction_expiry"),
            (1, True, "invalid_auction_expiry"),
            (4, 200, "character_not_found"),
        ):
            with self.subTest(owner_id=owner_id, expires_at=expires_at):
                with self.assertRaisesRegex(RuleError, f"^{error}$"):
                    create_bid_lot(self.database, owner_id, expires_at, lambda: 90)
                self.assertEqual(tuple(self.database.iterdump()), expected)

    def test_deadlines_use_the_time_at_the_start_of_the_write(self):
        """Use a time sample taken after the write transaction begins."""

        def deadline():
            """Require the clock to run while the deadline can still govern the write."""
            self.assertTrue(self.database.in_transaction)
            return 200

        with self.assertRaisesRegex(RuleError, "^auction_lot_unavailable$"):
            place_bid(self.database, self.lot_id, 2, 20, deadline, initial=0)
        with self.assertRaisesRegex(RuleError, "^invalid_auction_expiry$"):
            create_bid_lot(self.database, 1, 200, deadline)
        self.assertEqual(self.balances(), (70, 100))
        self.assertTrue(close_bid_lot(self.database, self.lot_id, deadline, initial=0))
        self.assertEqual(read_bid_lot(self.database, self.lot_id)["closed_at"], 200)

    def test_outbid_refunds_previous_leader_and_reserves_new_amount(self):
        """Reserve the first amount, charge only a raise, then transfer the hold."""
        place_bid(self.database, self.lot_id, 2, 50, lambda: 100, initial=0)
        self.assertEqual(self.balances(), (20, 100))
        place_bid(self.database, self.lot_id, 2, 65, lambda: 101, initial=0)
        self.assertEqual(self.balances(), (5, 100))
        place_bid(self.database, self.lot_id, 3, 80, lambda: 102, initial=0)
        self.assertEqual(self.balances(), (70, 20))
        state = read_bid_lot(self.database, self.lot_id)
        self.assertEqual((state["bidder_id"], state["amount"]), (3, 80))
        self.assertEqual(tuple(wallet_balance(self.database, role_id, YUANBAO, 0) for role_id in (2, 3)), (700, 1000))

    def test_invalid_bids_do_not_change_lot_or_wallets(self):
        """Reject invalid, non-increasing, unaffordable, owned, or expired bids."""
        place_bid(self.database, self.lot_id, 2, 50, lambda: 100, initial=0)
        expected = tuple(self.database.iterdump())
        for role_id, amount, now, error in (
            (3, False, 101, "invalid_auction_bid"),
            (3, 0, 101, "invalid_auction_bid"),
            (3, -1, 101, "invalid_auction_bid"),
            (3, MAX_BID_CREDITS + 1, 101, "invalid_auction_bid"),
            (3, 49, 101, "auction_bid_too_low"),
            (2, 50, 101, "auction_bid_too_low"),
            (3, 101, 101, "auction_insufficient_funds"),
            (1, 51, 101, "own_auction_lot"),
            (3, 51, 200, "auction_lot_unavailable"),
        ):
            with self.subTest(role_id=role_id, amount=amount, now=now):
                with self.assertRaisesRegex(RuleError, f"^{error}$"):
                    place_bid(self.database, self.lot_id, role_id, amount, lambda: now, initial=0)
                self.assertEqual(tuple(self.database.iterdump()), expected)

    def test_missing_wallet_starts_from_profile_credits(self):
        """Use initial credits only before the dedicated wallet row exists."""
        lot_id = create_bid_lot(self.database, 3, 200, lambda: 90)
        self.assertEqual(place_bid(self.database, lot_id, 1, 12, lambda: 100, initial=25), 13)
        self.assertEqual(place_bid(self.database, lot_id, 1, 21, lambda: 101, initial=5), 4)
        self.assertTrue(close_bid_lot(self.database, lot_id, lambda: 102, owner_id=3, initial=5))
        self.assertEqual(wallet_balance(self.database, 1, BID_CREDIT_CURRENCY, 0), 25)

    def test_initial_credit_limit(self):
        """Reject invalid defaults and refund an entire maximum balance."""
        lot_id = create_bid_lot(self.database, 3, 200, lambda: 90)
        expected = tuple(self.database.iterdump())
        for initial in (False, -1, MAX_BID_CREDITS + 1):
            with self.subTest(initial=initial):
                with self.assertRaisesRegex(RuleError, "^invalid_bid_credit_balance$"):
                    place_bid(self.database, lot_id, 1, 1, lambda: 100, initial=initial)
                self.assertEqual(tuple(self.database.iterdump()), expected)
        self.assertEqual(place_bid(self.database, lot_id, 1, MAX_BID_CREDITS, lambda: 100, initial=MAX_BID_CREDITS), 0)
        self.assertTrue(close_bid_lot(self.database, lot_id, lambda: 200, initial=MAX_BID_CREDITS))
        self.assertEqual(wallet_balance(self.database, 1, BID_CREDIT_CURRENCY, 0), MAX_BID_CREDITS)

    def test_close_releases_hold_once(self):
        """Refund on seller cancellation or expiry and reject later bids."""
        for closed_at, owner_id in ((110, 1), (200, None)):
            with self.subTest(owner_id=owner_id):
                lot_id = create_bid_lot(self.database, 1, 200, lambda: 90)
                place_bid(self.database, lot_id, 2, 50, lambda: 100, initial=0)
                before_close = tuple(self.database.iterdump())
                for early_owner in (None, 3):
                    self.assertFalse(close_bid_lot(self.database, lot_id, lambda: 109, owner_id=early_owner, initial=0))
                    self.assertEqual(tuple(self.database.iterdump()), before_close)
                self.assertTrue(close_bid_lot(self.database, lot_id, lambda: closed_at, owner_id=owner_id, initial=0))
                self.assertFalse(close_bid_lot(self.database, lot_id, lambda: closed_at, owner_id=owner_id, initial=0))
                self.assertEqual(self.balances(), (70, 100))
                state = read_bid_lot(self.database, lot_id)
                self.assertEqual((state["bidder_id"], state["amount"], state["closed_at"]), (None, 0, closed_at))
                with self.assertRaisesRegex(RuleError, "^auction_lot_unavailable$"):
                    place_bid(self.database, lot_id, 3, 60, lambda: closed_at, initial=0)

    def test_event_payouts_conserve_credits_and_limit_the_difference_to_one(self):
        for price, fee in ((1, 0), (4, 0), (5, 1), (10, 1), (14, 1), (15, 2), (95, 10), (100, 10), (101, 10)):
            for count in (1, 3, 4, 36):
                with self.subTest(price=price, count=count):
                    roles = list(range(1, count + 1))
                    payouts = event_payouts(price, roles)
                    self.assertEqual(set(payouts), set(roles))
                    self.assertEqual(sum(payouts.values()) + fee, price)
                    self.assertLessEqual(max(payouts.values()) - min(payouts.values()), 1)

    def test_event_shares_survive_membership_changes_and_retry_once(self):
        item = 820702
        bag = parse_bag({"slots": 1, "items": {str(item): {"bound": False, "max_stack": 1}}})
        self.database.execute(BAG_SCHEMA)
        with self.database:
            self.database.execute("INSERT INTO characters VALUES (4), (5), (6)")
            self.database.execute("INSERT INTO global_roles VALUES (4), (5), (6)")
            stack = add_items(self.database, 1, bag, item, 1)[0]
        participants = [1, 4, 5, 6]
        with patch("pwm.game.local_auction_bid.membership", return_value={"id": 9}):
            lot = create_bid_lot(
                self.database,
                1,
                200,
                lambda: 90,
                bag=bag,
                item_guid=stack.guid,
                guild_only=True,
                event_participants=participants,
            )
            place_bid(self.database, lot, 3, 100, lambda: 160, initial=0, bag=bag)
        participants[-1] = 2

        def settle():
            return close_bid_lot(self.database, lot, lambda: 200, initial=0, viewer_id=1, bag=bag)

        with self.database:
            save_wallet_balance(self.database, 6, BID_CREDIT_CURRENCY, MAX_BID_CREDITS)
        before = tuple(self.database.iterdump())
        with self.assertRaisesRegex(RuleError, "wallet_balance_limit"):
            settle()
        self.assertEqual(tuple(self.database.iterdump()), before)
        with self.database:
            save_wallet_balance(self.database, 6, BID_CREDIT_CURRENCY, 0)
        before = tuple(self.database.iterdump())
        with patch("pwm.game.local_auction_bid.add_items", return_value=None):
            with self.assertRaisesRegex(RuleError, "auction_bid_delivery_no_space"):
                settle()
        self.assertEqual(tuple(self.database.iterdump()), before)
        self.assertTrue(settle())
        self.assertFalse(settle())
        amounts = [wallet_balance(self.database, role, BID_CREDIT_CURRENCY, 0) for role in (1, 4, 5, 6)]
        self.assertEqual(sorted(amounts), [22, 22, 23, 23])
        self.assertEqual(self.balances(), (70, 0))
        self.assertEqual([stack.item_id for stack in load_bag(self.database, 3).values()], [item])

    def reward(self, *, exclusive=False, key="final-1", roles=(1, 2)):
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            return create_event_reward(
                self.database, key, 9, roles, 820702, self.bag, 90, 200, exclusive=exclusive, world_duration=600
            )

    def test_event_reward_rolls_over_once_at_world_reset_without_a_seller(self):
        self.database.execute(BAG_SCHEMA)
        self.database.execute("ALTER TABLE characters ADD COLUMN name TEXT")
        self.bag = parse_bag({"slots": 1, "items": {"820702": {"bound": False, "max_stack": 1}}})
        lot = self.reward()
        self.assertEqual(self.reward(roles=(2, 1)), lot)
        with self.assertRaisesRegex(RuleError, "conflict"):
            self.reward(roles=(1, 3))
        self.assertFalse(close_bid_lot(self.database, lot, lambda: 160, initial=0, owner_id=1, bag=self.bag))
        self.assertFalse(close_bid_lot(self.database, lot, lambda: 200, initial=0, viewer_id=1, bag=self.bag))
        self.assertEqual(list(active_world_item_lots(self.database, 14399)), [])
        with self.assertRaisesRegex(RuleError, "unavailable"):
            place_bid(self.database, lot, 3, 100, lambda: 14399, initial=0, bag=self.bag)
        for _ in range(2):
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                advance_event_rewards(self.database, 14400)
                self.assertEqual([row[0] for row in active_world_item_lots(self.database, 14400)], [lot])
        place_bid(self.database, lot, 3, 100, lambda: 14400, initial=0, bag=self.bag)
        self.assertTrue(close_bid_lot(self.database, lot, lambda: 15000, initial=0, viewer_id=3, bag=self.bag))
        self.assertFalse(close_bid_lot(self.database, lot, lambda: 15001, initial=0, viewer_id=3, bag=self.bag))
        self.assertEqual(wallet_balance(self.database, 1, BID_CREDIT_CURRENCY, 0), 45)
        self.assertEqual(self.balances(), (115, 0))
        self.assertEqual([s.item_id for s in load_bag(self.database, 3).values()], [820702])
        self.assertEqual(self.reward(), lot)

    def test_legacy_event_history_never_reconstructs_random_shares(self):
        self.prepare_storage()
        self.database.execute("ALTER TABLE characters ADD COLUMN name TEXT")
        lot = self.reward()
        place_bid(self.database, lot, 3, 10, lambda: 14400, initial=0, bag=self.bag)
        self.assertTrue(close_bid_lot(self.database, lot, lambda: 15000, initial=0, viewer_id=3, bag=self.bag))
        self.database.execute("ALTER TABLE lab_auction_event_shares DROP COLUMN payout")
        self.database.row_factory = sqlite3.Row
        initialize(self.database)
        (receipt,) = sale_history(self.database, 1)
        self.assertEqual(receipt["price"], 10)
        self.assertNotIn("payout", receipt)
        self.assertNotIn("fee", receipt)

    def test_event_history_retains_drawn_shares_after_reopen_and_rejects_partial_recording(self):
        self.prepare_storage()
        self.database.execute("ALTER TABLE characters ADD COLUMN name TEXT")
        lot = self.reward()
        place_bid(self.database, lot, 3, 10, lambda: 14400, initial=0, bag=self.bag)
        self.database.execute("""
            CREATE TRIGGER skip_share_update BEFORE UPDATE OF payout ON lab_auction_event_shares
            WHEN NEW.role_id = 2 BEGIN SELECT RAISE(IGNORE); END
        """)
        before = tuple(self.database.iterdump())
        with self.assertRaises(sqlite3.IntegrityError):
            close_bid_lot(self.database, lot, lambda: 15000, initial=0, viewer_id=3, bag=self.bag)
        self.assertEqual(tuple(self.database.iterdump()), before)
        self.database.execute("DROP TRIGGER skip_share_update")
        with patch("pwm.game.local_auction_bid.sample", return_value=[2]):
            self.assertTrue(close_bid_lot(self.database, lot, lambda: 15000, initial=0, viewer_id=3, bag=self.bag))
        reopened = sqlite3.connect(":memory:")
        self.addCleanup(reopened.close)
        self.database.backup(reopened)
        reopened.row_factory = sqlite3.Row
        initialize(reopened)
        self.assertEqual(self.balances(), (75, 90))
        self.assertEqual(wallet_balance(reopened, 1, BID_CREDIT_CURRENCY, 0), 4)
        self.assertEqual(wallet_balance(reopened, 3, YUANBAO, 0), 1000)
        for role, payout in ((1, 4), (2, 5), (3, None)):
            (history,) = sale_history(reopened, role)
            self.assertEqual(history["price"], 10)
            self.assertEqual(history["guild_id"], 9)
            self.assertEqual(history["currency"], BID_CREDIT_CURRENCY)
            self.assertEqual(history["fee"], 1)
            self.assertEqual(history["side"], "buyer" if role == 3 else "participant")
            self.assertEqual(history.get("payout"), payout)
        self.assertEqual(sale_history(reopened, 4), [])

    def test_first_world_bid_after_reset_does_not_depend_on_viewing_the_list(self):
        self.database.execute(BAG_SCHEMA)
        self.bag = parse_bag({"slots": 1, "items": {"820702": {"bound": False, "max_stack": 1}}})
        lot = self.reward()
        place_bid(self.database, lot, 3, 100, lambda: 14400, initial=0, bag=self.bag)
        self.assertEqual(read_bid_lot(self.database, lot)["bidder_id"], 3)
        self.assertEqual(self.balances(), (70, 0))

    def test_event_reward_rollback_does_not_leave_a_partial_roster(self):
        self.bag = parse_bag({"slots": 1, "items": {"820702": {"bound": False, "max_stack": 1}}})
        self.database.execute("""
            CREATE TRIGGER skip_share BEFORE INSERT ON lab_auction_event_shares
            WHEN NEW.role_id = 2 BEGIN SELECT RAISE(IGNORE); END
        """)
        before = tuple(self.database.iterdump())
        with self.assertRaises(sqlite3.IntegrityError):
            self.reward()
        self.assertEqual(tuple(self.database.iterdump()), before)

    def prepare_storage(self):
        self.database.execute(BAG_SCHEMA)
        self.database.execute(KITBAG_SCHEMA)
        self.database.row_factory = sqlite3.Row
        local_guild.initialize(self.database)
        self.database.row_factory = None
        self.bag = parse_bag({"slots": 1, "items": {"820702": {"bound": False, "max_stack": 1}}})

    def test_member_can_leave_while_last_member_waits_for_pending_reward(self):
        self.prepare_storage()
        with self.database:
            self.database.execute("INSERT INTO local_guilds VALUES (9, 'East', 1)")
            self.database.executemany(
                """
                INSERT INTO local_guild_relationships (guild_id, character_id, accepted) VALUES (9, ?, 1)
            """,
                [(1,), (2,)],
            )
        lot = self.reward(exclusive=True)
        self.database.row_factory = sqlite3.Row
        with self.database:
            local_guild.leave(self.database, local_guild.membership(self.database, 2), 2)
        self.assertIsNone(local_guild.membership(self.database, 2))
        leader = local_guild.membership(self.database, 1)
        with self.assertRaisesRegex(RuleError, "guild_auction_pending"), self.database:
            local_guild.leave(self.database, leader, 1)
        self.assertTrue(close_bid_lot(self.database, lot, lambda: 200, initial=0, viewer_id=1, bag=self.bag))
        with self.database:
            local_guild.leave(self.database, leader, 1)
        self.assertIsNone(local_guild.membership(self.database, 1))

    def test_last_member_cannot_cancel_or_leave_during_either_auction_stage(self):
        self.prepare_storage()
        with self.database:
            self.database.execute("INSERT INTO local_guilds VALUES (9, 'East', 1)")
            self.database.execute("""
                INSERT INTO local_guild_relationships (guild_id, character_id, accepted) VALUES (9, 1, 1)
            """)
        lot = self.reward(roles=(1,))
        self.database.row_factory = sqlite3.Row
        leader = local_guild.membership(self.database, 1)
        for now in (199, 200, 14399, 14400, 14999, 15000):
            with self.subTest(now=now):
                with self.database:
                    self.database.execute("BEGIN IMMEDIATE")
                    advance_event_rewards(self.database, now, bag=self.bag, guild_storage_slots=1)
                before = tuple(self.database.iterdump())
                self.assertFalse(close_bid_lot(self.database, lot, lambda: now, initial=0, owner_id=1, bag=self.bag))
                reason = "guild_auction_pending" if now < 15000 else "guild_storage_not_empty"
                with self.assertRaisesRegex(RuleError, reason), self.database:
                    local_guild.leave(self.database, leader, 1)
                self.assertEqual(tuple(self.database.iterdump()), before)
        self.assertEqual(read_bid_lot(self.database, lot)["closure"], "guild_storage")

    def test_unsold_public_reward_waits_for_space_in_original_guild_storage(self):
        self.prepare_storage()
        with self.database:
            self.database.execute("INSERT INTO local_guilds VALUES (9, 'East', 1), (10, 'West', 2)")
            self.database.execute("INSERT INTO global_guild_storage VALUES (11, 9, 0, 100, 0, 1)")
        lot = self.reward()

        def advance(now):
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                advance_event_rewards(self.database, now, bag=self.bag, guild_storage_slots=1)

        advance(14999)
        self.assertNotIn("guild_id", read_bid_lot(self.database, lot))
        advance(15000)
        self.assertIsNone(read_bid_lot(self.database, lot)["closed_at"])
        with self.database:
            self.database.execute("DELETE FROM global_guild_storage WHERE guid = 11")
            self.database.execute("""
                CREATE TRIGGER skip_storage BEFORE INSERT ON global_guild_storage
                BEGIN SELECT RAISE(IGNORE); END
            """)
        before = tuple(self.database.iterdump())
        with self.assertRaises(sqlite3.IntegrityError):
            advance(15001)
        self.assertEqual(tuple(self.database.iterdump()), before)
        self.database.execute("DROP TRIGGER skip_storage")
        advance(15002)
        advance(15003)
        self.assertEqual(read_bid_lot(self.database, lot)["closure"], "guild_storage")
        self.assertEqual(
            self.database.execute("SELECT guild_id, slot, item_id, quantity FROM global_guild_storage").fetchall(),
            [(9, 0, 820702, 1)],
        )
        self.assertEqual(self.balances(), (70, 100))
        self.assertFalse(load_bag(self.database, 1))

    def test_calendar_edits_do_not_move_a_scheduled_public_round(self):
        self.prepare_storage()
        lot = self.reward()
        with patch("pwm.game.global_world_time.DAY_START_HOUR", 6), self.database:
            self.database.execute("BEGIN IMMEDIATE")
            advance_event_rewards(self.database, 14400)
            self.assertEqual(read_bid_lot(self.database, lot)["expires_at"], 15000)

    def test_late_settlement_stores_reward_without_extending_world_deadline(self):
        self.prepare_storage()
        with self.database:
            self.database.execute("INSERT INTO local_guilds VALUES (9, 'East', 1)")
        lot = self.reward()
        self.assertTrue(
            close_bid_lot(
                self.database, lot, lambda: 16000, initial=0, viewer_id=1, bag=self.bag, guild_storage_slots=1
            )
        )
        self.assertEqual(read_bid_lot(self.database, lot)["closure"], "guild_storage")
        self.assertEqual(self.database.execute("SELECT item_id FROM global_guild_storage").fetchall(), [(820702,)])

    def test_exclusive_event_reward_expires_without_credit_or_return(self):
        self.database.execute(BAG_SCHEMA)
        self.bag = parse_bag({"slots": 1, "items": {"820702": {"bound": False, "max_stack": 1}}})
        lot = self.reward(exclusive=True)
        self.assertTrue(close_bid_lot(self.database, lot, lambda: 200, initial=0, viewer_id=1, bag=self.bag))
        self.assertFalse(close_bid_lot(self.database, lot, lambda: 201, initial=0, viewer_id=1, bag=self.bag))
        self.assertEqual(read_bid_lot(self.database, lot)["closure"], "reclaimed")
        self.assertEqual(self.balances(), (70, 100))
        self.assertFalse(load_bag(self.database, 1))

    def test_event_representative_can_bid_without_becoming_a_seller(self):
        self.database.execute(BAG_SCHEMA)
        self.bag = parse_bag({"slots": 1, "items": {"820702": {"bound": False, "max_stack": 1}}})
        lot = self.reward()
        with patch("pwm.game.local_auction_bid.membership", return_value={"id": 9}):
            place_bid(self.database, lot, 1, 50, lambda: 160, initial=100, bag=self.bag)
        self.assertTrue(close_bid_lot(self.database, lot, lambda: 200, initial=100, viewer_id=1, bag=self.bag))
        self.assertEqual(read_bid_lot(self.database, lot)["closure"], "sold")
        self.assertEqual([s.item_id for s in load_bag(self.database, 1).values()], [820702])

    def test_event_lot_rejects_an_invalid_roster_before_reserving_the_item(self):
        bag = parse_bag({"slots": 1, "items": {"71": {"bound": False, "max_stack": 1}}})
        self.database.execute(BAG_SCHEMA)
        with self.database:
            stack = add_items(self.database, 1, bag, 71, 1)[0]
        before = tuple(self.database.iterdump())
        with patch("pwm.game.local_auction_bid.membership", return_value={"id": 9}):
            for roles in ([], [1, 1], [True], [999]):
                with self.subTest(roles=roles), self.assertRaises(RuleError):
                    create_bid_lot(
                        self.database,
                        1,
                        200,
                        lambda: 90,
                        bag=bag,
                        item_guid=stack.guid,
                        guild_only=True,
                        event_participants=roles,
                    )
                self.assertEqual(tuple(self.database.iterdump()), before)

    def test_world_item_cannot_be_cancelled_after_the_first_accepted_bid(self):
        self.database.execute(BAG_SCHEMA)
        bag = parse_bag({"slots": 1, "items": {"820702": {"bound": False, "max_stack": 1}}})
        with self.database:
            stack = add_items(self.database, 1, bag, 820702, 1)[0]
        lot = create_bid_lot(self.database, 1, 200, lambda: 90, bag=bag, item_guid=stack.guid)
        for bidder, price, now in ((2, 30, 100), (3, 45, 199)):
            place_bid(self.database, lot, bidder, price, lambda: now, initial=0, bag=bag)
            before = tuple(self.database.iterdump())
            self.assertFalse(close_bid_lot(self.database, lot, lambda: now, initial=0, owner_id=1, bag=bag))
            self.assertEqual(tuple(self.database.iterdump()), before)
        self.assertEqual(self.balances(), (70, 55))
        self.assertTrue(close_bid_lot(self.database, lot, lambda: 200, initial=0, owner_id=1, bag=bag))
        self.assertEqual(read_bid_lot(self.database, lot)["closure"], "sold")
        self.assertEqual(wallet_balance(self.database, 1, BID_CREDIT_CURRENCY, 0), 45)
        self.assertEqual(load_bag(self.database, 3)[0].item_id, 820702)

    def test_delivery_returns_on_seller_cancellation_or_expiry_without_bid(self):
        """Distinguish a cancelled sale from an expired unsold delivery."""
        item = 820702
        bag = parse_bag({"slots": 1, "items": {str(item): {"bound": False, "max_stack": 1}}})
        self.database.execute(BAG_SCHEMA)
        for outcome, closed_at in (("cancelled", 110), ("expired", 200)):
            with self.subTest(outcome=outcome):
                with self.database:
                    stack = add_items(self.database, 1, bag, item, 1)[0]
                lot = create_bid_lot(self.database, 1, 200, lambda: 90, bag=bag, item_guid=stack.guid)
                self.assertEqual(load_bag(self.database, 1), {})
                if outcome == "cancelled":
                    self.database.execute("""
                        CREATE TRIGGER skip_bid_closure BEFORE UPDATE OF closed_at ON lab_auction_bid_lots
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                    before_close = tuple(self.database.iterdump())
                    with self.assertRaises(sqlite3.IntegrityError):
                        close_bid_lot(self.database, lot, lambda: closed_at, owner_id=1, initial=0, bag=bag)
                    self.assertEqual(tuple(self.database.iterdump()), before_close)
                    self.database.execute("DROP TRIGGER skip_bid_closure")
                self.assertNotIn("closure", read_bid_lot(self.database, lot))
                self.assertTrue(close_bid_lot(self.database, lot, lambda: closed_at, owner_id=1, initial=0, bag=bag))
                receipt = read_bid_lot(self.database, lot)
                self.assertEqual(
                    receipt["delivery"],
                    {
                        "item_id": item,
                        "recipient_id": 1,
                        "price": 0,
                    },
                )
                self.assertFalse(close_bid_lot(self.database, lot, lambda: 250, owner_id=1, initial=0, bag=bag))
                self.assertEqual(read_bid_lot(self.database, lot), receipt)
                self.assertEqual(load_bag(self.database, 1)[0].quantity, 1)
                self.assertEqual(self.balances(), (70, 100))
                with self.database:
                    self.database.execute("DELETE FROM global_bag WHERE character_id = 1")
                self.assertEqual(receipt.get("closure"), outcome)

    def test_removed_catalog_item_refuses_new_bids_and_preserves_existing_deliveries(self):
        """Settle a held item after the backpack catalogue stops listing it."""
        item = 820702
        bag = parse_bag({"slots": 4, "items": {str(item): {"bound": False, "max_stack": 2}}})
        changed_bag = parse_bag({"slots": 4, "items": {}})
        self.database.execute(BAG_SCHEMA)
        for sold in (False, True):
            with self.subTest(sold=sold):
                with self.database:
                    grants = add_items(self.database, 1, bag, item, 1)
                    stack = next(iter(grants.values()))
                lot = create_bid_lot(self.database, 1, 200, lambda: 90, bag=bag, item_guid=stack.guid)
                before = self.balances()
                if sold:
                    remaining = place_bid(self.database, lot, 2, 20, lambda: 100, initial=0, bag=bag)
                    self.assertEqual(remaining, before[0] - 20)
                with self.assertRaises(RuleError):
                    place_bid(self.database, lot, 3, 25, lambda: 101, initial=0, bag=changed_bag)
                self.assertEqual(self.balances(), (before[0] - 20 if sold else before[0], before[1]))
                closed_at = 200 if sold else 110
                self.assertTrue(
                    close_bid_lot(
                        self.database,
                        lot,
                        lambda: closed_at,
                        owner_id=1,
                        initial=0,
                        bag=changed_bag,
                        sale_delivery="mail",
                    )
                )
                self.assertFalse(
                    close_bid_lot(self.database, lot, lambda: closed_at, owner_id=1, initial=0, bag=changed_bag)
                )
                recipient = 2 if sold else 1
                self.assertEqual(
                    read_bid_lot(self.database, lot)["delivery"],
                    {
                        "item_id": item,
                        "recipient_id": recipient,
                        "price": 20 if sold else 0,
                    },
                )
                restored = list(load_bag(self.database, recipient).values())
                self.assertEqual(
                    [(stack.item_id, stack.bound, stack.quantity) for stack in restored], [(item, False, 1)]
                )
                self.assertEqual(self.balances(), (before[0] - 20 if sold else before[0], before[1]))
                self.assertEqual(wallet_balance(self.database, 1, BID_CREDIT_CURRENCY, 0), 20 if sold else 0)
                with self.database:
                    self.database.execute("DELETE FROM global_bag WHERE character_id = ?", (recipient,))

    def test_skipped_lot_update_rolls_back_outbid_and_closure(self):
        """Roll back wallet writes when either operation cannot update the lot."""
        place_bid(self.database, self.lot_id, 2, 50, lambda: 100, initial=0)
        self.database.execute("""
            CREATE TRIGGER skip_bid_update BEFORE UPDATE ON lab_auction_bid_lots
            BEGIN
                SELECT RAISE(IGNORE);
            END
        """)
        expected = tuple(self.database.iterdump())
        with self.assertRaises(sqlite3.IntegrityError):
            place_bid(self.database, self.lot_id, 3, 80, lambda: 101, initial=0)
        self.assertEqual(tuple(self.database.iterdump()), expected)
        with self.assertRaises(sqlite3.IntegrityError):
            close_bid_lot(self.database, self.lot_id, lambda: 102, owner_id=1, initial=0)
        self.assertEqual(tuple(self.database.iterdump()), expected)
