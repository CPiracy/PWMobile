"""Replay two measured Bottom Plane walks on the local server with user-supplied terrain."""

import argparse
import json
import struct
import sys
import unittest
from collections import deque
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path

from protocol.fixture_fields import integer, scalar_fields
from pwm.db.query import execute
from pwm.db.roles import Stats
from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid
from sqlalchemy import update

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prototype/tests/game"))
import test_global_game as fixture
import test_global_practice as practice

TRACE = (
    Path(__file__).resolve().parents[1]
    / "research/screenshots/map-acceptance"
    / "rtx-20261211-bottom-plane/native-events.ndjson"
)
ORIGIN = (193.39, 499.66, 212.15)


class BottomPlaneReplay(unittest.TestCase):
    """Check configured assignments separately from the original destination policy."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    create = fixture.GlobalGameTest.create
    replies = practice.GlobalPracticeTest.replies
    terrain: Path
    trace = TRACE

    def assert_point(self, actual, expected):
        """Compare a position after the wire float conversion."""
        for value, reference in zip(actual, expected, strict=True):
            self.assertAlmostEqual(value, reference, delta=0.0001)

    def assert_rejected_walk(self, client, game, role, destination):
        """Check that the server restores the exact surface without changing the saved role.

        Args:
            client: Active loopback player.
            game: Server holding the scene assignment.
            role: Selected role ID.
            destination: Recorded point outside the current walking layer.
        """
        before = game.role("local", role)
        client.send(13032, fixture.position(destination))
        correction = dict(scalar_fields(dict(self.replies(client))[10049]))
        self.assertEqual(correction[1], role)
        for tag, axis in enumerate("xyz", 2):
            self.assertEqual(correction[tag], round(before[axis] * 100))
        self.assertEqual(game.role("local", role), before)

    def test_manual_entry(self):
        """Enter the configured safe point and replay the recorded walk."""
        self.replay(450, "fb_piaomiaoju", 4205, 4169, automatic=False)

    def test_automatic_entry(self):
        """Wait for assignment after automatic acceptance and restore the upper layer."""
        self.replay(451, "fb_ronghuoxin", 4170, 4171, automatic=True)

    def test_catalog_entry_height_matches_only_ronghuoxin(self):
        """Check the shared catalog hint against each class's own POLE grid."""
        entry = (162.28, 85.93, 275.04)
        piaomiaoju = PoleGrid((self.terrain / "fb_piaomiaoju.poles").read_bytes())
        ronghuoxin = PoleGrid((self.terrain / "fb_ronghuoxin.poles").read_bytes())
        self.assertFalse(piaomiaoju.on_ground_or_water(entry))
        self.assertEqual(piaomiaoju.base_surface(entry[0], entry[2]), 284.31)
        self.assertEqual(ronghuoxin.surfaces_at(entry[0], entry[2]), (83.91, 85.93, 171.82))
        self.assertEqual(ronghuoxin.resolve_entry(entry), entry)

    def test_base_ground_does_not_connect_candidate_points(self):
        """Find the reachable base layers using only single-cell cardinal ground steps."""

        def center(cell, step):
            x, z, y = cell
            return (x + 0.5) * step, y, (z + 0.5) * step

        upper = (162.28, 171.82, 275.04)
        for map_name, start, end in (
            ("fb_piaomiaoju", (88.89, 306.08, 109.71), (158.64, 325.05, 240.35)),
            ("fb_ronghuoxin", (162.28, 85.93, 275.04), upper),
            ("fb_ronghuoxin", (141.88, 88.77, 294.24), upper),
        ):
            with self.subTest(start=start, end=end):
                ground = PoleGrid((self.terrain / f"{map_name}.poles").read_bytes())
                cell_center = partial(center, step=ground.step)
                origin = (*ground.cell_at(start[0], start[2]), start[1])
                goal = (*ground.cell_at(end[0], end[2]), end[1])
                self.assertTrue(ground.supports_grounded_move(start, cell_center(origin)))
                self.assertTrue(ground.supports_grounded_move(cell_center(goal), end))
                visited = {origin}
                pending = deque([origin])
                while pending and goal not in visited:
                    current = pending.popleft()
                    x, z, y = current
                    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, nz = x + dx, z + dz
                        cx, _, cz = cell_center((nx, nz, y))
                        for height in ground.surfaces_at(cx, cz):
                            neighbor = nx, nz, height
                            if (
                                neighbor not in visited
                                and abs(height - y) <= ground.step
                                and ground.supports_grounded_move(cell_center(current), cell_center(neighbor))
                            ):
                                visited.add(neighbor)
                                pending.append(neighbor)
                self.assertNotIn(goal, visited)

    def test_lower_edge_accepts_both_recorded_walks(self):
        """Check the joystick detour separately from the rejected diagonal."""
        ground = PoleGrid((self.terrain / "fb_ronghuoxin.poles").read_bytes())
        start = (146.30881, 85.52, 290.40329)
        finish = (145.83212, 85.52, 289.84601)
        corner = (146.30881, 85.52, 289.90329)
        self.assertTrue(ground.on_surface(start))
        self.assertTrue(ground.on_surface(finish))
        self.assertFalse(ground.supports_grounded_move(start, finish))
        for middle, end in (
            ((146.07132, 85.52, 289.86865), (145.62306, 85.52, 289.80328)),
            ((145.89320, 85.52, 289.72269), (145.89320, 85.52, 289.22269)),
        ):
            with self.subTest(end=end):
                for source, target in ((start, corner), (corner, middle), (middle, end), (end, finish)):
                    self.assertTrue(ground.supports_grounded_move(source, target), (source, target))

    def replay(self, scene_id, terrain, previous, mission, *, automatic):
        """Exercise an authored approach, admission, walk and return.

        Args:
            scene_id: Destination in the recorded diagnostic run.
            terrain: Local destination grid name without extension.
            previous: Predecessor represented by a short test dialogue.
            mission: Copy mission under test.
            automatic: Whether turning in the predecessor grants the mission directly.
        """
        records = [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]
        (start,) = [
            tuple(row["position"])
            for row in records
            if row["event"] == "game_scene_assigned" and row["scene"] == scene_id
        ]
        steps = [
            tuple(row["position"])
            for row in records
            if row["event"] == "game_position_saved" and row["scene"] == scene_id
        ]
        self.assertTrue(steps)
        source = Scene(
            4, ORIGIN, ground=PoleGrid((self.terrain / "yw_tongtianhu.poles").read_bytes()), require_ground_contact=True
        )
        target = Scene(
            scene_id,
            start,
            ground=PoleGrid((self.terrain / f"{terrain}.poles").read_bytes()),
            require_ground_contact=True,
            exit_to=4,
        )
        guide = {"data_id": 9030, "position": list(ORIGIN), "radius": 2}
        before = {"mission_id": previous, "npc": guide, "scene_class": 4, "action": {"complete_on_accept": True}}
        if automatic:
            before["auto_accept_next"] = mission
        route = {
            "scene_class": scene_id,
            "min_level": 238,
            "profession": 1,
            "excluded_missions": [],
            "return_position": list(ORIGIN),
        }
        follow = {
            "mission_id": mission,
            "scene_class": 4,
            "npc": None if automatic else guide,
            "turn_in_npc": guide,
            "action": {"copy_scene": route},
        }
        serve = partial(
            self.serve,
            source,
            extra_scenes=(target,),
            quest=[before, follow],
            starting_stats=fixture.LAB_STARTING_STATS,
        )
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "LakeWalker")
            self.assert_point(self.read_scene(client, role, class_id=4), ORIGIN)
            client.send(10276, integer(1, 1))
            self.replies(client)
            with closing(web.connect()) as database, database:
                execute(database, update(Stats).where(Stats.character_id == role).values(level=237))
            client.send(11257, integer(1, previous))
            self.replies(client)
            client.send(12895, integer(1, previous))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12550]))[2], 1)
            request = integer(1, mission)
            if not automatic:
                client.send(11257, request)
                self.assertEqual(self.take(client, 10482)[2], 0)
            client.send(11385, request)
            self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as database, database:
                execute(database, update(Stats).where(Stats.character_id == role).values(level=238))
            if not automatic:
                client.send(11257, request)
                self.assertEqual(self.take(client, 10482)[2], 1)
            client.send(11385, request)
            self.take(client, 11827)
            self.assert_point(self.read_scene(client, role, 238, class_id=scene_id, include_config=False), start)
            client.send(10276, integer(1, 1))
            self.replies(client)
            catalog = (162.28, 85.93, 275.04)
            rejected = (catalog, (catalog[0], 83.91, catalog[2])) if scene_id == 451 else (catalog,)
            for destination in rejected:
                self.assert_rejected_walk(client, game, role, destination)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.assert_point(self.read_scene(client, role, 238, class_id=scene_id), start)
            client.send(10276, integer(1, 1))
            self.replies(client)
            for point in steps:
                client.send(13032, fixture.position(point))
                self.replies(client)
                saved = game.role("local", role)
                self.assert_point(tuple(saved[axis] for axis in "xyz"), point)

        if scene_id == 451:
            serve = partial(serve, extra_scenes=(replace(target, spawn=catalog),))
        for expected, point in ((scene_id, steps[-1]), (4, ORIGIN)):
            with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assert_point(self.read_scene(client, role, 238, class_id=expected), point)
                client.send(10276, integer(1, 1))
                self.replies(client)
                if expected == scene_id:
                    client.send(10449)
                    destination = dict(scalar_fields(dict(self.replies(client))[10954]))
                    self.assertEqual(destination[1], 4)
                    self.assert_point([struct.unpack("<f", destination[n])[0] for n in (6, 7, 8)], ORIGIN)
                else:
                    client.send(11385, request)
                    replies = dict(self.replies(client))
                    destination = dict(scalar_fields(replies[10954]))
                    self.assertEqual(destination[1], scene_id)
                    assigned = catalog if scene_id == 451 else start
                    self.assert_point([struct.unpack("<f", destination[n])[0] for n in (6, 7, 8)], assigned)
                    client.send(10276, integer(1, 1))
                    self.replies(client)
                    if scene_id == 451:
                        self.assert_rejected_walk(client, game, role, start)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terrain", type=Path, required=True, help="Local Map directory containing the POLE files")
    parser.add_argument("--trace", type=Path, default=TRACE, help="Archived Bottom Plane walk trace")
    args = parser.parse_args()
    BottomPlaneReplay.terrain = args.terrain
    BottomPlaneReplay.trace = args.trace
    unittest.main(argv=[__file__], verbosity=2)
