import sqlite3
import unittest

from global_inventory import BAG_SCHEMA, add_items, load_bag, parse_bag
from global_shop import WALLET_SCHEMA, YUANBAO, save_wallet_balance, wallet_balance
from local_auction_bid import (
    BID_CREDIT_CURRENCY, DELIVERY_SCHEMA, MAX_BID_CREDITS, SCHEMA, close_bid_lot, create_bid_lot, place_bid, read_bid_lot,
)
from local_rules import RuleError


class LocalAuctionBidTest(unittest.TestCase):
    def setUp(self):
        """Create a synthetic lot with two independently funded bidders."""
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY)")
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY REFERENCES characters (id))")
        self.database.execute(WALLET_SCHEMA)
        self.database.execute(SCHEMA)
        self.database.execute(DELIVERY_SCHEMA)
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
        self.assertEqual(read_bid_lot(self.database, self.lot_id), {
            "lot_id": self.lot_id, "owner_id": 1, "expires_at": 200,
            "bidder_id": None, "amount": 0, "closed_at": None,
        })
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
        self.assertEqual(tuple(wallet_balance(self.database, role_id, YUANBAO, 0) for role_id in (2, 3)),
                         (700, 1000))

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
                    place_bid(self.database, lot, 2, 30, lambda: 100, initial=0, bag=bag)
                    place_bid(self.database, lot, 3, 45, lambda: 105, initial=0, bag=bag)
                    self.assertEqual(self.balances(), (70, 55))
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
                self.assertEqual(receipt["delivery"], {
                    "item_id": item, "recipient_id": 1, "price": 0,
                })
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
                self.assertEqual(place_bid(self.database, lot, 2, 20, lambda: 100, initial=0, bag=bag), before[0] - 20)
                with self.assertRaises(RuleError):
                    place_bid(self.database, lot, 3, 25, lambda: 101, initial=0, bag=changed_bag)
                self.assertEqual(self.balances(), (before[0] - 20, before[1]))
                closed_at = 200 if sold else 110
                self.assertTrue(close_bid_lot(self.database, lot, lambda: closed_at, owner_id=1, initial=0, bag=changed_bag))
                self.assertFalse(close_bid_lot(self.database, lot, lambda: closed_at, owner_id=1, initial=0, bag=changed_bag))
                recipient = 2 if sold else 1
                self.assertEqual(read_bid_lot(self.database, lot)["delivery"], {
                    "item_id": item, "recipient_id": recipient, "price": 20 if sold else 0,
                })
                restored = list(load_bag(self.database, recipient).values())
                self.assertEqual([(stack.item_id, stack.bound, stack.quantity) for stack in restored],
                                 [(item, False, 1)])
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
