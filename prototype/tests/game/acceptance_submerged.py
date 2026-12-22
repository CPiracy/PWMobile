"""Exercise mounted water movement independently of a quest's admission and reward rules."""

import math
import os
from pathlib import Path

import test_global_game as fixture
from acceptance_navigation import route_to
from loopback_client import integer, position
from prepare_mounted_copy_scene import Layout, copy_scene_profile

from pwm.config.base import read_json_profile
from pwm.config.mission_catalog import read_mission_contacts
from pwm.game.global_game import Scene, parse_scene
from pwm.game.global_missions import MissionArea


def test_submerged_round_trip(tmp_path):
    """Restart at a submerged target and again after walking back to the entrance.

    Only navigation is under test. The dry entrance is the starting position
    in a disposable world. No quest state or rewards are injected.

    Args:
        tmp_path: Isolated directory for the world and character database.
    """
    root = Path(os.environ["PWM_WATER_CDN_ROOT"])
    layout = Layout.model_validate(read_json_profile(Path(os.environ["PWM_WATER_LAYOUT"])))
    mission = int(os.environ["PWM_WATER_MISSION"])
    row = read_mission_contacts(root, {mission})[mission]
    assert int(row["TarNpcSceneID0"]) == layout.class_id
    target = tuple(float(row[f"TarPos{axis}0"]) for axis in "XYZ")
    profile = copy_scene_profile(root, layout)
    scene = parse_scene(profile)
    assert scene.allow_pole_swim
    assert scene.ground.on_surface(scene.spawn) and not scene.ground.in_water(scene.spawn)
    assert scene.ground.in_water(target) and not scene.ground.on_surface(target)
    assert not parse_scene(profile | {"allow_pole_swim": False}).accepts_entry_position(target, scene.ground_profile)
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "submerged.sqlite3"
    source = Scene(layout.source_scene, (0, 0, 0))
    expected = scene.spawn
    counts = []
    for index, destination in enumerate((target, scene.spawn, None)):
        with case.serve(parse_scene(profile), extra_scenes=(source,)) as (web, game):
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                if index == 0:
                    role = case.create(client, "WaterRoute")
                else:
                    client.send(11271, integer(1, role))
                    assert case.take(client, 12354)[1] == 0
                actual = case.read_scene(client, role, class_id=scene.class_id)
                assert math.dist(actual, expected) < 0.0001
                client.send(10276, integer(1, 1))
                if destination is None:
                    break
                route = route_to(scene, actual, MissionArea(destination, 0.05))
                assert route
                for point in route:
                    client.send(13032, position(point))
                    client.send(1)
                    case.take(client, 2)
                    saved = game.role("local", role)
                    expected = tuple(saved[axis] for axis in "xyz")
                    assert math.dist(expected, point) < 0.0001
                counts.append(len(route))
                assert math.dist(expected, destination) <= 0.05
                if index == 0:
                    assert scene.ground.in_water(expected)
    print(f"Checked scene {scene.class_id} with {counts} movement steps and two restarts")
