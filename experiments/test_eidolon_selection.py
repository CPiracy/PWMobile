"""Exercise role-specific selection of quest companions over the local TCP server."""

from contextlib import closing
from functools import partial
import unittest

from global_game import GlobalGameServer
from global_wire import integer, scalar_fields
from protocol.examples import example_body
import test_global_game as fixture
import test_global_practice as practice


class EidolonSelectionTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_only_earned_companions_can_replace_the_active_selection_across_restart(self):
        """Keep the last valid choice on malformed, unknown or premature requests."""
        first, second = 9201, 2**64 - 2
        missions = {str(first): 7501, str(second): 7502}
        quests = [{"mission_id": mission, "scene_class": 11,
                   "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
                   "action": {"complete_on_accept": True}} for mission in missions.values()]
        factory = partial(GlobalGameServer, eidolon_missions=missions)
        serve = partial(self.serve, game_factory=factory, quest=quests)

        def select(client, guid, *, allowed):
            """Send a choice and check the active GUID without assuming a callback."""
            case = "quest_companion" if guid == first else "unsigned_guid"
            client.send(10365, example_body(10365, case))
            updates = [body for code, body in self.replies(client) if code == 11999]
            self.assertEqual(updates, [example_body(11999, case)] if allowed else [])
            if allowed:
                self.assertEqual(dict(scalar_fields(updates[0])), {1: 0, 2: guid})

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "CompanionOne")
            self.read_scene(client, role)
            select(client, first, allowed=False)
            client.send(10276, integer(1, 1))
            self.assertNotIn(11999, dict(self.replies(client)))
            for guid in (first, second):
                mission = integer(1, missions[str(guid)])
                client.send(11257, mission)
                self.assertIn(10482, dict(self.replies(client)))
                select(client, guid, allowed=False)
                client.send(12895, mission)
                self.replies(client)
                select(client, guid, allowed=True)
            for body in (b"", b"\x08\x80", integer(1, 0), integer(1, 2**64 - 1), integer(1, 7),
                         integer(1, first) * 2, integer(2, first)):
                client.send(10365, body)
                self.assertNotIn(11999, dict(self.replies(client)))
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role)
            select(client, first, allowed=False)
            client.send(10276, integer(1, 1))
            updates = [dict(scalar_fields(body)) for code, body in self.replies(client) if code == 11999]
            self.assertEqual(updates, [{1: 0, 2: second}])
            select(client, first, allowed=True)
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as other:
                self.take(other, 10003)
                outsider = self.create(other, "CompanionTwo")
                self.read_scene(other, outsider)
                other.send(10276, integer(1, 1))
                self.assertNotIn(11999, dict(self.replies(other)))
                select(other, first, allowed=False)

        remapped = partial(GlobalGameServer, eidolon_missions={str(first): 7502})
        with self.serve(game_factory=remapped, quest=quests) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.assertNotIn(11999, dict(self.replies(client)))

    def test_earned_moon_shift_book_is_spent_once_for_the_selected_eidolon(self):
        """Learn from a quest reward and preserve a second copy across retries."""
        quest = {"mission_id": 7501, "scene_class": 11,
                 "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
                 "action": {"complete_on_accept": True}, "items": [{"item_id": 11550, "quantity": 2}]}
        bag = {"slots": 4, "items": {"11550": {"max_stack": 10, "bound": True}}}
        factory = partial(GlobalGameServer, eidolon_missions={"1": 7501})
        serve = partial(self.serve, game_factory=factory, quest=quest, bag=bag,
                        starting_stats=fixture.LAB_STARTING_STATS)
        learn = example_body(11276, "moon_shift")

        def attempt(client, payload):
            client.send(11276, payload)
            return [(code, body) for code, body in self.replies(client) if code in (10408, 12923)]

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "Lunar")
            self.read_scene(client, role)
            client.send(10276, integer(1, 1))
            self.replies(client)
            self.assertEqual(attempt(client, learn), [])
            client.send(11257, integer(1, 7501))
            self.assertIn(10482, dict(self.replies(client)))
            client.send(12895, integer(1, 7501))
            self.assertIn(10408, dict(self.replies(client)))
            self.assertEqual(attempt(client, learn), [])
            client.send(10365, integer(1, 1))
            self.assertIn(11999, dict(self.replies(client)))
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_bag SET item_id = 11006 WHERE character_id = ?", (role,))
            self.assertEqual(attempt(client, learn), [])
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_bag SET item_id = 11550 WHERE character_id = ?", (role,))
            for invalid in (b"", learn[:-1], learn + integer(1, 1),
                            integer(1, 2) + learn[2:], example_body(10053, "normal_book_example"),
                            learn[:-1] + bytes([1])):
                with self.subTest(payload=invalid.hex()):
                    self.assertEqual(attempt(client, invalid), [])
            for failure in ("ABORT, 'lesson failed'", "IGNORE"):
                with self.subTest(failure=failure), closing(web.connect()) as db:
                    db.execute(f"""CREATE TRIGGER reject_lesson BEFORE INSERT ON global_eidolon_skills
                                   BEGIN SELECT RAISE({failure}); END""")
                    self.assertEqual(attempt(client, learn), [])
                    self.assertEqual(db.execute(
                        "SELECT quantity FROM global_bag WHERE character_id = ? AND item_id = 11550",
                        (role,)).fetchone()[0], 2)
                    db.execute("DROP TRIGGER reject_lesson")
            result = dict(attempt(client, learn))
            self.assertEqual(result.get(12923), example_body(12923, "moon_shift"))
            stack = dict(scalar_fields(dict(scalar_fields(result[10408]))[3]))
            self.assertEqual((stack[1], stack[4]), (11550, 1))
            self.assertEqual(attempt(client, learn), [])

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role)
            client.send(10276, integer(1, 1))
            self.assertIn(11999, dict(self.replies(client)))
            self.assertEqual(attempt(client, learn), [])
            with closing(web.connect()) as db:
                self.assertEqual(db.execute(
                    "SELECT quantity FROM global_bag WHERE character_id = ? AND item_id = 11550",
                    (role,)).fetchone()[0], 1)
                self.assertEqual(db.execute(
                    "SELECT skill_id FROM global_eidolon_skills WHERE character_id = ? AND guid = '1'",
                    (role,)).fetchone()[0], 25)

    def test_profile_requires_real_missions_and_canonical_guids(self):
        """Reject ambiguous IDs, sentinels and references to absent missions."""
        quest = {"mission_id": 1, "scene_class": 11,
                 "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
                 "action": {"complete_on_accept": True}}
        for value in ({"1": 2}, {"1": True}, {"0": 1}, {"01": 1}, {str(2**64 - 1): 1}, [], {}):
            factory = partial(GlobalGameServer, eidolon_missions=value)
            with self.subTest(value=value), self.assertRaises(ValueError), self.serve(game_factory=factory, quest=quest):
                self.fail("An invalid companion profile should not start")
