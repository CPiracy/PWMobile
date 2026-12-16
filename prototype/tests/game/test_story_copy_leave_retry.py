"""Exercise retry of a native scene exit after a rejected write."""

import struct
import unittest
from contextlib import closing
from functools import partial
from sqlite3 import OperationalError
from unittest.mock import patch

import test_global_game as fixture
import test_practice_admission as practice_fixture

from pwm.game.global_game import Scene
from pwm.game.global_missions import ACCEPTED, WAIT_ENTER_COPY_SCENE
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer, scalar_fields


class StoryCopyLeaveRetryTest(unittest.TestCase):
    """Keep the saved phase and TCP scene synchronized on a refused exit."""

    setUp = practice_fixture.PracticeAdmissionTest.setUp
    serve = practice_fixture.PracticeAdmissionTest.serve
    ticket = practice_fixture.PracticeAdmissionTest.ticket
    connect = practice_fixture.PracticeAdmissionTest.connect
    take_body = practice_fixture.PracticeAdmissionTest.take_body
    take = practice_fixture.PracticeAdmissionTest.take
    create = practice_fixture.PracticeAdmissionTest.create
    read_scene = practice_fixture.PracticeAdmissionTest.read_scene
    replies = practice_fixture.PracticeAdmissionTest.replies

    def test_native_leave_can_retry_after_the_phase_reset_is_rejected(self):
        """Keep the old position and phase until the same socket commits its exit."""
        source_id, copy_id, mission_id, story, cutscene = range(7720, 7725)
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + floor * 3)
        source = Scene(source_id, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        copy = Scene(
            copy_id, (0.75, 2.5, 0.25), exit_to=source_id, environment_id=9, ground=ground, require_ground_contact=True
        )
        return_point = (1.25, 2.5, 0.25)
        quest = {
            "mission_id": mission_id,
            "scene_class": source_id,
            "npc": {"data_id": 7725, "position": list(return_point), "radius": 2},
            "action": {
                "copy_scene": {
                    "scene_class": copy_id,
                    "profession": 1,
                    "min_level": 1,
                    "excluded_missions": [],
                    "return_position": list(return_point),
                    "time_limit_seconds": 120,
                    "events": [{"story": story}, {"cutscene": cutscene}],
                }
            },
        }
        serve = partial(self.serve, source, extra_scenes=(copy,), quest=quest)

        def saved(web, role):
            """Read the scene and story phase in the same SQLite snapshot."""
            with closing(web.connect()) as database:
                return tuple(
                    database.execute(
                        """
                    SELECT scene_class, x, y, z, stage, copy_event, copy_deadline
                    FROM global_roles JOIN global_missions USING (character_id)
                    WHERE character_id = ? AND mission_id = ?
                """,
                        (role, mission_id),
                    ).fetchone()
                )

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: 1000
            self.take(client, 10003)
            role = self.create(client, "StoryExitRetry")
            self.read_scene(client, role, class_id=source_id)
            client.send(10276, integer(1, 1))
            self.replies(client)
            client.send(11257, integer(1, mission_id))
            entry = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(entry[10954]))[1], copy_id)
            client.send(10276, integer(1, 1))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[11461])), {1: 1120})
            client.send(11566, integer(1, story))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[11370])), {1: cutscene})
            initial = (copy_id, *copy.spawn, ACCEPTED, 1, 1120)
            self.assertEqual(saved(web, role), initial)

            with closing(web.connect()) as database:
                database.execute("""
                    CREATE TRIGGER skip_story_exit_phase BEFORE UPDATE OF copy_event ON global_missions
                    WHEN OLD.copy_event = 1 AND NEW.copy_event = 0 AND NEW.copy_deadline IS NULL
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                try:
                    client.send(10449)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(saved(web, role), initial)
                finally:
                    database.execute("DROP TRIGGER skip_story_exit_phase")

            client.send(10449)
            exit_packets = [(opcode, body) for opcode, body in self.replies(client) if opcode in (11827, 10167, 10954)]
            self.assertEqual([opcode for opcode, _ in exit_packets], [11827, 11827, 10167, 10954])
            for _, body in exit_packets[:2]:
                self.assertEqual(dict(scalar_fields(body)), {1: mission_id, 2: 0, 3: WAIT_ENTER_COPY_SCENE})
            assignment = dict(scalar_fields(exit_packets[-1][1]))
            self.assertEqual((assignment[1], assignment[5]), (source_id, role))
            self.assertEqual(tuple(struct.unpack("<f", assignment[field])[0] for field in (6, 7, 8)), return_point)
            returned = (source_id, *return_point, ACCEPTED, 0, None)
            self.assertEqual(saved(web, role), returned)
            client.send(10276, integer(1, 1))
            self.replies(client)
            client.send(10449)
            self.assertTrue({11827, 10167, 10954}.isdisjoint(dict(self.replies(client))))
            self.assertEqual(saved(web, role), returned)

            client.send(11385, integer(1, mission_id))
            entry = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(entry[10954]))[1], copy_id)
            client.send(10276, integer(1, 1))
            self.replies(client)
            with patch("pwm.game.global_game.load_titles", side_effect=OperationalError("title load probe")):
                client.send(10449)
                client.send(1)
                loading = []
                while packet := client.receive():
                    self.assertNotEqual(packet, (2, b""))
                    loading.append(packet[0])
            self.assertEqual(loading, [11827, 11827, 10167])
            self.assertEqual(saved(web, role), returned)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.assertEqual(self.read_scene(client, role, class_id=source_id), return_point)
