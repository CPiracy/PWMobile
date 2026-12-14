"""Exercise role-specific selection of quest companions over the local TCP server."""

from functools import partial
import unittest

from global_game import GlobalGameServer
from global_wire import integer, scalar_fields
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
            client.send(10365, integer(1, guid))
            updates = [dict(scalar_fields(body)) for code, body in self.replies(client) if code == 11999]
            self.assertEqual(updates, [{1: 0, 2: guid}] if allowed else [])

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

    def test_profile_requires_real_missions_and_canonical_guids(self):
        """Reject ambiguous IDs, sentinels and references to absent missions."""
        quest = {"mission_id": 1, "scene_class": 11,
                 "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
                 "action": {"complete_on_accept": True}}
        for value in ({"1": 2}, {"1": True}, {"0": 1}, {"01": 1}, {str(2**64 - 1): 1}, [], {}):
            factory = partial(GlobalGameServer, eidolon_missions=value)
            with self.subTest(value=value), self.assertRaises(ValueError), self.serve(game_factory=factory, quest=quest):
                self.fail("An invalid companion profile should not start")
