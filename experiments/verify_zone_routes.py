"""Check independent zone assignments against locally supplied terrain and entry hints."""

import argparse
import csv
import json
import sys
import unittest
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

from protocol.examples import example_body
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import add_items, item_message, load_bag
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer, scalar_fields
from zone_route_matrix import LAYERS, REPLAY_ROUTES, abyssal_examples

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prototype/tests/game"))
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
    abyssal_events: Path | None = None

    def route_inputs(self, classes):
        """Read the selected class hints and require a complete local survey."""
        city = Scene(11, (206.42, 323.463, 201.0), require_ground_contact=True,
                     ground=PoleGrid((self.terrain / "Zc_jianxiancheng.poles").read_bytes()))
        with self.catalog.open(encoding="utf-8-sig") as stream:
            entries = {row["scene_id"]: row["navigation"]["entry_xyz"] for row in map(json.loads, stream)
                       if row["scene_id"] in classes}
        self.assertEqual(set(entries), set(classes))
        return city, entries

    def test_recorded_structure_approaches(self):
        """Replay accepted steps and corrections against the local terrain.

        A correction must keep the last accepted position as the start of
        the next attempt, even if the player repeats the same blocked step.
        """
        captures = Path(__file__).resolve().parents[1] / "research/screenshots"
        for scene, terrain, trace, steps, corrections in (
            (698, "fb_huanggujindi", "structure-1216/route.ndjson", 239, 18),
            (698, "fb_huanggujindi", "structure-698-1216/route698.ndjson", 290, 0),
            (3505, "fb_hongmengjing", "structure-3505-1216/route3505.ndjson", 95, 0),
        ):
            with self.subTest(scene=scene):
                grid = PoleGrid((self.terrain / f"{terrain}.poles").read_bytes())
                records = list(map(json.loads, (captures / trace).read_text(encoding="utf-8").splitlines()))
                self.assertEqual({scene}, {record["scene"] for record in records})
                self.assertEqual(records[0]["event"], "game_scene_assigned")
                current = records[0]["position"]
                self.assertTrue(grid.on_surface(current))
                accepted = rejected = 0
                for record in records[1:]:
                    target = record["position"]
                    if record["event"] == "game_position_rejected":
                        self.assertEqual(record["corrected_to"], current)
                        self.assertFalse(grid.supports_grounded_move(current, target), record)
                        rejected += 1
                    else:
                        self.assertEqual(record["event"], "game_position_saved")
                        self.assertTrue(grid.supports_grounded_move(current, target), record)
                        self.assertTrue(grid.on_surface(target), record)
                        current = target
                        accepted += 1
                self.assertEqual((accepted, rejected), (steps, corrections))

    def test_return_after_zone_walk(self):
        """Check each environment, walk, reconnect, leave and reconnect outside."""
        grid = PoleGrid((self.terrain / "fb_anyingkuangchao.poles").read_bytes())
        city, entries = self.route_inputs(range(3551, 3558))
        for environment, scene_id in enumerate(sorted(entries), 230):
            with self.subTest(scene=scene_id):
                x, hint, z = entries[scene_id]
                y = min(grid.surfaces_at(x, z), key=lambda height: abs(height - hint))
                zone = Scene(scene_id, (x, y, z), ground=grid, require_ground_contact=True,
                             environment_id=environment, exit_to=city.class_id, exit_position=(121.64, 299.48, 72.14),
                             instance=37, copy_deadline=1100,
                             solo_floor={"layer": 1, "region": scene_id - 3550, "season_id": 10, "season_start": 1000})
                self.database = self.directory / f"zone-{scene_id}.sqlite3"
                self.replay(zone, city)

    def test_same_position_keeps_distinct_environments_along_a_route(self):
        """Trace a synthetic branch with coincident entries, then restore the selected room."""
        grid = PoleGrid((self.terrain / "fb_anyingkuangchao.poles").read_bytes())
        city, entries = self.route_inputs(range(3551, 3558))
        self.assertEqual(entries[3551], entries[3557])
        layers = LAYERS
        zones = {}
        targets = []
        for layer, classes in enumerate(layers, 1):
            for key in classes:
                x, hint, z = entries[key]
                y = min(grid.surfaces_at(x, z), key=lambda h: abs(h - hint))
                point = (x, y, z)
                floor = {"layer": layer, "region": key - 3550}
                actors = ()
                if layer < len(layers):
                    floor["boss_id"] = 7001
                    floor["doors"] = [{"scene_class": dest, "object_id": obj, "data_id": obj + 100,
                                       "position": point} for obj, dest in enumerate(layers[layer], 901)]
                    actors = (SceneNpc(7001, 702, point, 1, 2),)
                    targets.append({"scene_class": key, "server_id": 7001, "hp": 1})
                zones[key] = Scene(key, point, ground=grid, require_ground_contact=True, npcs=actors,
                                   instance=37, environment_id=230 + key - 3551, exit_to=city.class_id,
                                   exit_position=(121.64, 299.48, 72.14), copy_deadline=1100, solo_floor=floor)
        combat = {"attacks": [{"profession": 1, "skill_id": 7002, "min_level": 1, "damage": 1,
                               "radius": 3, "cooldown_ms": 1000}], "targets": targets}

        for route in REPLAY_ROUTES:
            with self.subTest(route=route):
                self.database = self.directory / f"branch-{route[0]}-{route[1]}-{route[2]}.sqlite3"
                self.replay_branch(city, zones, layers, route, combat)

    def replay_branch(self, city, zones, layers, route, combat):
        """Check both the saved layer and environment after every choice and the final restart."""
        def serve():
            return self.serve(zones[3551], extra_scenes=(city, *list(zones.values())[1:]), combat=combat,
                              game_factory=partial(GlobalGameServer, scene_players=True),
                              starting_stats=fixture.LAB_STARTING_STATS)

        def acknowledge(client, key, layer):
            client.send(10276, integer(1, 1))
            packets = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(packets[12908])), {1: zones[key].environment_id})
            progress = dict(scalar_fields(packets[10044]))[2]
            self.assertEqual(dict(scalar_fields(progress)), {1: layer, 3: key - 3550})
            self.assertNotIn(10358, packets)

        with serve() as (web, game), patch("pwm.game.global_game.time_ns", side_effect=lambda: web.clock() * 10**9):
            web.clock = lambda: 1000
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "RouteVisitor")
                self.read_scene(client, role, class_id=3551)
                acknowledge(client, 3551, 1)
                for layer, key in enumerate(route, 2):
                    client.send(12890, integer(1, 7002) + integer(2, 7001))
                    choices = dict(self.replies(client))[10358]
                    self.assertEqual([dict(scalar_fields(body))[1] for _, body in scalar_fields(choices)],
                                     [k - 3550 for k in layers[layer - 1]])
                    choice = "first_door" if key == layers[layer - 1][0] else "second_door_packed"
                    client.send(12933, example_body(12933, choice))
                    frames = self.replies(client)
                    order = [code for code, _ in frames if code in (10167, 10954, 12908)]
                    self.assertEqual(order, [10167, 10954])
                    self.assertEqual(dict(scalar_fields(dict(frames)[10954]))[1], key)
                    acknowledge(client, key, layer)
                    saved = game.role("local", role)
                    self.assertEqual((saved["scene_class"], saved["scene_instance"]), (key, 37))
                    for axis, value in zip("xyz", zones[key].spawn, strict=True):
                        self.assertAlmostEqual(saved[axis], value, delta=0.0001)
                    web.clock = lambda tick=1000 + layer: tick
        with serve() as (web, game):
            web.clock = lambda: 1010
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=route[-1])
                acknowledge(client, route[-1], 4)
                client.send(10449)
                frames = dict(self.replies(client))
                self.assertIn(10167, frames)
                self.assertEqual(dict(scalar_fields(frames[10954]))[1], city.class_id)
                client.send(10276, integer(1, 1))
                self.assertNotIn(12908, dict(self.replies(client)))

    def test_return_from_each_abyssal_layer(self):
        """Check each surface independently without choosing the official entry layer."""
        grid = PoleGrid((self.terrain / "fb_hongmengjing.poles").read_bytes())
        events = {3501: 2, 3502: 1707, 3503: 601, 3504: 606, 3505: 603, 3506: 604}
        if self.abyssal_events:
            with self.abyssal_events.open(encoding="utf-8-sig", newline="") as stream:
                events = abyssal_examples(csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE), events)
        city, entries = self.route_inputs(events)
        rooms = {}
        for scene_id, (x, _, z) in sorted(entries.items()):
            layers = grid.surfaces_at(x, z)
            self.assertEqual(len(layers), 2 if scene_id in (3501, 3502) else 1)
            rooms[scene_id] = [
                Scene(scene_id, (x, y, z), ground=grid, require_ground_contact=True,
                      exit_to=city.class_id, exit_position=(121.64, 299.48, 72.14),
                      abyssal_start=True, copy_deadline=1100, abyssal_ticket_item=2111,
                      abyssal_event_id=events[scene_id])
                for y in layers
            ]
        self.assertEqual(rooms.keys(), events.keys())
        for scene_id, variants in rooms.items():
            others = tuple(layers[0] for key, layers in rooms.items() if key != scene_id)
            selected = replace(city, abyssal_start_scene=scene_id)
            for zone in variants:
                with self.subTest(scene=scene_id, layer=zone.spawn[1]):
                    self.database = self.directory / f"zone-{scene_id}-{zone.spawn[1]}.sqlite3"
                    self.replay(zone, selected, others)

    def replay(self, zone, city, others=()):
        """Walk and restore the specified diagnostic layer before returning to the city.

        Args:
            zone: Assigned room with a ground grid and environment.
            city: Registered return destination.
            others: Concurrently available rooms that should remain unused.
        """
        point = zone.spawn
        role = None
        level = 99 if zone.abyssal_start else 119
        key = zone.abyssal_ticket_item
        bag = {"slots": 2, "items": {str(key): {"max_stack": 10, "bound": True}}} if key else None
        config = {587: 0, 1911: 1, 1912: key} if key else None
        for expected in (zone, zone, city):
            with self.serve(
                city, extra_scenes=(*others, zone), starting_stats=fixture.LAB_STARTING_STATS, bag=bag,
            ) as (web, game):
                web.clock = lambda: 1000
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    fresh = role is None
                    if fresh:
                        role = self.create(client, "ZoneVisitor")
                        self.read_scene(client, role, class_id=city.class_id, config=config)
                        with closing(web.connect()) as db, db:
                            db.execute("UPDATE global_role_stats SET level=? WHERE character_id=?", (level, role))
                            if key:
                                add_items(db, role, game.bag, key, 1)
                        client.send(10276, integer(1, 1))
                        city_packets = dict(self.replies(client))
                        if zone.abyssal_start:
                            client.send(12052, example_body(12052, "first_layer"))
                            if key:
                                self.assertEqual(self.take_body(client, 10408), item_message(0, None))
                        else:
                            self.assertEqual(city_packets[10044], example_body(10044, "fresh_season"))
                            client.send(12933, example_body(12933, "challenge"))
                    else:
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                    saved = self.read_scene(
                        client, role, level, class_id=expected.class_id, include_config=not fresh, config=config,
                    )
                    self.assertEqual(game.role("local", role)["scene_instance"], expected.instance)
                    if key:
                        with closing(web.connect()) as db:
                            self.assertEqual(load_bag(db, role), {})
                    for value, reference in zip(saved, point, strict=True):
                        self.assertAlmostEqual(value, reference, delta=0.0001)
                    client.send(10276, integer(1, 1))
                    packets = dict(self.replies(client))
                    if zone.abyssal_event_id is not None:
                        fields = dict(scalar_fields(packets[10606]))
                        self.assertEqual(fields[2], int(expected is zone))
                        self.assertEqual(dict(scalar_fields(fields[4])), {1: 1, 2: zone.abyssal_event_id})
                    if expected is city:
                        self.assertNotIn(12908, packets)
                        if zone.abyssal_event_id is not None:
                            client.send(12052, example_body(12052, "first_layer"))
                            repeat = dict(self.replies(client))
                            self.assertNotIn(10408, repeat)
                            arrival = dict(scalar_fields(repeat[10954]))
                            self.assertEqual((arrival[1], arrival[2]), (zone.class_id, zone.instance))
                            client.send(10276, integer(1, 1))
                            sync = dict(scalar_fields(dict(self.replies(client))[10606]))
                            self.assertEqual(sync[2], 1)
                            self.assertEqual(dict(scalar_fields(sync[4])), {1: 1, 2: zone.abyssal_event_id})
                            row = game.role("local", role)
                            for axis, value in zip("xyz", zone.spawn, strict=True):
                                self.assertAlmostEqual(row[axis], value, delta=0.0001)
                            with closing(web.connect()) as db:
                                self.assertEqual(load_bag(db, role), {})
                        continue
                    if zone.solo_floor:
                        floor = dict(scalar_fields(packets[10044]))
                        self.assertEqual(dict(scalar_fields(floor[2])), {1: 1, 3: zone.class_id - 3550})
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
    parser.add_argument("--abyssal-events", type=Path, help="Local ForeignLandEvent_JD.txt for event selection")
    args = parser.parse_args()
    ZoneReplay.abyssal_events = args.abyssal_events
    ZoneReplay.terrain = args.terrain
    ZoneReplay.catalog = args.catalog
    unittest.main(argv=[__file__], verbosity=2)
