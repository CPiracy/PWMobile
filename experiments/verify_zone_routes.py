"""Check independent zone assignments against locally supplied terrain and entry hints."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import unittest

from global_game import Scene
from global_wire import integer, scalar_fields
from inspect_poles import PoleGrid
import test_global_game as fixture
import test_global_practice as practice


class ZoneReplay(unittest.TestCase):
    """Keep assignments distinct even when coordinates coincide or a cell has multiple layers."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies
    terrain: Path
    catalog: Path

    def route_inputs(self, classes):
        """Read the selected class hints and require a complete local survey."""
        city = Scene(11, (206.42, 323.463, 201.0), require_ground_contact=True,
                     ground=PoleGrid((self.terrain / "Zc_jianxiancheng.poles").read_bytes()))
        with self.catalog.open(encoding="utf-8-sig") as stream:
            entries = {row["scene_id"]: row["navigation"]["entry_xyz"] for row in map(json.loads, stream)
                       if row["scene_id"] in classes}
        self.assertEqual(set(entries), set(classes))
        return city, entries

    def test_return_after_zone_walk(self):
        """Check each environment, walk, reconnect, leave and reconnect outside."""
        grid = PoleGrid((self.terrain / "fb_anyingkuangchao.poles").read_bytes())
        city, entries = self.route_inputs(range(3551, 3558))
        for environment, scene_id in enumerate(sorted(entries), 230):
            with self.subTest(scene=scene_id):
                x, hint, z = entries[scene_id]
                y = min(grid.surfaces_at(x, z), key=lambda height: abs(height - hint))
                zone = Scene(scene_id, (x, y, z), ground=grid, require_ground_contact=True,
                             environment_id=environment, exit_to=city.class_id, exit_position=(121.64, 299.48, 72.14))
                self.database = self.directory / f"zone-{scene_id}.sqlite3"
                self.replay(zone, city)

    def test_return_from_each_abyssal_layer(self):
        """Check each surface independently without choosing the official entry layer."""
        grid = PoleGrid((self.terrain / "fb_hongmengjing.poles").read_bytes())
        city, entries = self.route_inputs(range(3501, 3507))
        for scene_id, (x, _, z) in sorted(entries.items()):
            layers = grid.surfaces_at(x, z)
            self.assertEqual(len(layers), 2 if scene_id in (3501, 3502) else 1)
            for y in layers:
                with self.subTest(scene=scene_id, layer=y):
                    zone = Scene(scene_id, (x, y, z), ground=grid, require_ground_contact=True,
                                 exit_to=city.class_id, exit_position=(121.64, 299.48, 72.14),
                                 abyssal_start=True, copy_deadline=1100)
                    self.database = self.directory / f"zone-{scene_id}-{y}.sqlite3"
                    self.replay(zone, city)

    def replay(self, zone, city):
        """Walk and restore the specified diagnostic layer before returning to the city.

        Args:
            zone: Assigned room with a ground grid and environment.
            city: Registered return destination.
        """
        point = zone.spawn
        role = None
        start, extra = (city, zone) if zone.abyssal_start else (zone, city)
        for expected in (zone, zone, city):
            with self.serve(start, extra_scenes=(extra,), starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
                web.clock = lambda: 1000
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    fresh = role is None
                    if fresh:
                        role = self.create(client, "ZoneVisitor")
                        if zone.abyssal_start:
                            self.read_scene(client, role, class_id=city.class_id)
                            client.send(10276, integer(1, 1))
                            self.replies(client)
                            with closing(web.connect()) as db, db:
                                db.execute("UPDATE global_role_stats SET level=99 WHERE character_id=?", (role,))
                            client.send(12052, integer(1, 1))
                    else:
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                    saved = self.read_scene(client, role, 99 if zone.abyssal_start else 1,
                                            class_id=expected.class_id, include_config=not (fresh and zone.abyssal_start))
                    for value, reference in zip(saved, point, strict=True):
                        self.assertAlmostEqual(value, reference, delta=0.0001)
                    client.send(10276, integer(1, 1))
                    packets = dict(self.replies(client))
                    if expected is city:
                        self.assertNotIn(12908, packets)
                        continue
                    if zone.environment_id is None:
                        self.assertNotIn(12908, packets)
                    else:
                        self.assertEqual(dict(scalar_fields(packets[12908])), {1: zone.environment_id})
                    if not fresh:
                        client.send(10449)
                        exit_frames = dict(self.replies(client))
                        self.assertEqual(10167 in exit_frames, zone.environment_id is not None)
                        self.assertEqual(dict(scalar_fields(exit_frames[10954]))[1], city.class_id)
                        point = zone.exit_position
                        continue
                    visited = {point}
                    for _ in range(6):
                        x, y, z = point
                        step = zone.ground.step
                        options = ((a, b, c)
                                   for a, c in ((x + step, z), (x, z + step), (x - step, z), (x, z - step))
                                   for b in zone.ground.surfaces_at(a, c)
                                   if abs(b - y) < step and (a, b, c) not in visited)
                        point = next((p for p in options if zone.accepts_move(point, p)), None)
                        self.assertIsNotNone(point)
                        visited.add(point)
                        client.send(13032, fixture.position(point))
                        self.replies(client)
                        row = game.role("local", role)
                        for axis, value in zip("xyz", point, strict=True):
                            self.assertAlmostEqual(row[axis], value, delta=0.0001)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terrain", type=Path, required=True, help="Local Map directory")
    parser.add_argument("--catalog", type=Path, required=True, help="Local scene-classes.jsonl survey")
    args = parser.parse_args()
    ZoneReplay.terrain = args.terrain
    ZoneReplay.catalog = args.catalog
    unittest.main(argv=[__file__], verbosity=2)
