"""Exercise independent inventory sale preferences over local TCP."""

from contextlib import closing
import unittest

from global_inventory import load_bag
from global_wire import integer
from protocol.examples import example_body
import test_authored_meridians
import test_global_game as fixture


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

    def test_independent_shop_switches_and_lists_survive_restart_without_selling(self):
        """Keep list replacement, clearing, and activation separate for both stores."""
        bag = {"slots": 4, "items": {str(key): {"max_stack": 10, "bound": False} for key in (801, 802)}}
        for restored in (False, True):
            with (self.serve(bag=bag) as (web, game),
                  self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                  closing(web.connect()) as db):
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
                    (10239, b""), (10239, integer(1, 2)), (10239, integer(1, 0) * 2),
                    (10239, integer(1, 0) + integer(2, 0)), (10239, integer(1, 0) + integer(2, 802) * 2),
                    (12453, integer(1, 0)), (12453, integer(1, 0) + integer(2, 2)),
                    (12453, integer(1, 0) + integer(2, 1) * 2), (12453, b"\x08\x80"),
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
