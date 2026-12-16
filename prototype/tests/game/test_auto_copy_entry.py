"""Exercise an automatically accepted copy over the Global TCP listener."""

import struct
import unittest

import test_global_game as fixture

from pwm.game.global_game import Scene
from pwm.game.global_missions import ACCEPTED, WAIT_ENTER_COPY_SCENE
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer


class AutoCopyEntryTest(unittest.TestCase):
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

    def test_follow_up_waits_for_copy_entry_and_restores_the_assigned_layer(self):
        source_id, copy_id = 9011, 9012
        first_id, next_id = 7621, 7622
        source_position, copy_position = (0.25, 2.5, 0.25), (0.75, 4.5, 0.25)
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        platforms = struct.pack("<IBBHHHH", 0, 2, 0, 250, 200, 450, 400)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + floor + platforms)
        source = Scene(source_id, source_position, ground=ground, require_ground_contact=True)
        destination = Scene(copy_id, copy_position, ground=ground, require_ground_contact=True, exit_to=source_id)
        npc = {"data_id": 602, "position": list(source_position), "radius": 0.2}
        predecessor = {
            "scene_class": source_id,
            "mission_id": first_id,
            "npc": npc,
            "action": {"complete_on_accept": True},
            "auto_accept_next": next_id,
        }
        follow_up = {
            "scene_class": source_id,
            "mission_id": next_id,
            "npc": None,
            "turn_in_npc": npc,
            "action": {
                "copy_scene": {"scene_class": copy_id, "min_level": 1, "profession": 1, "excluded_missions": []}
            },
        }
        options = dict(extra_scenes=(destination,), quest=[predecessor, follow_up])
        first, next_mission = integer(1, first_id), integer(1, next_id)

        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "AutomaticCopy")
                self.read_scene(client, role, class_id=source_id)
                client.send(10276, integer(1, 1))
                self.take(client, 11306)
                client.send(11385, next_mission)
                self.flush_commands(client)
                client.send(11257, first)
                self.assert_mission_entry(self.take(client, 10482)[1], first_id, ACCEPTED)
                self.take(client, 11827)
                self.take(client, 11827)
                client.send(11385, next_mission)
                self.flush_commands(client)
                client.send(12895, first)
                self.assert_mission_entry(self.take(client, 10482)[1], next_id, WAIT_ENTER_COPY_SCENE)
                self.assertEqual(self.take(client, 12550), {1: first_id, 2: 1})
                client.send(12895, first)
                self.assertEqual(self.take(client, 12550), {1: first_id, 2: 0})
                self.flush_commands(client)

        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                other_role = self.create(client, "OtherCopyRole")
                self.read_scene(client, other_role, class_id=source_id)
                client.send(10276, integer(1, 1))
                self.assertNotIn(1, self.take(client, 11306))
                client.send(11385, next_mission)
                self.flush_commands(client)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=source_id), source_position)
                client.send(10276, integer(1, 1))
                self.assert_mission_entry(self.take(client, 11306)[1], next_id, WAIT_ENTER_COPY_SCENE)
                client.send(11385, next_mission)
                self.assertEqual(self.take(client, 11827), {1: next_id, 2: 0, 3: ACCEPTED})
                self.assertEqual(self.read_scene(client, role, class_id=copy_id, include_config=False), copy_position)

        with (
            self.serve(source, **options) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.assertEqual(self.read_scene(client, role, class_id=copy_id), copy_position)
            client.send(10276, integer(1, 1))
            self.assert_mission_entry(self.take(client, 11306)[1], next_id, ACCEPTED)
