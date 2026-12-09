"""Exercise the authored entry to a cultivation trial over TCP."""

from contextlib import closing
from functools import partial
import struct
import unittest

from global_game import GlobalGameServer, Scene
from global_wire import blob, integer
from inspect_poles import PoleGrid
import test_global_game as fixture


class AuthoredCultivationTest(unittest.TestCase):
    """Use a separate game database for each cultivation route fixture."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    def test_trial_entry_uses_the_configured_accepted_mission_and_checked_copy(self):
        """Check refusals, normal scene assignment, and the saved return."""
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10.0, 2, 1) + cell * 2)
        source = Scene(9011, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        trial = Scene(9012, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=source.class_id)
        mission = 7622
        target = 762
        profile = {"target_level": target, "mission_id": mission}
        quest = {"mission_id": mission, "scene_class": source.class_id,
                 "npc": {"data_id": 96091, "position": list(source.spawn), "radius": 3},
                 "action": {"copy_scene": {"scene_class": trial.class_id, "min_level": 3,
                                          "profession": 1, "excluded_missions": []}}}
        request = integer(1, target)
        factory = partial(GlobalGameServer, cultivation=profile)

        with (self.serve(source, extra_scenes=(trial,), quest=quest, starting_stats=fixture.LAB_STARTING_STATS,
                         game_factory=factory) as (web, game),
              closing(web.connect()) as database):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "CultivationTrial")
                self.assertEqual(self.read_scene(client, role, class_id=source.class_id), source.spawn)

                client.send(12692, request)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.take(client, 11306)
                database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (3, role))
                client.send(12692, request)
                self.flush_commands(client)

                client.send(11257, integer(1, mission))
                self.assertEqual(self.take(client, 10482)[2], 1)
                database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (2, role))
                before = tuple(database.iterdump())
                client.send(12692, request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

                database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (3, role))
                before = tuple(database.iterdump())
                for invalid in (integer(1, target + 1), request * 2, b"\x08", blob(1, b"x"), integer(1, 2**31)):
                    with self.subTest(payload=invalid):
                        client.send(12692, invalid)
                        self.flush_commands(client)
                        self.assertEqual(tuple(database.iterdump()), before)

                client.send(12692, request)
                client.send(1)
                self.assertEqual(self.take(client, 11827), {1: mission, 2: 0, 3: 1})
                self.assertEqual(self.read_scene(client, role, level=3, class_id=trial.class_id,
                                                 include_config=False), trial.spawn)
                self.take(client, 2)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.assertEqual(game.role("local", role)["scene_class"], trial.class_id)
                stored = tuple(database.iterdump())
                client.send(12692, request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), stored)

                client.send(10449)
                waiting = {1: mission, 2: 0, 3: 3}
                self.assertEqual(self.take(client, 11827), waiting)
                self.assertEqual(self.take(client, 11827), waiting)
                self.assertEqual(self.take(client, 10167), {})
                self.assertEqual(self.read_scene(client, role, level=3, class_id=source.class_id,
                                                 include_config=False), source.spawn)

            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.assertEqual(self.read_scene(client, role, level=3, class_id=source.class_id), source.spawn)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.take(client, 11306)
                self.flush_commands(client)
