"""Exercise the authored Wine and Memory route over the Global TCP listener."""

import json
import struct
import unittest
from contextlib import closing
from functools import partial
from pathlib import Path

import test_global_game as fixture

from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer


class WineCopyTest(unittest.TestCase):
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

    def test_wine_must_be_collected_and_delivered_before_turn_in(self):
        """Keep pickup separate from delivery, preserve it on login and discard it on Leave."""
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 4, 1) + cell * 4)
        walkable = dict(ground=ground, require_ground_contact=True)
        source = Scene(592, (0.25, 2.5, 0.25), **walkable)
        target = Scene(600, (0.75, 2.5, 0.25), exit_to=592, environment_id=-1, **walkable)
        pickup = (1.25, 2.5, 0.25)
        chief = {"data_id": 22503, "position": list(source.spawn), "radius": 0.25}
        previous = {
            "mission_id": 5605,
            "scene_class": 592,
            "npc": chief,
            "action": {"complete_on_accept": True},
        }
        profiles = Path(__file__).resolve().parents[3] / "experiments" / "mission_profiles"
        wine = json.loads((profiles / "lab-global-17990-tellus-5606.json").read_text(encoding="utf-8"))
        wine["npc"] = chief
        copy = wine["action"]["copy_scene"]
        copy["return_position"] = list(source.spawn)
        for event, point in zip(copy["events"], (pickup, target.spawn), strict=True):
            event["interaction"] = {"position": list(point), "radius": 0.25}
        serve = partial(
            self.serve,
            source,
            extra_scenes=(target,),
            quest=[previous, wine],
            starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS,
        )
        prerequisite = integer(1, 5605)
        mission = integer(1, 5606)
        interact = mission + integer(2, 0) + integer(3, 2)

        def acknowledge(client):
            """Read the scene snapshots before sending gameplay commands."""
            client.send(10276, integer(1, 1))
            client.send(1)
            while (packet := client.receive()) != (2, b""):
                self.assertIsNotNone(packet)
                if packet[0] == 1:
                    client.send(2)

        def enter(client):
            """Request the copy from the Chief."""
            client.send(11385, mission)
            self.read_scene(client, role, class_id=600, include_config=False)
            acknowledge(client)

        def state(web):
            """Read the committed stage and pickup phase."""
            with closing(web.connect()) as database:
                return tuple(
                    database.execute(
                        "SELECT stage, copy_event FROM global_missions WHERE character_id = ? AND mission_id = 5606",
                        (role,),
                    ).fetchone()
                )

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "WineReturn", profession=9)
            self.read_scene(client, role, class_id=592)
            acknowledge(client)
            client.send(11257, mission)
            self.assertEqual(self.take(client, 10482), {2: 0})
            client.send(11257, prerequisite)
            self.take(client, 10482)
            self.take(client, 11827)
            self.take(client, 11827)
            client.send(12895, prerequisite)
            self.assertEqual(self.take(client, 12550), {1: 5605, 2: 1})
            client.send(11257, mission)
            self.assert_mission_entry(self.take(client, 10482)[1], 5606, 3)
            self.flush_commands(client)
            enter(client)
            client.send(12040, interact)
            self.flush_commands(client)
            self.assertEqual(state(web), (1, 0))
            client.send(13032, fixture.position(pickup))
            client.send(12040, interact)
            client.send(12040, interact)
            self.flush_commands(client)
            self.assertEqual(state(web), (1, 1))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.assertEqual(self.read_scene(client, role, class_id=600), pickup)
            acknowledge(client)
            self.assertEqual(state(web), (1, 1))
            client.send(10449)
            self.take(client, 11827)
            self.take(client, 11827)
            self.take(client, 10167)
            self.read_scene(client, role, class_id=592, include_config=False)
            acknowledge(client)
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550), {1: 5606, 2: 0})
            self.assertEqual(state(web), (1, 0))
            self.assertEqual(game.role("local", role)["experience"], 0)

            enter(client)
            client.send(13032, fixture.position(pickup))
            client.send(12040, interact)
            client.send(13032, fixture.position(target.spawn))
            client.send(12040, interact)
            self.assertEqual(self.take(client, 11827), {1: 5606, 2: 0, 3: 2})
            self.take(client, 10167)
            self.assertEqual(self.read_scene(client, role, class_id=592, include_config=False), source.spawn)
            acknowledge(client)
            self.assertEqual(game.role("local", role)["experience"], 0)
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550), {1: 5606, 2: 1})
            self.take(client, 12432)
            self.take(client, 11468)
            self.take(client, 12432)
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550), {1: 5606, 2: 0})
            self.assertEqual(game.role("local", role)["experience"], 141)
            with closing(web.connect()) as database:
                balance = database.execute(
                    "SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0", (role,)
                ).fetchone()[0]
            self.assertEqual(balance, 183)
