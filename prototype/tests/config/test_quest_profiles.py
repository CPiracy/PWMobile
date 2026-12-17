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
