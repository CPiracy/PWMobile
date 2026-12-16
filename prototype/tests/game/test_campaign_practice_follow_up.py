"""Replay the recorded order from the practice copy to the next mission."""

import struct
import unittest
from unittest.mock import Mock

import test_global_game as fixture
import test_global_practice as practice_fixture

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, COMPLETED, WAIT_ENTER_COPY_SCENE
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer, scalar_fields


class CampaignPracticeFollowUpTest(unittest.TestCase):
    """Run the observed mission order with the authored TCP fixtures."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_same_role_completes_practice_then_accepts_the_introduction(self):
        """Check separate acceptance, automatic follow-up and persistence."""
        practice, introduction, follow_up = 713, 916, 257
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + floor * 2)
        source = Scene(fixture.LAB_QUEST["scene_class"], (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        copy_id, target, skill = 9015, 9016, 9017
        spawn = (0.75, 2.5, 0.25)
        trial = Scene(
            copy_id,
            spawn,
            exit_to=source.class_id,
            ground=ground,
            require_ground_contact=True,
            npcs=(SceneNpc(target, 9018, spawn, 1, 1),),
        )
        ready = {"complete_on_accept": True}
        guide = dict(fixture.LAB_QUEST["npc"], position=list(source.spawn))
        missions = [
            dict(
                fixture.LAB_QUEST,
                mission_id=practice,
                npc=guide,
                action={
                    "copy_scene": {
                        "scene_class": copy_id,
                        "min_level": 1,
                        "profession": 4,
                        "excluded_missions": [],
                        "defeat_targets": [target],
                    }
                },
            ),
            dict(
                fixture.LAB_QUEST,
                mission_id=introduction,
                prerequisite_id=practice,
                npc=guide,
                action=ready,
                auto_accept_next=follow_up,
            ),
            dict(fixture.LAB_QUEST, mission_id=follow_up, npc=None, turn_in_npc=guide, action=ready),
        ]
        combat = {
            "attacks": [
                {"profession": 4, "skill_id": skill, "min_level": 1, "damage": 10, "radius": 2.5, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": copy_id, "server_id": target, "hp": 10, "requires_mission": practice}],
        }
        options = dict(
            extra_scenes=(trial,), quest=missions, combat=combat, starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS
        )

        with (
            self.serve(source, **options) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "PracticeFollowUp", profession=4)
            self.read_scene(client, role, class_id=source.class_id)
            client.send(10276, integer(1, 1))
            self.replies(client)

            client.send(11257, integer(1, introduction))
            self.assertEqual(self.take(client, 10482), {2: 0})
            client.send(11257, integer(1, practice))
            self.assert_mission_entry(self.take(client, 10482)[1], practice, WAIT_ENTER_COPY_SCENE)
            client.send(11385, integer(1, practice))
            self.assertEqual(self.take(client, 11827), {1: practice, 2: 0, 3: ACCEPTED})
            self.read_scene(client, role, class_id=copy_id, include_config=False)
            client.send(10276, integer(1, 1))
            self.assertIn(10870, dict(self.replies(client)))
            client.send(12890, integer(1, skill) + integer(2, target))
            victory = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(victory[10672])), {1: target, 2: 0})
            self.assertEqual(dict(scalar_fields(victory[11827])), {1: practice, 2: 0, 3: COMPLETED})
            assignment = dict(scalar_fields(victory[10954]))
            self.assertEqual((assignment[1], assignment[5]), (source.class_id, role))
            client.send(10276, integer(1, 1))
            self.replies(client)

            client.send(11257, integer(1, introduction))
            self.assertEqual(self.take(client, 10482), {2: 0})
            client.send(12895, integer(1, practice))
            result = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(result[12550])), {1: practice, 2: 1})
            self.assertNotIn(10482, result)

            client.send(11257, integer(1, introduction))
            accepted = self.take(client, 10482)
            self.assert_mission_entry(accepted[1], introduction, ACCEPTED)
            self.assertEqual(accepted[2], 1)
            for stage in (ACCEPTED, COMPLETED):
                self.assertEqual(self.take(client, 11827), {1: introduction, 2: 0, 3: stage})

            client.send(12895, integer(1, introduction))
            outcome = [
                (opcode, dict(scalar_fields(body)))
                for opcode, body in self.replies(client)
                if opcode in (10482, 11827, 12550)
            ]
            self.assertEqual([opcode for opcode, _ in outcome], [10482, 11827, 11827, 12550])
            self.assert_mission_entry(outcome[0][1][1], follow_up, ACCEPTED)
            self.assertEqual(outcome[0][1][2], 1)
            self.assertEqual(
                [fields for _, fields in outcome[1:]],
                [
                    {1: follow_up, 2: 0, 3: ACCEPTED},
                    {1: follow_up, 2: 0, 3: COMPLETED},
                    {1: introduction, 2: 1},
                ],
            )

        with (
            self.serve(source, **options) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, class_id=source.class_id)
            client.send(10276, integer(1, 1))
            snapshot = list(scalar_fields(dict(self.replies(client))[11306]))
            (active,) = (body for field, body in snapshot if field == 1)
            self.assert_mission_entry(active, follow_up, COMPLETED)
            done = [mask for field, mask in snapshot if field == 2]
            for mission in (practice, introduction):
                self.assertTrue(done[mission // 32] & (1 << (mission % 32)))

    def test_horse_exclusions_and_guard_timer_survive_reentry(self):
        """Keep sibling missions exclusive and restore the authored timed handoff."""
        scene = Scene(11, fixture.SPAWN)
        npc = dict(fixture.LAB_QUEST["npc"], position=list(scene.spawn), radius=2)
        ready = {"complete_on_accept": True}
        base = {"scene_class": 11, "npc": npc, "action": ready}
        missions = [
            base | {"mission_id": 918},
            base
            | {
                "mission_id": 919,
                "prerequisite_id": 918,
                "excluded_missions": [920, 921],
                "can_abandon": True,
                "action": {"position": [210, 324, 201], "radius": 1},
            },
            base
            | {"mission_id": 920, "prerequisite_id": 918, "excluded_missions": [919, 921], "auto_accept_next": 256},
            base | {"mission_id": 921, "prerequisite_id": 918, "excluded_missions": [919, 920]},
            base
            | {
                "mission_id": 256,
                "prerequisite_id": 920,
                "npc": None,
                "turn_in_npc": npc,
                "action": {"countdown_seconds": 15},
                "experience": 42,
                "silver": 60,
            },
            base | {"mission_id": 950, "prerequisite_id": 918, "auto_accept_next": 951},
            base
            | {"mission_id": 951, "prerequisite_id": 950, "npc": None, "turn_in_npc": npc, "excluded_missions": [920]},
        ]
        clock = Mock(return_value=1000)
        options = {"quest": missions, "starting_stats": fixture.LAB_STARTING_STATS}

        with self.serve(scene, **options) as (web, game):
            web.clock = clock
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "HorseRoute")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(11257, integer(1, 918))
                self.take(client, 10482)
                self.replies(client)
                client.send(12895, integer(1, 918))
                self.assertEqual(self.take(client, 12550), {1: 918, 2: 1})
                client.send(11257, integer(1, 919))
                self.assert_mission_entry(self.take(client, 10482)[1], 919, ACCEPTED)
                client.send(11257, integer(1, 920))
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(12918, integer(1, 919))
                self.assertEqual(self.take(client, 11347), {1: 919, 2: 1})
                client.send(11257, integer(1, 920))
                self.assert_mission_entry(self.take(client, 10482)[1], 920, ACCEPTED)
                self.replies(client)
                client.send(12895, integer(1, 920))
                packets = dict(self.replies(client))
                self.assert_mission_entry(dict(scalar_fields(packets[10482]))[1], 256, ACCEPTED)
                self.assertEqual(dict(scalar_fields(packets[11525])), {1: 256, 2: 0, 3: 0, 4: 15})
                self.assertEqual(dict(scalar_fields(packets[12550])), {1: 920, 2: 1})

        clock.return_value = 1007
        with self.serve(scene, **options) as (web, game):
            web.clock = clock
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                packets = dict(self.replies(client))
                self.assert_mission_entry(dict(scalar_fields(packets[11306]))[1], 256, ACCEPTED)
                self.assertEqual(dict(scalar_fields(packets[11525])), {1: 256, 2: 0, 3: 0, 4: 8})
                client.send(11257, integer(1, 921))
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(12895, integer(1, 256))
                self.assertEqual(self.take(client, 12550), {1: 256, 2: 0})
                clock.return_value = 1015
                client.send(12895, integer(1, 256))
                completed = [(opcode, dict(scalar_fields(body))) for opcode, body in self.replies(client)]
                self.assertIn((11525, {1: 256, 2: 0, 3: 0, 4: 0}), completed)
                self.assertIn((11827, {1: 256, 2: 0, 3: COMPLETED}), completed)
                self.assertIn((12550, {1: 256, 2: 1}), completed)
                self.assertIn((12432, {1: role, 10: 60}), completed)
                client.send(12895, integer(1, 256))
                self.assertEqual(self.take(client, 12550), {1: 256, 2: 0})
                self.assertEqual(game.role("local", role)["experience"], 42)
                client.send(11257, integer(1, 950))
                self.assert_mission_entry(self.take(client, 10482)[1], 950, ACCEPTED)
                self.replies(client)
                client.send(12895, integer(1, 950))
                packets = dict(self.replies(client))
                self.assertEqual(dict(scalar_fields(packets[12550])), {1: 950, 2: 1})
                self.assertNotIn(10482, packets)
