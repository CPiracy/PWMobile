"""Exercise separate timed story phases across role reconnects."""

import struct
import unittest
from contextlib import ExitStack
from functools import partial

import test_global_game as fixture
import test_practice_admission as practice_fixture

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import COMPLETED, WAIT_ENTER_COPY_SCENE
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer, scalar_fields


class StoryCopyDeadlineTest(unittest.TestCase):
    """Run two characters with staggered story attempts on the same scene."""

    setUp = practice_fixture.PracticeAdmissionTest.setUp
    serve = practice_fixture.PracticeAdmissionTest.serve
    ticket = practice_fixture.PracticeAdmissionTest.ticket
    connect = practice_fixture.PracticeAdmissionTest.connect
    take_body = practice_fixture.PracticeAdmissionTest.take_body
    take = practice_fixture.PracticeAdmissionTest.take
    create = practice_fixture.PracticeAdmissionTest.create
    read_scene = practice_fixture.PracticeAdmissionTest.read_scene
    replies = practice_fixture.PracticeAdmissionTest.replies

    def test_expired_role_cannot_hit_a_story_actor_after_reconnect(self):
        """Keep the live role's ending and the expired role's retry independent."""
        source_id, copy_id, mission_id, story, cutscene, actor, skill = range(7710, 7717)
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + floor * 2)
        source = Scene(source_id, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        spawn = (0.75, 2.5, 0.25)
        trial = Scene(
            copy_id,
            spawn,
            ground=ground,
            require_ground_contact=True,
            exit_to=source_id,
            environment_id=9,
            npcs=(SceneNpc(actor, 7717, spawn, 1, 2),),
        )
        limit = 120
        quest = {
            "mission_id": mission_id,
            "scene_class": source_id,
            "experience": 5,
            "silver": 7,
            "npc": {"data_id": 7718, "position": list(source.spawn), "radius": 1},
            "action": {
                "copy_scene": {
                    "scene_class": copy_id,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                    "return_position": list(source.spawn),
                    "time_limit_seconds": limit,
                    "events": [{"story": story}, {"cutscene": cutscene, "npcs": [actor]}],
                }
            },
        }
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 5, "radius": 2, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": copy_id, "server_id": actor, "hp": 5, "experience": 11}],
        }
        serve = partial(
            self.serve,
            source,
            extra_scenes=(trial,),
            quest=quest,
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        )
        mission = integer(1, mission_id)
        now = 1000

        def acknowledge(client):
            """Read the scene packets after the confirmed entry."""
            client.send(10276, integer(1, 1))
            return dict(self.replies(client))

        def select(client, role, *, fresh=False):
            """Select a fresh role in the source or restore the same role in the copy."""
            self.take(client, 10003)
            if fresh:
                self.assertEqual(self.create(client, f"StoryDeadline{role}"), role)
            else:
                client.send(11271, integer(1, role))
                self.take(client, 12354)
            self.read_scene(client, role, class_id=source_id if fresh else copy_id)
            return acknowledge(client)

        def enter(client, role, *, fresh=False):
            """Start an attempt and confirm its opening event and deadline."""
            client.send(11257 if fresh else 11385, mission)
            entry = dict(self.replies(client))
            if fresh:
                self.assertIn(10482, entry)
            assignment = dict(scalar_fields(entry[10954]))
            self.assertEqual((assignment[1], assignment[5]), (copy_id, role))
            initial = acknowledge(client)
            self.assertEqual(dict(scalar_fields(initial[11461])), {1: now + limit})
            self.assertEqual(dict(scalar_fields(initial[12974])), {1: story})

        with serve() as (web, game), ExitStack() as stack:
            web.clock = lambda: now
            left, right = (
                stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                for key in (fixture.TEST_KEY, fixture.OTHER_KEY)
            )
            for role, client in ((1, left), (2, right)):
                select(client, role, fresh=True)
            enter(left, 1, fresh=True)
            left.send(11566, integer(1, story))
            phase = dict(self.replies(left))
            self.assertEqual(dict(scalar_fields(phase[11370])), {1: cutscene})
            self.assertIn(10870, phase)
            now += 60
            enter(right, 2, fresh=True)

        now = 1000 + limit
        with serve() as (web, game), ExitStack() as stack:
            web.clock = lambda: now
            left, right = (
                stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                for key in (fixture.TEST_KEY, fixture.OTHER_KEY)
            )
            expired = select(left, 1)
            self.assertEqual(dict(scalar_fields(expired[11977])), {1: 0, 2: copy_id, 11: 30000})
            self.assertTrue({10870, 11370}.isdisjoint(expired))
            active = select(right, 2)
            self.assertEqual(dict(scalar_fields(active[11461])), {1: 1000 + 60 + limit})
            self.assertEqual(dict(scalar_fields(active[12974])), {1: story})

            left.send(12890, integer(1, skill) + integer(2, actor))
            self.assertTrue({10672, 11468}.isdisjoint(dict(self.replies(left))))
            self.assertEqual(game.role("local", 1)["experience"], 0)

            right.send(11841, integer(1, cutscene))
            self.assertTrue({10954, 11827}.isdisjoint(dict(self.replies(right))))
            right.send(11566, integer(1, story))
            self.assertIn(11370, dict(self.replies(right)))
            right.send(12890, integer(1, skill) + integer(2, actor))
            hit = dict(self.replies(right))
            self.assertEqual(dict(scalar_fields(hit[10672])), {1: actor, 2: 0})
            self.assertEqual(dict(scalar_fields(hit[11468])), {1: 11})
            right.send(11841, integer(1, cutscene))
            completion = dict(self.replies(right))
            self.assertEqual(dict(scalar_fields(completion[11827])), {1: mission_id, 2: 0, 3: COMPLETED})
            self.assertEqual(dict(scalar_fields(completion[10954]))[1], source_id)
            acknowledge(right)
            for success in (1, 0):
                right.send(12895, mission)
                self.assertEqual(dict(scalar_fields(dict(self.replies(right))[12550])), {1: mission_id, 2: success})
            self.assertEqual(game.role("second", 2)["experience"], 16)

            now += 30
            transition = []
            while True:
                packet = left.receive()
                self.assertIsNotNone(packet)
                opcode, body = packet
                if opcode == 1:
                    left.send(2)
                elif opcode == 10528:
                    self.assertEqual(dict(scalar_fields(body)), {1: 2})
                else:
                    transition.append(packet)
                if opcode == 10954:
                    break
            self.assertEqual([opcode for opcode, _ in transition], [11827, 11827, 10167, 10954])
            for _, body in transition[:2]:
                self.assertEqual(dict(scalar_fields(body)), {1: mission_id, 2: 0, 3: WAIT_ENTER_COPY_SCENE})
            assignment = dict(scalar_fields(transition[-1][1]))
            self.assertEqual((assignment[1], assignment[5]), (source_id, 1))
            self.assertEqual(tuple(struct.unpack("<f", assignment[field])[0] for field in (6, 7, 8)), source.spawn)
            self.take(left, 12507)
            acknowledge(left)
            left.send(12895, mission)
            self.assertEqual(dict(scalar_fields(dict(self.replies(left))[12550])), {1: mission_id, 2: 0})
            enter(left, 1)
            left.send(11566, integer(1, story))
            fresh_actor = dict(scalar_fields(dict(self.replies(left))[10870]))
            self.assertEqual(dict(scalar_fields(fresh_actor[1]))[12], 5)
