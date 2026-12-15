"""Exercise the existing auction and market routes with a single-slot equipment container."""

from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import global_auction as auction
import global_market as market
from global_equipment import (
    EQUIPMENT_SCHEMA, EQUIPPED_CONTAINER_SCHEMA, load_equipped_container, move_container_stack, move_equipment,
)
from global_inventory import BAG_SCHEMA, add_items, load_bag, parse_bag
from global_mail import claim, inbox, initialize_mail
from global_shop import SILVER_COIN, WALLET_SCHEMA, YUANBAO, save_wallet_balance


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
        for schema in (BAG_SCHEMA, EQUIPMENT_SCHEMA, EQUIPPED_CONTAINER_SCHEMA, WALLET_SCHEMA,
                       auction.SCHEMA, auction.BUYOUT_SCHEMA):
            db.execute(schema)
        market.initialize_market(db)
        initialize_mail(db)
        self.bag = parse_bag({"slots": 4, "container": {"item_id": SACK, "slots": 2, "native_sack_slot": True},
                              "items": {str(SACK): {"bound": False, "max_stack": 1},
                                        str(CHARM): {"bound": True, "max_stack": 10}}})
        self.auction_config = {
            "items": [SACK], "starting_silver": 10000, "max_lots": 1, "base_min": 1, "base_max": 200,
            "buyout_min": 1, "buyout_max": 500, "fee_rate": 1, "max_fee": 100, "step_percent": 1,
            "presentation_seconds": 3600,
        }
        self.auction = auction.parse_auction(self.auction_config, self.bag)
        self.market = market.MarketProfile(
            items={SACK: market.MarketItem(10, market.GOLD_INGOTS, 100, 800, -1)},
            slots=2, listing_tax=10, deal_tax=10,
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
                parse_bag({"slots": 4, "container": {"item_id": SACK, "slots": 2, "native_sack_slot": native},
                           "items": {str(SACK): {"bound": False, "max_stack": limit}}})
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

    def test_world_auction(self):
        self.check_transfer(world=True)

    def test_riverside(self):
        self.check_transfer(world=False)

    def check_transfer(self, *, world):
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
            self.assertIsNotNone(move_container_stack(self.db, self.bag, 1, self.sack.guid, self.charm.guid, deposit=False))
            self.assertIsNotNone(move_equipment(self.db, self.bag, SELLER, self.sack.guid, equip=False))
            listing = post(self.sack.guid)
            cancel = auction.cancel_listing if world else market.cancel
            letter = cancel(self.db, 1, listing, NOW)
            self.assertIsNone(cancel(self.db, 1, listing, NOW))
            self.assertIsNotNone(claim(self.db, 1, letter.guid, NOW, self.bag, {}))
            returned, = [s for s in load_bag(self.db, 1).values() if s.item_id == SACK and not s.bound]
            listing = post(returned.guid)
            delivery = buy()
            self.assertIsNotNone(delivery)
        self.db.close()
        self.connect()
        with self.db:
            self.assertIsNone(buy())
            self.assertEqual([m.guid for m in inbox(self.db, 2, NOW)], [delivery.guid])
            self.assertIsNotNone(claim(self.db, 2, delivery.guid, NOW, self.bag, {}))
            self.assertIsNone(claim(self.db, 2, delivery.guid, NOW, self.bag, {}))
            received, = load_bag(self.db, 2).values()
            self.assertEqual((received.item_id, received.quantity, received.bound), (SACK, 1, False))
            self.assertNotIn(received.guid, {self.sack.guid, returned.guid})
            self.assertCountEqual(load_bag(self.db, 1).values(), [self.charm, self.bound])
            self.assertEqual(load_equipped_container(self.db, received.guid), {})
