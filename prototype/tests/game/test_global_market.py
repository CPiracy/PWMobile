import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from pwm.db.accounts import Accounts
from pwm.game.global_auction import eligible_stack
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items, load_bag, merge_stacks, split_stack
from pwm.game.global_mail import claim, inbox, initialize_mail, send_player_attachment
from pwm.game.global_market import (
    GOLD_INGOTS,
    MarketItem,
    MarketProfile,
    approve,
    cancel,
    close_market,
    initialize_market,
    load_deals,
    load_lots,
    market_for_owner,
    open_market,
    purchase,
    purchase_from_engine,
    reserve,
)
from pwm.game.global_market_profile import parse_market_lab
from pwm.game.global_shop import BOUND_INGOTS, SILVER_COIN, WALLET_SCHEMA, save_wallet_balance, wallet_balance

SELLER = 1
BUYER = 2
OTHER = 3
WRAITH_BLOOD = 2301
NOW = 1_800_000_000


class GlobalMarketTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        self.database.execute(BAG_SCHEMA)
        self.database.execute(WALLET_SCHEMA)
        initialize_market(self.database)
        initialize_mail(self.database)
        self.bag = BagProfile(4, {WRAITH_BLOOD: BagItem(9999, False)})
        self.profile = MarketProfile(
            items={WRAITH_BLOOD: MarketItem(10, GOLD_INGOTS, 100, 800, -1)},
            slots=2,
            listing_tax=10,
            deal_tax=10,
            starting_balances={SILVER_COIN: 130_000, GOLD_INGOTS: 600},
        )
        with self.database:
            self.database.executemany("INSERT INTO global_roles VALUES (?)", ((SELLER,), (BUYER,), (OTHER,)))
            self.market = open_market(self.database, SELLER, "Supply", quota=60)
            self.stack = add_items(self.database, SELLER, self.bag, WRAITH_BLOOD, 2)[0]

    def test_market_intervals_are_independent_nonnegative_seconds(self):
        self.assertEqual((self.profile.approval_delay_seconds, self.profile.resale_cooldown_seconds), (0, 0))
        for field in ("approval_delay_seconds", "resale_cooldown_seconds"):
            with self.subTest(field=field):
                self.assertEqual(getattr(replace(self.profile, **{field: 60}), field), 60)
                for invalid in (-1, True, 1.5, "60", None):
                    with self.assertRaises(ValueError):
                        replace(self.profile, **{field: invalid})

    def reserve(self, *, role=SELLER, price=100, quantity=2):
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            return reserve(self.database, self.profile, role, self.stack.guid, price, quantity, NOW)

    def purchase(self, lot, buyer=BUYER, *, quantity=2):
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            return purchase(self.database, self.profile, buyer, lot.market_id, lot.guid, quantity, NOW)

    def balance(self, role, currency):
        return wallet_balance(self.database, role, currency, self.profile.starting_balances.get(currency, 0))

    def test_in_memory_engine_rejects_bad_requests_without_consuming_the_listing(self):
        lot = self.reserve().lot
        engine = Accounts(":memory:").engine
        self.addCleanup(engine.dispose)
        with engine.connect() as connection:
            self.database.backup(connection.connection.driver_connection)
            for buyer, market, quantity in ((SELLER, self.market.id, 2), (BUYER, 999, 2), (BUYER, self.market.id, 1)):
                with self.subTest(buyer=buyer, market=market, quantity=quantity):
                    self.assertEqual(
                        purchase_from_engine(connection, self.profile, buyer, market, lot.guid, quantity, NOW),
                        (None, None),
                    )
            owner, bought = purchase_from_engine(connection, self.profile, BUYER, self.market.id, lot.guid, 2, NOW)
            self.assertEqual(owner, SELLER)
            self.assertEqual(bought.balance, 400)

    def test_previous_listing_must_fit_the_current_catalog_before_payment(self):
        """Keep escrow and both wallets intact until delivering the whole lot is possible."""
        lot = self.reserve().lot
        engine = Accounts(":memory:").engine
        self.addCleanup(engine.dispose)
        with engine.connect() as connection:
            store = connection.connection.driver_connection
            self.database.backup(store)
            for item_id, slots in ((9, 2), (WRAITH_BLOOD, 1), (WRAITH_BLOOD, 2)):
                with self.subTest(item=item_id, slots=slots):
                    bag = BagProfile(slots, {item_id: BagItem(1, False)})
                    config = {
                        "scene_class": 1333,
                        "npc_data_id": 3788,
                        "radius": 2,
                        "seller_quotas": {"1": 60},
                        "open_windows": [[0, 1440]],
                        "offset_minutes": 0,
                        "slots": 2,
                        "listing_tax": 10,
                        "deal_tax": 10,
                        "starting_balances": {str(GOLD_INGOTS): 600},
                        "items": {
                            str(item_id): {
                                "quota": 10,
                                "currency": GOLD_INGOTS,
                                "price_min": 100,
                                "price_max": 800,
                                "price_step": -1,
                            }
                        },
                    }
                    profile = parse_market_lab(config, bag).catalog
                    owner, bought = purchase_from_engine(connection, profile, BUYER, lot.market_id, lot.guid, 2, NOW)
                    if item_id == WRAITH_BLOOD and slots == 2:
                        self.assertEqual((owner, bought.balance), (SELLER, 400))
                        with store:
                            self.assertIsNotNone(claim(store, BUYER, bought.mail.guid, NOW, bag, {}))
                        self.assertEqual([stack.quantity for stack in load_bag(store, BUYER).values()], [1, 1])
                    else:
                        self.assertEqual((owner, bought), (None, None))
                        self.assertEqual(wallet_balance(store, BUYER, GOLD_INGOTS, 600), 600)
                        self.assertEqual(load_deals(store, self.market.id), [])
                        self.assertEqual(market_for_owner(store, SELLER), self.market)
                        self.assertEqual(load_lots(store, self.market.id), [lot])
                        for role in (BUYER, SELLER):
                            self.assertEqual(inbox(store, role, NOW), [])

    def test_purchase_through_server_engine_is_atomic_after_failed_delivery(self):
        lot = self.reserve().lot
        path = Path(self.enterContext(TemporaryDirectory())) / "sale.db"
        engine = Accounts(path).engine
        self.addCleanup(engine.dispose)
        with closing(sqlite3.connect(path)) as check:
            self.database.backup(check)
            check.execute("""
                CREATE TRIGGER reject_payout BEFORE INSERT ON global_mail
                WHEN NEW.role_id = 1 BEGIN SELECT RAISE(ABORT, 'mail unavailable'); END
            """)
            args = (engine, self.profile, BUYER, lot.market_id, lot.guid, lot.quantity, NOW)
            with self.assertRaisesRegex(sqlite3.IntegrityError, "mail unavailable"):
                purchase_from_engine(*args)
            self.assertEqual(load_lots(check, self.market.id), [lot])
            self.assertEqual(market_for_owner(check, SELLER), self.market)
            self.assertEqual(load_deals(check, self.market.id), [])
            self.assertEqual(wallet_balance(check, BUYER, GOLD_INGOTS, 600), 600)
            self.assertEqual(inbox(check, BUYER, NOW), [])
            self.assertEqual(inbox(check, SELLER, NOW), [])
            check.execute("DROP TRIGGER reject_payout")
            owner, bought = purchase_from_engine(*args)
            self.assertEqual(owner, SELLER)
            self.assertEqual(wallet_balance(check, BUYER, GOLD_INGOTS, 600), 400)
            self.assertEqual(inbox(check, BUYER, NOW), [bought.mail])
            self.assertEqual(inbox(check, SELLER, NOW), [bought.payout])
            self.assertEqual(purchase_from_engine(*args), (None, None))

    def test_outer_savepoint_can_undo_an_immediate_sale_and_both_mail_deliveries(self):
        lot = self.reserve().lot
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self.database.execute("SAVEPOINT before_sale")
            bought = purchase(self.database, self.profile, BUYER, lot.market_id, lot.guid, lot.quantity, NOW)
            self.assertEqual(self.balance(BUYER, GOLD_INGOTS), 400)
            self.assertEqual(inbox(self.database, SELLER, NOW), [bought.payout])
            self.assertEqual(inbox(self.database, BUYER, NOW), [bought.mail])
            self.database.execute("ROLLBACK TO before_sale")
            self.database.execute("RELEASE before_sale")
        self.assertEqual(load_lots(self.database, self.market.id), [lot])
        self.assertEqual(market_for_owner(self.database, SELLER), self.market)
        self.assertEqual(load_deals(self.database, self.market.id), [])
        self.assertEqual(self.balance(BUYER, GOLD_INGOTS), 600)
        self.assertEqual(inbox(self.database, BUYER, NOW), [])
        self.assertEqual(inbox(self.database, SELLER, NOW), [])

    def test_default_approval_pays_immediately_in_purchase_transaction(self):
        lot = self.reserve().lot
        with self.skipped_write("UPDATE OF approved_at ON global_market_deals"):
            self.purchase(lot)
        self.assertEqual(self.balance(BUYER, GOLD_INGOTS), 600)
        self.assertEqual(inbox(self.database, BUYER, NOW), [])
        self.assertEqual(load_lots(self.database, self.market.id), [lot])
        bought = self.purchase(lot)
        self.assertEqual(bought.deal.approved_at, NOW)
        self.assertEqual(bought.payout.bound_ingots, 180)
        self.assertEqual(inbox(self.database, SELLER, NOW), [bought.payout])

    def test_delayed_payout_keeps_original_deadline_across_restart(self):
        self.profile = replace(self.profile, approval_delay_seconds=60)
        bought = self.purchase(self.reserve().lot)
        self.assertIsNone(bought.payout)
        with sqlite3.connect(":memory:") as restored:
            self.addCleanup(restored.close)
            self.database.backup(restored)
            initialize_market(restored)
            self.assertIsNone(approve(restored, bought.deal.id, NOW + 59))
            self.assertEqual(inbox(restored, SELLER, NOW + 59), [])
            payout = approve(restored, bought.deal.id, NOW + 60)
            self.assertEqual(payout.bound_ingots, 180)
            self.assertIsNone(approve(restored, bought.deal.id, NOW + 61))
            self.assertEqual(inbox(restored, SELLER, NOW + 61), [payout])

    def test_resale_cooldown_starts_on_purchase_and_survives_split_and_merge(self):
        self.profile = replace(self.profile, resale_cooldown_seconds=90)
        bought = self.purchase(self.reserve().lot)
        self.assertEqual(bought.payout.bound_ingots, 180)
        with self.database:
            open_market(self.database, BUYER, "Resale", quota=60)
            claim(self.database, BUYER, bought.mail.guid, NOW + 30, self.bag, {})
            stack = load_bag(self.database, BUYER)[0]
            self.assertIsNone(reserve(self.database, self.profile, BUYER, stack.guid, 100, 2, NOW + 89))
            split = split_stack(self.database, BUYER, self.bag, stack.guid, 1, 1)[1]
            self.assertIsNone(reserve(self.database, self.profile, BUYER, split.guid, 100, 1, NOW + 89))
            merge_stacks(self.database, BUYER, self.bag, stack.guid, destination_guid=split.guid)
            self.assertIsNone(reserve(self.database, self.profile, BUYER, split.guid, 100, 2, NOW + 89))
            self.assertEqual(self.balance(BUYER, SILVER_COIN), 130_000)
            self.assertEqual(load_bag(self.database, BUYER)[1].quantity, 2)
            result = reserve(self.database, self.profile, BUYER, split.guid, 100, 2, NOW + 90)
            self.assertEqual(result.silver, 10_000)

    def test_pending_seller_payout_does_not_prevent_immediate_resale(self):
        self.profile = replace(self.profile, approval_delay_seconds=60)
        bought = self.purchase(self.reserve().lot)
        with self.database:
            open_market(self.database, BUYER, "Resale", quota=60)
            claim(self.database, BUYER, bought.mail.guid, NOW, self.bag, {})
            stack = load_bag(self.database, BUYER)[0]
            self.assertIsNotNone(reserve(self.database, self.profile, BUYER, stack.guid, 100, 2, NOW))
            self.assertEqual(inbox(self.database, SELLER, NOW), [])

    def test_resale_deadline_follows_forwarded_purchase_to_auction(self):
        self.database.row_factory = sqlite3.Row
        self.database.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, account_id TEXT, name TEXT)")
        self.database.executemany(
            "INSERT INTO characters VALUES (?, ?, ?)", [(BUYER, "buyer", "Buyer"), (OTHER, "other", "Other")]
        )
        self.database.commit()
        self.profile = replace(self.profile, resale_cooldown_seconds=90)
        bought = self.purchase(self.reserve().lot)
        with self.database:
            claim(self.database, BUYER, bought.mail.guid, NOW + 10, self.bag, {})
            stack = load_bag(self.database, BUYER)[0]
            request = {"recipient_id": OTHER, "stack_guid": stack.guid, "message": "Gift", "request_id": "gift"}
            receipt, *_ = send_player_attachment(
                self.database, "buyer", BUYER, self.bag, request, NOW + 20, starting_silver=0
            )
            claim(self.database, OTHER, receipt["mail_guid"], NOW + 30, self.bag, {})
            forwarded = load_bag(self.database, OTHER)[0]
            self.assertIsNone(eligible_stack(self.database, self.profile, OTHER, forwarded.guid, NOW + 89))
            self.assertEqual(
                eligible_stack(self.database, self.profile, OTHER, forwarded.guid, NOW + 90), (0, forwarded)
            )

    def test_missing_cooldown_write_rolls_back_purchase_or_claim(self):
        self.profile = replace(self.profile, resale_cooldown_seconds=120)
        lot = self.reserve().lot
        with self.skipped_write("INSERT ON global_resale_deadlines"):
            self.purchase(lot)
        self.assertEqual(self.balance(BUYER, GOLD_INGOTS), 600)
        self.assertEqual(inbox(self.database, BUYER, NOW), [])
        bought = self.purchase(lot)
        with self.skipped_write("INSERT ON global_resale_deadlines"), self.database:
            self.database.execute("BEGIN IMMEDIATE")
            claim(self.database, BUYER, bought.mail.guid, NOW, self.bag, {})
        self.assertEqual(load_bag(self.database, BUYER), {})
        self.assertEqual(inbox(self.database, BUYER, NOW), [bought.mail])

    def test_new_purchase_cannot_shorten_resale_deadline_after_restart(self):
        self.profile = replace(self.profile, approval_delay_seconds=30, resale_cooldown_seconds=120)
        first = self.purchase(self.reserve().lot)
        with self.database:
            open_market(self.database, BUYER, "Resale", quota=60)
            save_wallet_balance(self.database, SELLER, SILVER_COIN, 130_000)
            self.stack = add_items(self.database, SELLER, self.bag, WRAITH_BLOOD, 1)[0]
        self.profile = replace(self.profile, approval_delay_seconds=0, resale_cooldown_seconds=20)
        second = self.purchase(self.reserve(quantity=1).lot, quantity=1)
        with sqlite3.connect(":memory:") as restored:
            self.addCleanup(restored.close)
            self.database.backup(restored)
            initialize_market(restored)
            for letter in (first.mail, second.mail):
                claim(restored, BUYER, letter.guid, NOW + 10, self.bag, {})
            stack = load_bag(restored, BUYER)[0]
            self.assertEqual(stack.quantity, 3)
            save_wallet_balance(restored, BUYER, SILVER_COIN, 200_000)
            self.assertIsNone(reserve(restored, self.profile, BUYER, stack.guid, 100, 3, NOW + 119))
            self.assertIsNotNone(reserve(restored, self.profile, BUYER, stack.guid, 100, 3, NOW + 120))

    def test_existing_pending_sale_without_deadline_can_settle_after_upgrade(self):
        self.profile = replace(self.profile, approval_delay_seconds=60)
        bought = self.purchase(self.reserve().lot)
        with self.database:
            self.database.execute("ALTER TABLE global_market_deals DROP COLUMN approval_due")
            initialize_market(self.database)
            initialize_market(self.database)
            self.assertIsNone(approve(self.database, bought.deal.id, NOW - 1))
            self.assertEqual(approve(self.database, bought.deal.id, NOW).bound_ingots, 180)
            self.assertIsNone(approve(self.database, bought.deal.id, NOW + 60))
            self.assertEqual(len(inbox(self.database, SELLER, NOW + 60)), 1)

    def test_purchase_then_review_delivers_each_recipient_only_once(self):
        self.profile = replace(self.profile, approval_delay_seconds=1)
        listing = self.reserve()
        lot = listing.lot
        self.assertNotEqual(lot.guid, self.stack.guid)
        self.assertEqual(lot.market_id, self.market.id)
        self.assertEqual(lot.listed_at, NOW)
        self.assertEqual(lot.stack.quantity, 2)
        self.assertEqual(load_lots(self.database, self.market.id), [lot])
        self.assertEqual(listing.bag_slots, {0: None})
        self.assertEqual(listing.silver, 10_000)
        self.assertEqual(load_bag(self.database, SELLER), {})
        self.assertIsNone(self.reserve())

        bought = self.purchase(lot)
        self.assertEqual(bought.balance, 400)
        self.assertEqual(self.balance(BUYER, GOLD_INGOTS), 400)
        self.assertEqual(load_lots(self.database, self.market.id), [])
        self.assertEqual(market_for_owner(self.database, SELLER).quota, 40)
        self.assertIsNone(self.purchase(lot, OTHER))
        self.assertEqual(self.balance(OTHER, GOLD_INGOTS), 600)
        self.assertEqual(inbox(self.database, SELLER, NOW), [])
        self.assertEqual(inbox(self.database, BUYER, NOW), [bought.mail])
        self.assertEqual(load_bag(self.database, BUYER), {})

        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            payout = approve(self.database, bought.deal.id, NOW + 1)
            self.assertIsNone(approve(self.database, bought.deal.id, NOW + 2))
        self.assertEqual(payout.bound_ingots, 180)
        self.assertEqual(inbox(self.database, SELLER, NOW + 2), [payout])
        self.assertEqual(self.balance(SELLER, BOUND_INGOTS), 0)
        (review,) = load_deals(self.database, self.market.id)
        self.assertEqual(review.approved_at, NOW + 1)
        self.assertEqual(
            (review.item_id, review.unit_price, review.currency, review.quantity), (WRAITH_BLOOD, 100, GOLD_INGOTS, 2)
        )
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self.assertIsNotNone(claim(self.database, BUYER, bought.mail.guid, NOW + 2, self.bag, {}))
            self.assertIsNone(claim(self.database, BUYER, bought.mail.guid, NOW + 2, self.bag, {}))
            self.assertIsNotNone(claim(self.database, SELLER, payout.guid, NOW + 2, self.bag, {}))
            self.assertIsNone(claim(self.database, SELLER, payout.guid, NOW + 2, self.bag, {}))
        self.assertEqual(load_bag(self.database, BUYER)[0].quantity, 2)
        self.assertEqual(self.balance(SELLER, BOUND_INGOTS), 180)

    def test_invalid_listing_and_purchase_leave_item_lot_and_wallet_unchanged(self):
        for kwargs in ({"role": OTHER}, {"price": 99}, {"price": 801}, {"quantity": 1}, {"quantity": 3}):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(self.reserve(**kwargs))
        self.assertEqual(load_bag(self.database, SELLER), {0: self.stack})
        self.assertEqual(self.balance(SELLER, SILVER_COIN), 130_000)
        lot = self.reserve().lot

        for buyer, quantity in ((SELLER, 2), (BUYER, 1), (BUYER, 3)):
            with self.subTest(buyer=buyer, quantity=quantity):
                self.assertIsNone(self.purchase(lot, buyer, quantity=quantity))
        self.assertEqual(load_lots(self.database, self.market.id), [lot])
        self.assertEqual(self.balance(BUYER, GOLD_INGOTS), 600)
        self.assertEqual(inbox(self.database, BUYER, NOW), [])

    def test_offshelf_and_close_deliver_item_back_instead_of_granting_bag(self):
        first = self.reserve().lot
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self.assertIsNone(cancel(self.database, OTHER, first.guid, NOW))
            withdrawn = cancel(self.database, SELLER, first.guid, NOW)
            self.assertIsNone(cancel(self.database, SELLER, first.guid, NOW))
        self.assertEqual(inbox(self.database, SELLER, NOW), [withdrawn])
        self.assertEqual((withdrawn.item_id, withdrawn.quantity), (WRAITH_BLOOD, 2))
        self.assertEqual(load_bag(self.database, SELLER), {})
        self.assertIsNone(self.purchase(first))

        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self.assertIsNotNone(claim(self.database, SELLER, withdrawn.guid, NOW, self.bag, {}))
            new_stack = load_bag(self.database, SELLER)[0]
            self.assertIsNone(reserve(self.database, self.profile, SELLER, new_stack.guid, 100, 2, NOW))
            save_wallet_balance(self.database, SELLER, SILVER_COIN, 130_000)
            remaining = reserve(self.database, self.profile, SELLER, new_stack.guid, 100, 2, NOW).lot
            (returned,) = close_market(self.database, SELLER, NOW)
            self.assertIsNone(close_market(self.database, SELLER, NOW))
        self.assertNotEqual(returned.guid, withdrawn.guid)
        self.assertEqual((returned.item_id, returned.quantity), (WRAITH_BLOOD, 2))
        self.assertIsNone(market_for_owner(self.database, SELLER))
        self.assertIsNone(self.purchase(remaining))
        self.assertEqual(self.balance(SELLER, SILVER_COIN), 10_000)

    def test_missing_market_writes_never_duplicate_or_lose_the_stack(self):
        """Keep the original owner, balance and mail when SQLite skips a required row."""
        with self.skipped_write("INSERT ON global_markets"), self.database:
            self.database.execute("BEGIN IMMEDIATE")
            open_market(self.database, OTHER, "Reserve", quota=60)
        self.assertIsNone(market_for_owner(self.database, OTHER))

        for operation in ("DELETE ON global_bag", "INSERT ON global_market_lots"):
            with self.subTest(operation=operation), self.skipped_write(operation):
                self.reserve()
        self.assertEqual(load_bag(self.database, SELLER), {0: self.stack})
        self.assertEqual(self.balance(SELLER, SILVER_COIN), 130_000)
        self.assertEqual(load_lots(self.database, self.market.id), [])

        lot = self.reserve().lot
        for operation in (
            "UPDATE OF listed ON global_market_lots",
            "UPDATE OF quota ON global_markets",
            "INSERT ON global_market_deals",
        ):
            with self.subTest(operation=operation), self.skipped_write(operation):
                self.purchase(lot)
        self.assertEqual(self.balance(BUYER, GOLD_INGOTS), 600)
        self.assertEqual(market_for_owner(self.database, SELLER).quota, 60)
        self.assertEqual(load_deals(self.database, self.market.id), [])
        self.assertEqual(inbox(self.database, BUYER, NOW), [])

        for operation in ("UPDATE OF listed ON global_market_lots", "UPDATE OF closed ON global_markets"):
            with self.subTest(operation=operation), self.skipped_write(operation), self.database:
                self.database.execute("BEGIN IMMEDIATE")
                close_market(self.database, SELLER, NOW)
        self.assertEqual(inbox(self.database, SELLER, NOW), [])
        self.assertEqual(load_lots(self.database, self.market.id), [lot])
        self.assertIsNotNone(self.purchase(lot))

    @contextmanager
    def skipped_write(self, operation):
        """Require a skipped market write to abort the caller's transaction."""
        self.database.execute(f"""
            CREATE TRIGGER skip_write BEFORE {operation}
            BEGIN SELECT RAISE(IGNORE); END
        """)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                yield
        finally:
            self.database.execute("DROP TRIGGER skip_write")

    def test_purchase_rolls_back_when_mail_cannot_be_written(self):
        lot = self.reserve().lot
        self.database.execute("""
            CREATE TRIGGER reject_market_mail BEFORE INSERT ON global_mail
            BEGIN SELECT RAISE(ABORT, 'mail unavailable'); END
        """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "mail unavailable"):
            self.purchase(lot)
        self.assertEqual(self.balance(BUYER, GOLD_INGOTS), 600)
        self.assertEqual(market_for_owner(self.database, SELLER).quota, 60)
        self.assertEqual(load_lots(self.database, self.market.id), [lot])
        self.assertEqual(load_deals(self.database, self.market.id), [])
        self.database.execute("DROP TRIGGER reject_market_mail")
        self.assertIsNotNone(self.purchase(lot))

    def test_failed_seller_delivery_leaves_review_pending_for_retry(self):
        self.profile = replace(self.profile, approval_delay_seconds=1)
        bought = self.purchase(self.reserve().lot)
        self.database.execute("""
            CREATE TRIGGER reject_market_mail BEFORE INSERT ON global_mail
            BEGIN SELECT RAISE(ABORT, 'mail unavailable'); END
        """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "mail unavailable"):
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                approve(self.database, bought.deal.id, NOW + 1)
        self.assertIsNone(load_deals(self.database, self.market.id)[0].approved_at)
        self.assertEqual(inbox(self.database, SELLER, NOW + 1), [])
        self.database.execute("DROP TRIGGER reject_market_mail")
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self.assertIsNotNone(approve(self.database, bought.deal.id, NOW + 2))

    def test_skipped_approval_keeps_the_payout_pending_until_retry(self):
        """Require a saved approval before delivering the seller's only payout."""
        self.profile = replace(self.profile, approval_delay_seconds=1)
        deal = self.purchase(self.reserve().lot).deal
        self.database.execute("""
            CREATE TRIGGER skip_review BEFORE UPDATE OF approved_at ON global_market_deals
            BEGIN SELECT RAISE(IGNORE); END
        """)
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self.assertIsNone(approve(self.database, deal.id, NOW + 1))
        self.assertIsNone(load_deals(self.database, self.market.id)[0].approved_at)
        self.assertEqual(inbox(self.database, SELLER, NOW + 1), [])

        self.database.execute("DROP TRIGGER skip_review")
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            payout = approve(self.database, deal.id, NOW + 2)
            self.assertIsNone(approve(self.database, deal.id, NOW + 3))
        self.assertEqual(load_deals(self.database, self.market.id)[0].approved_at, NOW + 2)
        self.assertEqual(inbox(self.database, SELLER, NOW + 3), [payout])

    def test_only_one_buyer_claims_a_lot_across_connections(self):
        lot = self.reserve().lot
        directory = Path(self.enterContext(TemporaryDirectory()))
        path = directory / "market.sqlite3"
        with sqlite3.connect(path) as database:
            self.database.backup(database)
        database.close()
        ready = Barrier(2, timeout=5)
        engine = Accounts(path).engine
        self.addCleanup(engine.dispose)

        def buy(buyer):
            if buyer == OTHER:
                ready.wait()
                return purchase_from_engine(engine, self.profile, buyer, lot.market_id, lot.guid, 2, NOW)[1]
            database = sqlite3.connect(path)
            try:
                ready.wait()
                with database:
                    database.execute("BEGIN IMMEDIATE")
                    return purchase(database, self.profile, buyer, lot.market_id, lot.guid, 2, NOW)
            finally:
                database.close()

        with ThreadPoolExecutor(max_workers=2) as workers:
            buyers = (BUYER, OTHER)
            outcome = dict(zip(buyers, workers.map(buy, buyers)))
        (won,) = (buyer for buyer, result in outcome.items() if result is not None)
        database = sqlite3.connect(path)
        try:
            self.assertEqual(load_lots(database, self.market.id), [])
            self.assertEqual(wallet_balance(database, won, GOLD_INGOTS, 600), 400)
            self.assertEqual(len(inbox(database, won, NOW)), 1)
            (lost,) = (buyer for buyer in buyers if buyer != won)
            self.assertEqual(wallet_balance(database, lost, GOLD_INGOTS, 600), 600)
            self.assertEqual(inbox(database, lost, NOW), [])
        finally:
            database.close()
