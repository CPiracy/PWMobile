"""Check authored reachability against disconnected and supported synthetic terrain."""

import json
from itertools import pairwise
from math import dist, sqrt
from struct import pack

import inspect_authored_mission_reachability as tool
import pytest
from acceptance_navigation import route_to

from pwm.game.global_game import Scene
from pwm.game.global_missions import MissionArea
from pwm.game.navigation import PoleGrid, wire_height


def authored_scenario(tmp_path, terrain):
    """Write an independent quest and optionally a checked artificial walking grid.

    Args:
        tmp_path: Temporary scenario directory.
        terrain: Flat floor, disconnected gap, steep obstacle or no grid.

    Returns:
        Path of the authored scenario.
    """
    source = tmp_path / "scenario.toml"
    scene = "[scenario.profiles.scene]\nclass_id = 11\nspawn = [0.25, 1, 0.25]\n"
    if terrain is not None:
        floor = pack("<IBBHH", 0, 1, 0, 100, 50)
        gap = pack("<IBB", 0, 0, 0)
        steep = pack("<IBBHH", 0, 1, 0, 400, 350)
        obstacle = {"flat": floor, "gap": gap, "steep": steep}[terrain]
        header = pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 0.5, 10, 5, 1)
        (tmp_path / "terrain.bin").write_bytes(header + floor + obstacle + floor * 3)
        scene += 'ground_poles = "terrain.bin"\nrequire_ground_contact = true\n'
    source.write_text(
        scene + "[[scenario.profiles.quest]]\n"
        "scene_class = 11\nmission_id = 7101\n"
        "npc = {data_id = 1, position = [0.25,1,0.25], radius = 0.5}\n"
        "action = {position = [2.25,1,0.25], radius = 0.5}\n"
    )
    return source


@pytest.mark.parametrize(
    ("terrain", "start", "expected"),
    [
        ("flat", (0.25, 1, 0.25), "route_found"),
        ("flat", (1.26, 1, 0.25), "route_found"),
        ("flat", (2.25, 1, 0.25), "route_found"),
        ("flat", (2.1, 1, 0.25), "route_found"),
        ("gap", (0.25, 1, 0.25), "not_found_within_search"),
        ("steep", (0.25, 1, 0.25), "not_found_within_search"),
        ("flat", (0.25, 9, 0.25), "invalid_start"),
        ("flat", (-1, 1, 0.25), "invalid_start"),
        (None, (0.25, 1, 0.25), "unchecked_terrain"),
    ],
)
def test_authored_reachability(tmp_path, capsys, terrain, start, expected):
    """Keep route evidence distinct from contact, admission and an unsupported start.

    Args:
        tmp_path: Temporary scenario and synthetic map directory.
        capsys: Capture the diagnostic CLI output.
        terrain: Configured terrain variant.
        start: Explicit initial coordinate.
        expected: Diagnostic search result.
    """
    source = authored_scenario(tmp_path, terrain)
    tool.main(["--scenario", str(source), "--mission-id", "7101", "--start", *map(str, start)])
    result = json.loads(capsys.readouterr().out)
    assert result == tool.inspect_reachability(source, 7101, start)
    assert result["status"] == expected
    assert result["objective_admission"] == "unverified"
    assert result["radius"] == 0.5
    assert result["start"] == list(start)
    assert result["search_limit"] == 150_000
    if expected == "route_found":
        assert dist(result["target"], result["endpoint"]) < result["radius"]
        assert (result["steps"] == 0) is (start == tuple(result["endpoint"]))
        assert result["endpoint_distance"] == pytest.approx(dist(result["target"], result["endpoint"]))
        assert result["path_length"] == pytest.approx(dist(start, result["endpoint"]))
    else:
        assert {"endpoint", "endpoint_distance", "path_length"}.isdisjoint(result)


def test_path_length_includes_detour_around_a_gap(tmp_path):
    """Measure checked steps around a missing floor cell on a wider map.

    Args:
        tmp_path: Synthetic scenario and terrain directory.
    """
    source = authored_scenario(tmp_path, "flat")
    floor = pack("<IBBHH", 0, 1, 0, 100, 50)
    gap = pack("<IBB", 0, 0, 0)
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 1.5, 10, 5, 3)
    (tmp_path / "terrain.bin").write_bytes(header + floor * 3 + gap + floor * 11)
    start = (0.25, 1, 0.25)
    result = tool.inspect_reachability(source, 7101, start)
    assert result["status"] == "route_found"
    assert result["path_length"] > dist(start, result["endpoint"])


def test_route_checks_objective_at_serialized_precision(tmp_path, capsys):
    """Reach the exact authored radius after rounding a non-integral floor.

    Args:
        tmp_path: Synthetic grid and authored objective directory.
        capsys: Capture the diagnostic CLI output.
    """
    cell = pack("<IBBHH", 0, 1, 0, 251, 200)
    terrain = pack("<4sI4fii", b"POLE", 2, 0.25, 2, 0.25, 10, 8, 1) + cell * 8
    (tmp_path / "terrain.bin").write_bytes(terrain)
    start = tuple(map(wire_height, (0.99, 2.51, 0.125)))
    center = (1.125, 2.51, 0.125)
    target = (center[0] + sqrt(0.5**2 - 0.1**2) - 1e-10, 2.61, 0.125)
    area = MissionArea(target, 0.5)
    scene = Scene(11, start, ground=PoleGrid(terrain), require_ground_contact=True)
    assert scene.reaches_objective(center, area, inclusive=False)
    assert not scene.reaches_objective(tuple(map(wire_height, center)), area, inclusive=False)
    route = route_to(scene, start, area)

    source = tmp_path / "scenario.toml"
    source.write_text(
        "[scenario.profiles.scene]\nclass_id = 11\nspawn = [0.875, 2.51, 0.125]\n"
        'ground_poles = "terrain.bin"\nrequire_ground_contact = true\n'
        "[[scenario.profiles.quest]]\nscene_class = 11\nmission_id = 7101\n"
        "npc = {data_id = 1, position = [0.875, 2.51, 0.125], radius = 0.5}\n"
        f"action = {{position = {list(target)}, radius = 0.5}}\n"
    )
    tool.main(["--scenario", str(source), "--mission-id", "7101", "--start", *map(str, start)])
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "route_found"
    assert result["radius"] == 0.5
    assert result["objective_admission"] == "unverified"
    assert result["endpoint"] == list(route[-1])
    assert result["endpoint_distance"] == pytest.approx(dist(route[-1], target))
    assert result["path_length"] == pytest.approx(sum(dist(a, b) for a, b in pairwise([start, *route])))
    previous = start
    for point in route:
        received = tuple(map(wire_height, point))
        assert scene.accepts_move(previous, received)
        previous = received
    assert scene.reaches_objective(previous, area, inclusive=False)
    assert all(point == tuple(map(wire_height, point)) for point in route)


def test_nonfinite_start_is_an_error(tmp_path):
    """Reject nonfinite input rather than attempting a terrain search.

    Args:
        tmp_path: Temporary scenario directory.
    """
    source = authored_scenario(tmp_path, "flat")
    with pytest.raises(ValueError, match="Invalid start position"):
        tool.inspect_reachability(source, 7101, (float("nan"), 1, 0.25))


def test_split_authored_scenario_resolves_the_terrain_owner(tmp_path, capsys):
    """Merge separate scene and quest documents while resolving terrain beside its owner.

    Args:
        tmp_path: Temporary directory for independently located documents.
        capsys: Capture the diagnostic CLI output.
    """
    scene_dir = tmp_path / "scenes"
    quest_dir = tmp_path / "quests"
    scene_dir.mkdir()
    quest_dir.mkdir()
    scene_source = authored_scenario(scene_dir, "flat")
    scene_text, header, quest_text = scene_source.read_text().partition("[[scenario.profiles.quest]]")
    scene_source.write_text(scene_text)
    quest_source = quest_dir / "missions.toml"
    quest_source.write_text(header + quest_text)
    tool.main(
        [
            "--scenario",
            str(scene_source),
            "--scenario",
            str(quest_source),
            "--mission-id",
            "7101",
            "--start",
            "0.25",
            "1",
            "0.25",
        ]
    )
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "route_found"
    assert result["radius"] == 0.5
    assert result["scene_class"] == 11
    assert dist(result["target"], result["endpoint"]) < result["radius"]
