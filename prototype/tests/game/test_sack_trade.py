"""Exercise the existing auction and market routes with a single-slot equipment container."""

import sqlite3
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from pwm.game import global_auction as auction
from pwm.game import global_market as market
from pwm.game import local_auction_bid as bid
from pwm.game.global_equipment import (
    EQUIPMENT_SCHEMA,
    EQUIPPED_CONTAINER_SCHEMA,
    load_equipped_container,
    move_container_stack,
    move_equipment,
)
from pwm.game.global_inventory import BAG_SCHEMA, add_items, load_bag, parse_bag
from pwm.game.global_mail import claim, inbox, initialize_mail, send_player_attachment
from pwm.game.global_shop import SILVER_COIN, WALLET_SCHEMA, YUANBAO, save_wallet_balance
from pwm.game.local_rules import RuleError

SACK = 36224
CHARM = 6600
SELLER = {"id": 1, "level": 109, "profession": 1}
NOW = 1_800_000_000


class SackTradeTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "trade.db"
        self.connect()
        db = self.db
        db.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, account_id TEXT, name TEXT)")
        db.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY REFERENCES characters (id))")
        for schema in (
            BAG_SCHEMA,
            EQUIPMENT_SCHEMA,
            EQUIPPED_CONTAINER_SCHEMA,
            WALLET_SCHEMA,
            auction.SCHEMA,
            auction.BUYOUT_SCHEMA,
        ):
            db.execute(schema)
        market.initialize_market(db)
        initialize_mail(db)
        self.bag = parse_bag(
            {
                "slots": 4,
                "container": {"item_id": SACK, "slots": 2, "native_sack_slot": True},
                "items": {str(SACK): {"bound": False, "max_stack": 1}, str(CHARM): {"bound": True, "max_stack": 10}},
            }
        )
        self.auction_config = {
            "items": [SACK],
            "starting_silver": 10000,
            "max_lots": 1,
            "base_min": 1,
            "base_max": 200,
            "buyout_min": 1,
            "buyout_max": 500,
            "fee_rate": 1,
            "max_fee": 100,
            "step_percent": 1,
            "presentation_seconds": 3600,
        }
        self.auction = auction.parse_auction(self.auction_config, self.bag)
        self.market = market.MarketProfile(
            items={SACK: market.MarketItem(10, market.GOLD_INGOTS, 100, 800, -1)},
            slots=2,
            listing_tax=10,
            deal_tax=10,
            starting_balances={SILVER_COIN: 240_000, market.GOLD_INGOTS: 600},
        )
        with db:
            db.executemany("INSERT INTO characters VALUES (?, ?, ?)", ((1, "seller", "A"), (2, "buyer", "B")))
            db.executemany("INSERT INTO global_roles VALUES (?)", ((1,), (2,)))
            save_wallet_balance(db, 2, YUANBAO, 600)
            self.shop = market.open_market(db, 1, "Supply", quota=60)
            self.sack = add_items(db, 1, self.bag, SACK, 1)[0]
            self.charm = add_items(db, 1, self.bag, CHARM, 2)[1]
            self.bound = add_items(db, 1, self.bag, SACK, 1, bound=True)[2]
            self.assertIsNotNone(move_equipment(db, self.bag, SELLER, self.sack.guid, equip=True))
            self.assertIsNotNone(move_container_stack(db, self.bag, 1, self.sack.guid, self.charm.guid, deposit=True))

    def connect(self):
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.addCleanup(self.db.close)

    def test_container_exception_does_not_allow_other_equipment_or_stackable_sacks(self):
        for native, limit in ((False, 1), (True, 2)):
            with self.subTest(native=native, limit=limit), self.assertRaises(ValueError):
                parse_bag(
                    {
                        "slots": 4,
                        "container": {"item_id": SACK, "slots": 2, "native_sack_slot": native},
                        "items": {str(SACK): {"bound": False, "max_stack": limit}},
                    }
                )
        with self.assertRaises(ValueError):
            auction.parse_auction(self.auction_config, replace(self.bag, container=None))
        with self.assertRaises(ValueError):
            item = replace(self.bag.items[SACK], bound=True)
            auction.parse_auction(self.auction_config, replace(self.bag, items={SACK: item}))

    def test_equipped_filled_and_bound_instances_cannot_be_listed(self):
        with self.db:
            before = tuple(self.db.iterdump())
            for stack in (self.sack, self.bound):
                self.assertIsNone(auction.list_stack(self.db, self.auction, 1, stack.guid, 100, 200, NOW))
                self.assertIsNone(market.reserve(self.db, self.market, 1, stack.guid, 200, 1, NOW))
            self.assertIsNone(move_equipment(self.db, self.bag, SELLER, self.sack.guid, equip=False))
            self.assertEqual(tuple(self.db.iterdump()), before)
            self.assertEqual(load_equipped_container(self.db, self.sack.guid), {0: self.charm})

    def test_player_attachment_restores_only_the_empty_sack_even_after_upgrade(self):
        def send(stack):
            body = {"recipient_id": 2, "stack_guid": stack.guid, "message": "Gift", "request_id": "gift"}
            return send_player_attachment(self.db, "seller", 1, self.bag, body, NOW, starting_silver=0)

        for stack in (self.sack, self.bound):
            with self.assertRaises(RuleError), self.db:
                send(stack)
        with self.db:
            move_container_stack(self.db, self.bag, 1, self.sack.guid, self.charm.guid, deposit=False)
            move_equipment(self.db, self.bag, SELLER, self.sack.guid, equip=False)
            receipt = send(self.sack)[0]
            self.assertEqual(send(self.sack)[0], receipt)
            self.db.execute("ALTER TABLE global_mail DROP COLUMN source_guid")
            initialize_mail(self.db)
            self.assertIsNotNone(claim(self.db, 2, receipt["mail_guid"], NOW, self.bag, {}))
            self.assertEqual(list(load_bag(self.db, 2).values()), [self.sack])
            self.assertCountEqual(load_bag(self.db, 1).values(), [self.charm, self.bound])

    def test_existing_lot_history_keeps_receipts_and_sequences_during_upgrade(self):
        """Preserve auction and market history while allowing repeat listings.

        Rollback restores the original unique constraint. Reapplying the
        upgrade twice must keep all receipts and allocate the next unused lot ID.
        """
        db = self.db
        tables = ("global_auction_lots", "lab_auction_sales", "global_market_lots", "global_market_deals")
        with db:
            for table in (tables[0], tables[2]):
                (sql,) = db.execute("SELECT sql FROM sqlite_schema WHERE name = ?", (table,)).fetchone()
                db.execute(f"DROP TABLE {table}")
                db.execute(sql.replace("source_guid INTEGER NOT NULL,", "source_guid INTEGER NOT NULL UNIQUE,"))
            db.execute("INSERT INTO global_auction_lots VALUES (1, 1, 97, 36224, 1, 100, 200, 1, 100, NULL)")
            db.execute(
                "INSERT INTO lab_auction_sales (lot_id, buyer_id, price, balance_after, purchased_at) "
                "VALUES (1, 2, 200, 400, 10)"
            )
            db.execute("INSERT INTO global_market_lots VALUES (1, ?, 98, 36224, 1, 200, 2, 10, 1, 0)", (self.shop.id,))
            db.execute("INSERT INTO global_market_deals VALUES (1, 1, 2, 200, 180, 10, 20, NULL)")
            db.execute("UPDATE sqlite_sequence SET seq = 99 WHERE name IN (?, ?, ?)", (tables[0], tables[2], tables[3]))

        def history():
            """Capture both sets of listings and their completed sales.

            Returns:
                Rows grouped in the same table order before and after each upgrade.
            """
            return [[tuple(row) for row in db.execute(f"SELECT * FROM {table}")] for table in tables]

        before = history()
        db.execute("BEGIN IMMEDIATE")
        auction.initialize_auction(db)
        market.initialize_market(db)
        self.assertTrue(db.in_transaction)
        self.assertEqual(history(), before)
        db.rollback()
        self.assertIn(
            "source_guid INTEGER NOT NULL UNIQUE",
            db.execute("SELECT sql FROM sqlite_schema WHERE name = 'global_market_lots'").fetchone()[0],
        )
        for _ in range(2):
            auction.initialize_auction(db)
            market.initialize_market(db)
            self.assertEqual(history(), before)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            for table in (tables[0], tables[2], tables[3]):
                self.assertEqual(
                    db.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()[0], 99
                )
        with db:
            for table in (tables[0], tables[2]):
                columns = ", ".join(row[1] for row in db.execute(f"PRAGMA table_info({table})") if row[1] != "id")
                inserted = db.execute(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {table} WHERE id = 1")
                self.assertEqual(inserted.lastrowid, 100)

    def test_pending_sale_letters_recover_the_original_guid_on_mail_upgrade(self):
        self.check_transfer(world=True, legacy=True)

    def test_pending_market_letters_recover_the_original_guid_on_mail_upgrade(self):
        self.check_transfer(world=False, legacy=True)

    def test_bid_return_and_sale_use_original_sack_guid_across_restart(self):
        bid.initialize(self.db)
        self.db.execute("ALTER TABLE lab_auction_bid_deliveries DROP COLUMN sack_guid")
        bid.initialize(self.db)
        with self.db:
            move_container_stack(self.db, self.bag, 1, self.sack.guid, self.charm.guid, deposit=False)
            move_equipment(self.db, self.bag, SELLER, self.sack.guid, equip=False)
        for sold in (False, True):
            with self.subTest(sold=sold):
                lot = bid.create_bid_lot(self.db, 1, NOW + 100, lambda: NOW, bag=self.bag, item_guid=self.sack.guid)
                if sold:
                    bid.place_bid(self.db, lot, 2, 50, lambda: NOW + 1, initial=100, bag=self.bag)
                self.db.close()
                self.connect()
                bid.initialize(self.db)
                for expected in (True, False):
                    self.assertEqual(
                        bid.close_bid_lot(self.db, lot, lambda: NOW + 100, initial=100, owner_id=1, bag=self.bag),
                        expected,
                    )
                recipient = 2 if sold else 1
                self.assertIn(self.sack, load_bag(self.db, recipient).values())
                self.assertNotIn(self.sack, load_bag(self.db, 3 - recipient).values())

    def test_market_resale_deadline_applies_to_bid_and_fixed_price_on_the_original_guid(self):
        self.market = replace(self.market, resale_cooldown_seconds=60)
        self.check_transfer(world=False)
        bid.initialize(self.db)
        with self.db:
            self.assertIsNone(auction.eligible_stack(self.db, self.auction, 2, self.sack.guid, NOW + 59))
            self.assertIsNotNone(auction.eligible_stack(self.db, self.auction, 2, self.sack.guid, NOW + 60))
        before = tuple(self.db.iterdump())
        with self.assertRaisesRegex(RuleError, "auction_bid_item_ineligible"):
            bid.create_bid_lot(self.db, 2, NOW + 120, lambda: NOW + 59, bag=self.bag, item_guid=self.sack.guid)
        self.assertEqual(tuple(self.db.iterdump()), before)
        lot = bid.create_bid_lot(self.db, 2, NOW + 120, lambda: NOW + 60, bag=self.bag, item_guid=self.sack.guid)
        self.assertTrue(bid.close_bid_lot(self.db, lot, lambda: NOW + 61, initial=100, owner_id=2, bag=self.bag))
        self.assertEqual(list(load_bag(self.db, 2).values()), [self.sack])

    def test_world_auction(self):
        self.check_transfer(world=True)

    def test_riverside(self):
        self.check_transfer(world=False)

    def check_transfer(self, *, world, legacy=False):
        def post(guid):
            if world:
                self.assertIsNotNone(auction.list_stack(self.db, self.auction, 1, guid, 100, 200, NOW))
                return auction.LOT_GUID_BASE + self.db.execute("SELECT MAX(id) FROM global_auction_lots").fetchone()[0]
            return market.reserve(self.db, self.market, 1, guid, 200, 1, NOW).lot.guid

        def buy():
            if world:
                return auction.buy_out(self.db, "buyer", 2, listing, 200, NOW, 600)[1]
            result = market.purchase(self.db, self.market, 2, self.shop.id, listing, 1, NOW)
            return result.mail if result else None

        with self.db:
            self.assertIsNotNone(
                move_container_stack(self.db, self.bag, 1, self.sack.guid, self.charm.guid, deposit=False)
            )
            self.assertIsNotNone(move_equipment(self.db, self.bag, SELLER, self.sack.guid, equip=False))
            listing = post(self.sack.guid)
            cancel = auction.cancel_listing if world else market.cancel
            letter = cancel(self.db, 1, listing, NOW)
            self.assertIsNone(cancel(self.db, 1, listing, NOW))
            self.assertIsNotNone(claim(self.db, 1, letter.guid, NOW, self.bag, {}))
            (returned,) = [s for s in load_bag(self.db, 1).values() if s.item_id == SACK and not s.bound]
            self.assertEqual(returned.guid, self.sack.guid)
            listing = post(returned.guid)
            delivery = buy()
            self.assertIsNotNone(delivery)
            if legacy:
                self.db.execute("ALTER TABLE global_mail DROP COLUMN source_guid")
        self.db.close()
        self.connect()
        with self.db:
            initialize_mail(self.db)
            self.assertIsNone(buy())
            self.assertEqual([m.guid for m in inbox(self.db, 2, NOW)], [delivery.guid])
            self.db.execute(
                """
                INSERT INTO global_bag (guid, character_id, slot, item_id, bound, quantity)
                VALUES (?, 2, 0, ?, 0, 1)
            """,
                (self.sack.guid, SACK),
            )
            self.assertIsNone(claim(self.db, 2, delivery.guid, NOW, self.bag, {}))
            self.assertFalse(inbox(self.db, 2, NOW)[0].claimed)
            self.db.execute("DELETE FROM global_bag WHERE guid = ?", (self.sack.guid,))
            self.assertIsNotNone(claim(self.db, 2, delivery.guid, NOW, self.bag, {}))
            self.assertIsNone(claim(self.db, 2, delivery.guid, NOW, self.bag, {}))
            (received,) = load_bag(self.db, 2).values()
            self.assertEqual((received.item_id, received.quantity, received.bound), (SACK, 1, False))
            self.assertEqual(received.guid, self.sack.guid)
            self.assertCountEqual(load_bag(self.db, 1).values(), [self.charm, self.bound])
            self.assertEqual(load_equipped_container(self.db, received.guid), {})
