"""Exercise independent inventory sale preferences over local TCP."""

import unittest
from contextlib import closing
from dataclasses import replace
from functools import partial
from time import time

import test_authored_meridians
import test_global_game as fixture
from protocol.examples import example_body

from pwm.game import global_resale
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import add_items, load_bag, parse_bag
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.global_wire import integer, scalar_fields


class AutoSellSettingsTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = test_authored_meridians.AuthoredMeridianTest.replies

    def test_prices_require_a_known_item_destination_and_positive_integers(self):
        """Refuse incomplete pricing before the first player enters."""
        bag = {"slots": 2, "items": {"2417": {"max_stack": 10, "bound": False}}}
        rule = {"price": 27, "min_level": 27}
        for config in (
            {"other": {"2417": rule}},
            {"market": {}},
            {"market": {"99": rule}},
            {"market": {"2417": dict(rule, price=True)}},
            {"pavilion": {"2417": dict(rule, min_level=0)}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                parse_bag(dict(bag, auto_sell=config))

    def test_confirmed_sort_credits_each_destination_once_and_keeps_protected_stacks(self):
        """Apply configured net prices to eligible items only, across both packs."""
        bag = {
            "slots": 40,
            "items": {str(k): {"max_stack": 999, "bound": False} for k in (2417, 2072, 801, 802)},
            "auto_sell": {
                "market": {"2417": {"price": 27, "min_level": 27}},
                "pavilion": {"2072": {"price": 5, "min_level": 121}},
            },
        }
        bag = parse_bag(bag)
        bag.items[802] = replace(bag.items[802], wallet_credit=(SILVER_COIN, 100), auto_use_category=1)
        factory = partial(GlobalGameServer, kitbag_items={2072})
        with (
            self.serve(bag=bag, game_factory=factory, starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            closing(web.connect()) as db,
        ):
            self.take(client, 10003)
            role = self.create(client, "Tagged")
            self.read_scene(client, role, config={587: 0, 1946: 1})
            client.send(10276, integer(1, 1))
            self.replies(client)
            with db:
                db.execute("UPDATE global_role_stats SET level=120 WHERE character_id=?", (role,))
                add_items(db, role, game.bag, 2417, 2)
                add_items(db, role, game.bag, 2417, 1, bound=True)
                add_items(db, role, game.bag, 2072, 1)
                add_items(db, role, game.bag, 2072, 3, kitbag=True)
                add_items(db, role, game.bag, 801, 1)
            for shop, item in ((0, 2417), (1, 2072)):
                client.send(10239, integer(1, shop) + integer(2, item) + integer(2, 801))
                client.send(12453, integer(1, shop) + integer(2, 1))
                self.replies(client)
            before = load_bag(db, role)
            client.send(10562, example_body(10562, "sort_decline_auto_sell_synthetic"))
            self.assertNotIn(12432, dict(self.replies(client)))
            self.assertEqual(set(load_bag(db, role).values()), set(before.values()))
            market_guid = next(s.guid for s in before.values() if s.item_id == 2417 and not s.bound)
            now = int(time())
            web.clock = lambda: now + 600
            with db:
                db.execute(global_resale.SCHEMA)
                global_resale.restrict(db, market_guid, now + 300)
            client.send(10562, example_body(10562, "sort_accept_auto_sell_synthetic"))
            self.assertNotIn(12432, dict(self.replies(client)))
            self.assertEqual(set(load_bag(db, role).values()), set(before.values()))
            db.execute("UPDATE global_resale_deadlines SET available_at=?", (now,))
            client.send(10562, example_body(10562, "sort_accept_auto_sell_synthetic"))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12432])), {1: role, 13: 54})
            self.assertEqual([s.quantity for s in load_bag(db, role, kitbag=True).values()], [3])
            self.assertTrue(game.grant_item("local", role, 2417, 1))
            self.replies(client)
            self.assertTrue(game.grant_item("local", role, 802, 1))
            self.replies(client)
            with db:
                db.execute("UPDATE global_role_stats SET level=121 WHERE character_id=?", (role,))
                db.execute("""
                    CREATE TRIGGER skip_payout BEFORE INSERT ON global_wallet
                    WHEN NEW.currency_type = 20 BEGIN SELECT RAISE(IGNORE); END
                """)
            before = tuple(db.iterdump())
            client.send(10562, example_body(10562, "sort_with_auto_use_and_auto_sell_synthetic"))
            self.assertEqual(self.replies(client), [])
            self.assertEqual(tuple(db.iterdump()), before)
            db.execute("DROP TRIGGER skip_payout")
            client.send(10562, example_body(10562, "sort_with_auto_use_and_auto_sell_synthetic"))
            self.assertEqual(
                dict(scalar_fields(dict(self.replies(client))[12432])), {1: role, 10: 100, 13: 81, 112: 20}
            )
            self.assertEqual({(s.item_id, s.bound) for s in load_bag(db, role).values()}, {(2417, True), (801, False)})
            self.assertFalse(load_bag(db, role, kitbag=True))
            before = tuple(db.iterdump())
            client.send(10562, example_body(10562, "sort_accept_auto_sell_synthetic"))
            self.assertNotIn(12432, dict(self.replies(client)))
            self.assertEqual(tuple(db.iterdump()), before)

    def test_independent_shop_switches_and_lists_survive_restart_without_selling(self):
        """Keep list replacement, clearing, and activation separate for both stores."""
        bag = {"slots": 4, "items": {str(key): {"max_stack": 10, "bound": False} for key in (801, 802)}}
        role = None
        before = None
        for restored in (False, True):
            with (
                self.serve(bag=bag) as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as db,
            ):
                self.take(client, 10003)
                if restored:
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                else:
                    role = self.create(client, "SellPrefs")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                if restored:
                    self.take(client, 10408)
                    self.assertEqual(self.take_body(client, 10959), example_body(10959, "market_reassigned"))
                    self.assertEqual(self.take_body(client, 10959), example_body(10959, "pavilion_disabled"))
                    self.assertEqual(load_bag(db, role), before)
                    client.send(10239, example_body(10239, "clear_market"))
                    self.assertEqual(self.take_body(client, 10959), example_body(10959, "empty_market_enabled"))
                    client.send(12453, example_body(12453, "disable_market"))
                    self.assertEqual(self.take_body(client, 11915), example_body(11915, "market_off"))
                    self.assertEqual(load_bag(db, role), before)
                    break
                self.assertEqual(self.replies(client), [])
                self.assertTrue(game.grant_item("local", role, 801, 4))
                self.take(client, 10408)
                before = load_bag(db, role)
                client.send(12453, example_body(12453, "enable_market"))
                self.assertEqual(self.take_body(client, 11915), example_body(11915, "market_on"))
                client.send(10239, example_body(10239, "mark_market"))
                self.assertEqual(self.take_body(client, 10959), example_body(10959, "market_enabled"))
                client.send(10239, example_body(10239, "mark_pavilion"))
                self.assertEqual(self.take_body(client, 10959), example_body(10959, "pavilion_disabled"))
                self.assertEqual(self.take_body(client, 10959), example_body(10959, "market_reassigned"))
                client.send(12453, integer(2, 1) + integer(1, 1))
                self.assertEqual(self.take_body(client, 11915), integer(1, 1) + integer(2, 1))
                client.send(12453, integer(1, 1) + integer(2, 0))
                self.assertEqual(self.take_body(client, 11915), integer(1, 1) + integer(2, 0))
                for opcode, payload in (
                    (10239, b""),
                    (10239, integer(1, 2)),
                    (10239, integer(1, 0) * 2),
                    (10239, integer(1, 0) + integer(2, 0)),
                    (10239, integer(1, 0) + integer(2, 802) * 2),
                    (12453, integer(1, 0)),
                    (12453, integer(1, 0) + integer(2, 2)),
                    (12453, integer(1, 0) + integer(2, 1) * 2),
                    (12453, b"\x08\x80"),
                ):
                    client.send(opcode, payload)
                self.assertEqual(self.replies(client), [])
                db.execute("""
                    CREATE TRIGGER skip_preferences BEFORE UPDATE ON global_auto_sell
                    WHEN NEW.shop = 0 BEGIN SELECT RAISE(IGNORE); END
                """)
                client.send(10239, example_body(10239, "mark_market"))
                client.send(10239, example_body(10239, "clear_market"))
                client.send(12453, example_body(12453, "disable_market"))
                self.assertEqual(self.replies(client), [])
                db.execute("DROP TRIGGER skip_preferences")
                client.send(10562, example_body(10562, "sort_decline_auto_sell_synthetic"))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(load_bag(db, role), before)
