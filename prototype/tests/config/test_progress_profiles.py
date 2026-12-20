"""Validate authored progression and startup data before opening a listener."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import Profiles, resolve_scenario


@pytest.mark.parametrize(
    ("key", "invalid"),
    [
        ("progression", {"1": {"exp_required": 2, "stat_increases": {"speed": 3}}}),
        ("progression", {"automatic": {"exp_required": 2, "stat_increases": {}}}),
        ("starting_stats", {"1:0": {"max_hp": True}}),
        ("title_luck_bonuses", {"71": True}),
        ("level_gate", {"unlock_time": 30}),
        ("cultivation", {"target_level": 1, "mission_id": False}),
        ("vouchers", {"TEST-A": "35"}),
        ("currency_exchange", {"rate": 25, "fee": 0, "allow_gold_ingots": 1}),
        ("tournament_lottery", {"scene_class": 1, "radius": -1, "stone_id": 41}),
        ("bigworld_chat", {"server_level": 1}),
        ("chat_energy", {"world_cost": -1}),
        ("chat_energy", {"bigworld_cost": True}),
        ("chat_energy", {"daily_amount": 2**31}),
        ("chat_energy", {"daily_min_level": "15"}),
        ("chat_energy", {"limit": 0}),
        ("chat_energy", {"per_activity_point": -1}),
    ],
)
def test_invalid_profiles(key, invalid):
    """Reject malformed input before the world checks the cross-profile constraints."""
    with pytest.raises(ValidationError):
        Profiles.model_validate({key: invalid})


def test_authored_automatic_progression(tmp_path):
    """Keep the original profession-specific transition rows usable by the world loader."""
    from pwm.config.models import Settings
    from pwm.game.global_game import AutomaticProgression

    root = Path(__file__).resolve().parents[3]
    source = root / "experiments/progression_profiles/global-17990-jd-conquest-early.json"
    original = json.loads(source.read_text(encoding="utf-8"))
    model = Settings.model_validate({"scenario": {"profiles": {"progression": original}}})
    target = tmp_path / "progression.toml"
    ConfigFiles.create(target, model)
    loaded = resolve_scenario(ConfigFiles.load([target]))["game_progression"]
    assert loaded == original
    assert AutomaticProgression.parse(loaded["automatic"]) == AutomaticProgression.parse(original["automatic"])


def test_zero_achievement_keys(tmp_path):
    """Preserve zero record and point IDs supported by the game."""
    from pwm.config.convert import convert_legacy
    from pwm.game.global_game import AutomaticProgression

    automatic = {
        "max_auto_level": 5,
        "server_level": 5,
        "levels": {"1": {"exp_required": 2, "stat_increases_by_profession": {"1": {}}}},
        "achievement_level_records": {"0": {"min_level": 1, "silver": 10, "points": 1}},
        "achievement_point_rewards": {"0": {"min_points": 1, "item_id": 25, "quantity": 1}},
    }
    expected = AutomaticProgression.parse(automatic)
    source = tmp_path / "levels.json"
    source.write_text(json.dumps({"automatic": automatic}))
    args = [
        "--state",
        "demo.db",
        "--game-port",
        "0",
        "--game-scene",
        "scene.json",
        "--game-send-mask-file",
        "mask.bin",
        "--game-progression",
        str(source),
    ]
    files = convert_legacy(tmp_path / "game.toml", args, inline=["progression"])
    loaded = resolve_scenario(files)["game_progression"]
    assert AutomaticProgression.parse(loaded["automatic"]) == expected


def test_progression_edit_and_required_null(tmp_path):
    """Keep numeric map keys, inline comments and a required explicit null intact."""
    source = tmp_path / "levels.toml"
    original = """[scenario.profiles.progression.1]
exp_required = 20 # first
stat_increases = {max_hp = 5}
[scenario.profiles.level_gate]
max_auto_level = 1
server_level = 3
season_prepare_start_level = 2
unlock_time = 80
required_mission = {json_null = true}
"""
    source.write_text(original)
    files = ConfigFiles.load([source])
    files.model.scenario.profiles.progression["1"].exp_required = 30
    files.save()
    assert source.read_text() == original.replace("20", "30")
    options = resolve_scenario(ConfigFiles.load([source]))
    assert options["game_level_gate"]["required_mission"] is None
    assert options["game_progression"] == {"1": {"exp_required": 30, "stat_increases": {"max_hp": 5}}}


def test_chat_energy_profile_defaults(tmp_path):
    """Keep the six default economy values explicit for an empty profile."""
    from pwm.config.progress import ChatEnergy

    expected = {
        "world_cost": 10,
        "bigworld_cost": 20,
        "daily_amount": 100,
        "daily_min_level": 15,
        "limit": 5000,
        "per_activity_point": 1,
    }
    assert ChatEnergy().model_dump() == expected
    assert Profiles.model_validate({"chat_energy": {}}).chat_energy.model_dump() == expected
    profile = tmp_path / "energy.toml"
    profile.write_text("[scenario.profiles.chat_energy]\n", encoding="utf-8")
    assert resolve_scenario(ConfigFiles.load([profile]))["game_chat_energy"] == expected
