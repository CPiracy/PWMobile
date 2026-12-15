"""Exercise Snowfox ownership through the mission reward and backpack."""

from contextlib import closing
from functools import partial
import unittest

from global_game import Scene
from global_inventory import USE_ITEM
from global_wire import integer, scalar_fields
from protocol.examples import example_body
import test_global_game as fixture


QUEST = dict(fixture.LAB_QUEST, mission_id=1938, unlock_function=108, unlock_function_min_level=40,
             experience=0, items=[{"item_id": 13000, "quantity": 1}], action={"complete_on_accept": True})
BAG = {"slots": 2, "items": {"13000": {"max_stack": 999, "bound": True}}}


class SnowfoxTest(unittest.TestCase):
    """Check level and mission gates, single consumption and durable shard counts."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene

    def test_snowfox_use_and_restore(self):
        def drain(client):
            client.send(1)
            updates = []
            while (packet := client.receive()) != (2, b""):
                self.assertIsNotNone(packet)
                if packet[0] == 11109:
                    data = dict(scalar_fields(packet[1]))
                    card = dict(scalar_fields(data[1]))
                    case = {3: "activated", 4: "duplicate_scroll", 0: "restored"}[data[3]]
                    self.assertEqual(packet[1], example_body(11109, case))
                    updates.append((data[3], card[1], card[2], card[4], card[7]))
            return updates

        serve = partial(self.serve, Scene(41, (0, 0, 0)), bag=BAG, quest=QUEST,
                        starting_stats=fixture.LAB_STARTING_STATS)
        with serve() as (web, game), closing(web.connect()) as db:
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "SnowfoxOwner")
                self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(drain(client), [])
                self.assertTrue(game.grant_item("local", role, 13000, 1))
                guid = db.execute("SELECT guid FROM global_bag WHERE character_id = ?", (role,)).fetchone()[0]

                def use(count=1):
                    client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, count))
                    return drain(client)

                def level(value):
                    with db:
                        db.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (value, role))

                level(40)
                self.assertEqual(use(), [])
                for commit in (False, True):
                    self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
                level(39)
                self.assertEqual(use(), [])
                level(40)
                self.assertEqual(use(2), [])
                self.assertEqual(db.execute("SELECT quantity FROM global_bag WHERE guid = ?", (guid,)).fetchone()[0], 2)
                db.execute("""
                    CREATE TRIGGER reject_scroll BEFORE UPDATE ON global_bag
                    BEGIN SELECT RAISE(ABORT, 'stack unavailable'); END
                """)
                self.assertEqual(use(), [])
                self.assertIsNone(db.execute("SELECT 1 FROM global_pneuma").fetchone())
                db.execute("DROP TRIGGER reject_scroll")
                self.assertEqual(use(), [(3, 1, 1, 0, 1)])
                self.assertEqual(use(), [(4, 1, 1, 50, 1)])
                self.assertEqual(use(), [])
                self.assertIsNone(db.execute("SELECT 1 FROM global_bag WHERE guid = ?", (guid,)).fetchone())
        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, 40, class_id=41, config={587: 0, 1445: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(drain(client), [(0, 1, 1, 50, 1)])
