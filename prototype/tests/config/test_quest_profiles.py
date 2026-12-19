"""Preserve authored missions and typed event sequences across migration."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pwm.config.convert import convert_legacy
from pwm.config.scenario import Profiles, resolve_scenario
from pwm.game.global_missions import parse_mission, parse_missions


@pytest.mark.parametrize(
    "action",
    [
        {"complete_on_accept": 1},
        {"loot": {"npc_data_id": 88, "count": 2, "per_defeat": False}},
        {"position": [1, 2], "radius": 4},
        {"countdown_seconds": "4"},
        {
            "copy_scene": {
                "scene_class": 13,
                "min_level": 5,
                "profession": 1,
                "excluded_missions": [],
                "events": [{"trigger": [1]}],
            }
        },
    ],
)
def test_invalid_objectives(action):
    """Reject malformed nested values and incomplete event triggers."""
    with pytest.raises(ValidationError):
        Profiles(quest={"scene_class": 11, "mission_id": 3, "npc": {"json_null": True}, "action": action})


@pytest.mark.parametrize(
    "source",
    sorted((Path(__file__).resolve().parents[3] / "experiments/mission_profiles").glob("*.json")),
    ids=lambda path: path.name,
)
def test_authored_missions(tmp_path, source):
    """Compare every authored mission file with the same game loader after migration."""
    original = json.loads(source.read_text(encoding="utf-8"))
    options = [
        "--state",
        "test.db",
        "--game-port",
        "0",
        "--game-scene",
        "main.json",
        "--game-send-mask-file",
        "mask.bin",
        "--game-quest",
        str(source),
    ]
    files = convert_legacy(tmp_path / "mission.toml", options, inline=["quest"])
    loaded = resolve_scenario(files)["game_quest"]
    assert loaded == original
    if isinstance(original, dict) and original.get("prerequisite_id") in (5604, 5605):
        assert parse_mission(loaded, None) == parse_mission(original, None)
        for profile in (original, loaded):
            with pytest.raises(ValueError, match="earlier mission"):
                parse_missions(profile)
    else:
        assert parse_missions(loaded) == parse_missions(original)


@pytest.mark.parametrize("profession", range(15))
def test_starting_mission_profile_profession(profession):
    """Preserve every nonnegative profession in an authored starter."""
    profile = {
        "mission_id": 1,
        "scene_class": 1,
        "npc": {"json_null": True},
        "action": {"complete_on_accept": True},
        "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 1},
        "start_professions": [profession],
    }
    assert Profiles(quest=profile).quest.start_professions == [profession]


@pytest.mark.parametrize("profession", range(15))
def test_starting_mission_selection(profession):
    """Select a starter for its configured profession, including zero."""
    from types import SimpleNamespace

    from pwm.game.global_game import GlobalGameServer

    profile = {
        "mission_id": 1,
        "scene_class": 1,
        "npc": None,
        "action": {"complete_on_accept": True},
        "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 1},
        "start_professions": [profession],
    }
    missions = parse_missions(profile)
    server = SimpleNamespace(missions=missions)
    assert GlobalGameServer.starting_missions(server, profession) == (missions[1],)
    assert GlobalGameServer.starting_missions(server, (profession + 1) % 15) == ()


@pytest.mark.parametrize("profession", [-1, 2**31, True, "0"])
def test_starting_missions_reject_invalid_profession(profession):
    """Keep the typed and runtime bounds strict when admitting zero."""
    profile = {
        "mission_id": 1,
        "scene_class": 1,
        "npc": {"json_null": True},
        "action": {"complete_on_accept": True},
        "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 1},
        "start_professions": [profession],
    }
    with pytest.raises(ValidationError):
        Profiles(quest=profile)
    with pytest.raises(ValueError):
        parse_missions(dict(profile, npc=None))
