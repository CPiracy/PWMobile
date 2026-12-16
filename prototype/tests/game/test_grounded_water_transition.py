"""Check land and water transitions across a server restart."""

import json
import os
import struct
import unittest
from pathlib import Path

import test_global_game as fixture

from pwm.game.global_game import Scene, load_scene
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer

ETHERBLADE_POLE = os.environ.get("PWSERVER_ETHERBLADE_POLE")


class GroundedWaterTransitionTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene

    def test_walks_across_land_water_land_and_resumes_after_restart(self):
        """Persist a mid-route position, restart, and finish the same water crossing."""
        poles = self.directory / "water-sectors.poles"
        header = struct.pack("<4sI4fii", b"POLE", 2, 1.0, 5.0, 1.0, 10.0, 5, 1)
        land = struct.pack("<IBBHH", 0, 1, 0, 200, 150)
        water = struct.pack("<IBBHH", 0, 0, 1, 200, 150)
        poles.write_bytes(header + land + water + water + land + land)

        profile = self.directory / "water-scene.json"
        settings = {
            "class_id": 11,
            "spawn": [0.25, 2.0, 0.5],
            "ground_poles": poles.name,
            "require_ground_contact": True,
            "allow_pole_swim": True,
        }
        profile.write_text(json.dumps(settings), encoding="utf-8")
        scene = load_scene(profile)
        start, midpoint, finish = (0.25, 2.0, 0.5), (2.5, 2.0, 0.5), (4.75, 2.0, 0.5)
        self.assertTrue(scene.accepts_move(start, midpoint))
        self.assertTrue(scene.accepts_move(midpoint, finish))

        profile.write_text(json.dumps(settings | {"allow_pole_swim": False}), encoding="utf-8")
        self.assertFalse(load_scene(profile).accepts_move(start, midpoint))
        profile.write_text(json.dumps(settings), encoding="utf-8")

        self.cross_water(scene, [midpoint], load_scene(profile), [finish])

    @unittest.skipUnless(ETHERBLADE_POLE, "Set PWSERVER_ETHERBLADE_POLE to the local Etherblade grid")
    def test_etherblade_spawn_shore_transition_survives_restart(self):
        """Walk to the shoreline from the ordinary spawn and resume swimming after restart."""
        grid = PoleGrid(Path(ETHERBLADE_POLE).read_bytes())
        scene = Scene(11, (121.65559, 299.48, 72.69311), ground=grid, require_ground_contact=True, allow_pole_swim=True)
        shore = (126.25, 298.99, 37.75)
        water = (126.25, 298.99, 37.25)
        self.assertTrue(grid.on_surface(shore))
        self.assertFalse(grid.in_water(shore))
        self.assertFalse(grid.on_surface(water))
        self.assertTrue(grid.in_water(water))
        self.assertFalse(grid.supports_grounded_move(shore, water, allow_swim=False))
        path = [
            (126.25, y, z)
            for y, z in (
                (300.07, 65.25),
                (301.18, 64.25),
                (300.31, 62.75),
                (299.75, 49.75),
                (300.67, 43.25),
                (301.54, 42.75),
                (301.75, 40.25),
                (300.47, 39.25),
                (299.9, 38.25),
            )
        ]
        self.cross_water(scene, [*path, shore, water], scene, [shore, water])

    def cross_water(self, scene, before, restored_scene, after):
        """Check every accepted position and the first scene snapshot after restart."""

        def check_position(actual, expected):
            for value, target in zip(actual, expected, strict=True):
                self.assertAlmostEqual(value, target, places=4)

        def walk(client, game, role, points):
            for point in points:
                client.send(13032, fixture.position(point))
                client.send(1)
                self.assertEqual(self.take(client, 2), {})
                saved = game.role("local", role)
                check_position(tuple(saved[axis] for axis in "xyz"), point)

        with self.serve(scene) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "WaterWalker")
                check_position(self.read_scene(client, role), scene.spawn)
                client.send(10276, integer(1, 1))
                walk(client, game, role, before)

        with self.serve(restored_scene) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354)[1], 0)
                check_position(self.read_scene(client, role), before[-1])
                client.send(10276, integer(1, 1))
                walk(client, game, role, after)


if __name__ == "__main__":
    unittest.main()
