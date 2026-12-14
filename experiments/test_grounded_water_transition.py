"""Exercise grounded movement across synthetic water sectors and a restart."""

import json
import struct
import unittest

from global_game import load_scene
from global_wire import integer
import test_global_game as fixture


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

        with self.serve(scene) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "WaterWalker")
                self.assertEqual(self.read_scene(client, role), start)
                client.send(10276, integer(1, 1))
                client.send(13032, fixture.position(midpoint))
                client.send(1)
                self.assertEqual(self.take(client, 2), {})
                saved = game.role("local", role)
                self.assertEqual(tuple(saved[axis] for axis in "xyz"), midpoint)

        scene = load_scene(profile)
        with self.serve(scene) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354)[1], 0)
                self.assertEqual(self.read_scene(client, role), midpoint)
                client.send(13032, fixture.position(finish))
                client.send(1)
                self.assertEqual(self.take(client, 2), {})
                saved = game.role("local", role)
                self.assertEqual(tuple(saved[axis] for axis in "xyz"), finish)


if __name__ == "__main__":
    unittest.main()
