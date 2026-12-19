"""Exercise the native Black and White two-component dye request."""

import unittest
from contextlib import closing
from functools import partial

import test_authored_meridians
import test_global_game as fixture
from protocol.fixture_fields import integer, scalar_fields

from pwm.game.global_game import GlobalGameServer


class NativeDyePairTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    ticket = fixture.GlobalGameTest.ticket
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = test_authored_meridians.AuthoredMeridianTest.replies

    def test_black_and_white_are_charged_and_restored_together(self):
        outfit, black, white = 22014, 24535, 24500
        bag = {
            "slots": 2,
            "items": {
                str(outfit): {"max_stack": 1, "bound": True, "costume": 4, "costume_visual": 131},
                str(black): {"max_stack": 99, "bound": True},
                str(white): {"max_stack": 99, "bound": True},
            },
        }
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, scene_players=True))
        request = bytes.fromhex("08 04 10 04 18 01 20 01")
        for restored in (False, True):
            with (
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as owner,
                self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as observer,
                closing(web.connect()) as database,
            ):
                if not restored:
                    roles = []
                for index, (client, name) in enumerate(((owner, "DyePairOwner"), (observer, "DyePairWatcher"))):
                    self.take(client, 10003)
                    if restored:
                        role = roles[index]
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                    else:
                        role = self.create(client, name, profession=4 if index == 0 else 1)
                        roles.append(role)
                    self.read_scene(client, role, config={587: 0, 801: 1, 803: 1})
                    client.send(10276, integer(1, 1))
                    packets = self.replies(client)
                    if restored and client is owner:
                        wardrobe = dict(packets)[10431]
                        entry = [value for tag, value in scalar_fields(wardrobe) if tag == 1][0]
                        self.assert_colors(entry)
                        self.assertEqual(dict(scalar_fields(dict(packets)[12366])), {1: 92, 2: 0})
                    if restored and client is observer:
                        self.assert_model(dict(packets)[12507], roles[0], visible=True)
                self.replies(owner)
                self.replies(observer)
                owner_id = roles[0]
                if restored:
                    self.assertEqual(
                        database.execute(
                            "SELECT color_index FROM global_costume_dye WHERE character_id = ?",
                            (owner_id,),
                        ).fetchone()[0],
                        4,
                    )
                    continue
                self.assertTrue(game.grant_item("local", owner_id, outfit, 1))
                stack = dict(scalar_fields(self.take(owner, 10408)[3]))
                owner.send(10894, integer(1, 0) + integer(2, stack[2]) + integer(3, 1))
                self.replies(owner)
                owner.send(10631, integer(1, 4))
                self.replies(owner)
                self.replies(observer)
                self.assertTrue(game.grant_item("local", owner_id, black, 17))
                self.replies(owner)
                before = tuple(database.iterdump())
                owner.send(10640, request)
                self.assertEqual(self.replies(owner), [])
                self.assertEqual(self.replies(observer), [])
                self.assertEqual(tuple(database.iterdump()), before)
                self.assertTrue(game.grant_item("local", owner_id, white, 8))
                self.replies(owner)
                database.execute("""
                    CREATE TRIGGER skip_dye_pair BEFORE INSERT ON global_costume_dye
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                before = tuple(database.iterdump())
                owner.send(10640, request)
                self.assertEqual(self.replies(owner), [])
                self.assertEqual(self.replies(observer), [])
                self.assertEqual(tuple(database.iterdump()), before)
                database.execute("DROP TRIGGER skip_dye_pair")
                owner.send(10640, request)
                packets = self.replies(owner)
                self.assertEqual(
                    [
                        dict(scalar_fields(dict(scalar_fields(body))[3]))[4]
                        for message, body in packets
                        if message == 10408
                    ],
                    [9, 0],
                )
                self.assert_colors(dict(scalar_fields(dict(packets)[11727]))[2])
                self.assertEqual(dict(scalar_fields(dict(packets)[12366])), {1: 92, 2: 0})
                self.assert_model(dict(packets)[10716], owner_id)
                self.assert_model(dict(self.replies(observer))[10716], owner_id)
                self.assertEqual(
                    [
                        tuple(row)
                        for row in database.execute(
                            "SELECT item_id, quantity FROM global_bag WHERE character_id = ?",
                            (owner_id,),
                        )
                    ],
                    [(black, 9)],
                )
                owner.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(owner, 10333)[1]))[160], 92)
                after = tuple(database.iterdump())
                owner.send(10640, request)
                self.assertEqual(self.replies(owner), [])
                self.assertEqual(self.replies(observer), [])
                self.assertEqual(tuple(database.iterdump()), after)

    def assert_colors(self, payload):
        """Check that the only newly unlocked colors are White and Black."""
        fields = list(scalar_fields(payload))
        self.assertEqual(dict(fields)[4], 4)
        self.assertEqual(
            [value for field, value in fields if field == 3], [int(index in (0, 4)) for index in range(50)]
        )

    def assert_model(self, payload, owner_id, *, visible=False):
        """Check either the scene snapshot or the live costume update."""
        tags = (4, 54, 55) if visible else (1, 42, 43)
        fields = dict(scalar_fields(payload))
        self.assertEqual(tuple(fields[tag] for tag in tags), (owner_id, 131, 4))
