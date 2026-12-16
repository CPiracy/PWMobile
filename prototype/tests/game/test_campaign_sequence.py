"""Verify that alternative campaign routes converge on the same saved mission."""

import unittest

import test_global_game as fixture

from pwm.game.global_game import Scene
from pwm.game.global_missions import ACCEPTED, COMPLETED, parse_missions
from pwm.protocol.global_wire import integer


class CampaignSequenceTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry

    def test_either_turned_in_branch_opens_the_follow_up_once(self):
        scene = Scene(9510, (0.25, 2.5, 0.25))
        branches, shared, manual = (7010, 7011), 7020, 7021
        npc = {"data_id": 602, "position": list(scene.spawn), "radius": 0.5}
        base = {"scene_class": scene.class_id, "npc": npc, "action": {"complete_on_accept": True}}
        profile = [dict(base, mission_id=branch, prerequisite_id=None, auto_accept_next=shared) for branch in branches]
        profile.extend(
            (
                dict(base, mission_id=shared, npc=None, turn_in_npc=npc, prerequisite_any_of=list(branches)),
                dict(base, mission_id=manual, prerequisite_any_of=list(branches)),
            )
        )

        def verify_mission_acceptance(client, mission_id):
            self.assert_mission_entry(self.take(client, 10482)[1], mission_id, ACCEPTED)
            for stage in (ACCEPTED, COMPLETED):
                self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: stage})

        def turn_in(client, mission_id, *, auto_accept=False):
            client.send(12895, integer(1, mission_id))
            if auto_accept:
                verify_mission_acceptance(client, shared)
            self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
            self.flush_commands(client)

        def verify_flags(fields, *missions):
            expected = [0] * 256
            for mission_id in missions:
                word, bit = divmod(mission_id, 32)
                expected[word] |= 1 << bit
            self.assertEqual([value for field, value in fields if field == 2], expected)

        roles = []
        with self.serve(scene, quest=profile) as (web, game):
            for branch in branches:
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, f"Branch{branch}")
                    roles.append(role)
                    self.read_scene(client, role, class_id=scene.class_id)
                    client.send(10276, integer(1, 1))
                    self.assertNotIn(1, self.take(client, 11306))
                    client.send(11257, integer(1, manual))
                    self.assertEqual(self.take(client, 10482), {2: 0})
                    client.send(11257, integer(1, branch))
                    verify_mission_acceptance(client, branch)
                    client.send(11257, integer(1, manual))
                    self.assertEqual(self.take(client, 10482), {2: 0})
                    turn_in(client, branch, auto_accept=True)
                    client.send(11257, integer(1, manual))
                    verify_mission_acceptance(client, manual)

        with self.serve(scene, quest=profile) as (web, game):
            for branch, role in zip(branches, roles, strict=True):
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.read_scene(client, role, class_id=scene.class_id)
                    client.send(10276, integer(1, 1))
                    snapshot = self.take(client, 11306, repeated=True)
                    active = [value for field, value in snapshot if field == 1]
                    self.assertEqual(len(active), 2)
                    for entry, mission_id in zip(active, (shared, manual), strict=True):
                        self.assert_mission_entry(entry, mission_id, COMPLETED)
                    verify_flags(snapshot, branch)
                    turn_in(client, shared)
                    other = next(mission_id for mission_id in branches if mission_id != branch)
                    client.send(11257, integer(1, other))
                    verify_mission_acceptance(client, other)
                    turn_in(client, other)
                    client.send(12895, integer(1, shared))
                    self.assertEqual(self.take(client, 12550), {1: shared, 2: 0})

    def test_alternative_prerequisites_must_be_distinct_earlier_ids(self):
        npc = {"data_id": 602, "position": [0, 0, 0], "radius": 1}
        base = {"scene_class": 9510, "npc": npc, "action": {"complete_on_accept": True}}
        first, second, next_id = 7010, 7011, 7020
        roots = [dict(base, mission_id=mission_id, prerequisite_id=None) for mission_id in (first, second)]
        invalid = (
            {"prerequisite_any_of": []},
            {"prerequisite_any_of": [first, first]},
            {"prerequisite_any_of": [first, next_id]},
            {"prerequisite_any_of": [first, 7777]},
            {"prerequisite_any_of": [first, True]},
            {"prerequisite_any_of": [first, second], "prerequisite_id": None},
        )
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_missions([*roots, dict(base, mission_id=next_id, **change)])
