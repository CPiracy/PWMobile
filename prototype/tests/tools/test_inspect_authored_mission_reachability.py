"""Check authored reachability against disconnected and supported synthetic terrain."""

import json
from math import dist
from struct import pack

import inspect_authored_mission_reachability as tool
import pytest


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
    else:
        assert "endpoint" not in result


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
