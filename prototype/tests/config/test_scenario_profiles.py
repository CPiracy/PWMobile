"""Verify migration against the complete set of authored profile inputs."""

import json
from pathlib import Path

import pytest
from skills_examples import SKILLS
from trade_examples import TRADE, mission_trade_example

from pwm.config.acceptance import acceptance_gaps
from pwm.config.convert import convert_legacy
from pwm.config.documents import ConfigFiles
from pwm.config.mission_trade_cycle import TradeCycle
from pwm.config.scenario import Profiles, argument_name, resolve_scenario
from pwm.config.world import game_options, parse_options, world_options
from pwm.game.global_game import Scene


@pytest.mark.parametrize("minimum", [1, 25])
def test_recurring_quest_admission_reports_a_level_beyond_the_world(minimum):
    """Keep a structurally loaded rotation separate from fresh-role admission."""
    options = mission_trade_example()
    options["activity"]["minimum_level"] = minimum
    cycle = TradeCycle.model_validate(options)
    scene = Scene(11, (0, 0, 0), start_professions=(1,))

    gaps = acceptance_gaps(scene, {"mission_trade": cycle})

    expected = f"Recurring mission family 1 requires level {minimum} but configured progression reaches only level 1"
    assert (expected in gaps) is (minimum > 1)


def test_all_inline_profiles_match_original_loader(tmp_path, monkeypatch):
    """Compare loader outputs for all profile options at once, before game validation.

    Args:
        tmp_path: Disposable launch tree.
        monkeypatch: Replace the external client table reader with an identity function.
    """
    from pwm.game import global_item_data

    monkeypatch.setattr(global_item_data, "backpack_from_tables", lambda path, bag, **kwargs: bag)
    mask = tmp_path / "test.bin"
    mask.write_bytes(b"synthetic")
    flags = [
        "--state",
        str(tmp_path / "test.db"),
        "--game-port",
        "0",
        "--game-send-mask-file",
        str(mask),
        "--game-bag-data",
        str(tmp_path / "tables"),
        "--game-fate-presets",
    ]
    examples = {
        "bag": {"slots": 2, "items": {"9": {"bound": False}}},
        "combat": {
            "attacks": [{"skill_id": 9, "min_level": 1, "damage": 5, "cooldown_ms": 100, "profession": 0, "radius": 4}],
            "targets": [{"scene_class": 11, "server_id": 7, "hp": 8}],
        },
        **SKILLS,
        **TRADE,
        "mission_trade": mission_trade_example(),
        "progression": {"1": {"exp_required": 2, "stat_increases": {"strength": 1}}},
        "level_gate": {
            "max_auto_level": 1,
            "server_level": 2,
            "season_prepare_start_level": 2,
            "unlock_time": 10,
            "required_mission": None,
        },
        "starting_stats": {
            "1:0": {"max_hp": 30, "max_mp": 10, "strength": 4, "dexterity": 3, "vitality": 2, "magic": 1}
        },
        "title_luck_bonuses": {"71": 8},
        "cultivation": {"target_level": 2, "mission_id": 1},
        "vouchers": {"TEST-A": 35},
        "currency_exchange": {"rate": 25, "fee": 0, "allow_gold_ingots": True},
        "tournament_lottery": {"scene_class": 11, "radius": 4.5, "stone_id": 9},
        "bigworld_chat": {"server_level": 2, "minimum_server_level": 1, "minimum_role_level": 1, "cooldown_seconds": 5},
        "chat_energy": {"world_cost": 0, "bigworld_cost": 0},
        "scene": {"class_id": 11, "spawn": [1, 2, 3]},
        "extra_scene": {"class_id": 12, "spawn": [1, 2, 3]},
        "home_scene": {"class_id": 13, "spawn": [1, 2, 3]},
        "partnership_appointment": {"starts_at": 1, "ends_at": 2},
        "round_seasons": [{"starts_at": 1, "ends_at": 3}],
        "story_timing": {"command": "wait", "duration_seconds": 2},
        "class_training": {
            "skills": [
                {
                    "class_id": 45,
                    "profession": 1,
                    "variants": [45],
                    "ranks": [{"silver": 4, "spirit": 3, "minimum_level": 5, "known_count": 0, "known_rank": 0}],
                }
            ]
        },
        "practice": [{"node_id": 15, "min_level": 5, "silver_cost": 2}],
        "quest": [
            {
                "mission_id": 1,
                "scene_class": 11,
                "npc": None,
                "prerequisite_id": None,
                "turn_in_npc": {"data_id": 29, "position": [1, 2, 3], "radius": 4},
                "action": {"complete_on_accept": True},
            }
        ],
        "mail": [{"guid": 123, "role_id": 1, "writer": "Mentor", "content": "Welcome", "sent_at": 1}],
        "airbus": [
            {
                "line_id": 0,
                "scene_class": 11,
                "position": [1, 2, 3],
                "radius": 4,
                "create_mission": None,
                "remove_mission": None,
                "unlock_missions": [1],
            }
        ],
    }
    assert examples.keys() == Profiles.model_fields.keys()
    for key in Profiles.model_fields:
        profile = tmp_path / f"{key}.json"
        profile.write_text(json.dumps(examples[key]), encoding="utf-8")
        flags.extend(["--" + argument_name(key).replace("_", "-"), str(profile)])
    output = tmp_path / "all.toml"
    files = convert_legacy(output, flags, inline=Profiles.model_fields)
    assert files.model.scenario.profiles.model_dump(exclude_none=True).keys() == examples.keys()
    options = dict(api_port=8060, game_port=0, allow_registration=False, require_game=False)
    _, original = parse_options(flags, database=None, **options)
    _, converted = parse_options([], database=":memory:", scenario=resolve_scenario(files), **options)
    assert world_options(original) == world_options(converted)
    assert game_options(original) == game_options(converted)


def test_relay_directory_remains_relative_to_original_working_directory(tmp_path, monkeypatch):
    """Rebase an inline chat directory from the original launch directory.

    Args:
        tmp_path: Original working directory.
        monkeypatch: Change directory temporarily.
    """
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "json"
    source.mkdir()
    target = tmp_path / "converted"
    target.mkdir()
    profile = source / "chat.json"
    profile.write_text(
        json.dumps(
            {
                "server_level": 2,
                "minimum_server_level": 1,
                "minimum_role_level": 1,
                "cooldown_seconds": 5,
                "worlds": [{"id": 1, "name": "First"}, {"id": 2, "name": "Second"}],
                "relay_directory": "peers",
                "relay_peers": [2],
            }
        )
    )
    flags = [
        "--state",
        "test.db",
        "--game-port",
        "0",
        "--game-scene",
        "main.json",
        "--game-send-mask-file",
        "mask.bin",
        "--game-bigworld-chat",
        str(profile),
    ]
    output = target / "settings.toml"
    convert_legacy(output, flags, inline=["bigworld_chat"])
    loaded = ConfigFiles.load([output.relative_to(tmp_path)])
    monkeypatch.chdir(source)
    values = resolve_scenario(ConfigFiles.load([output]))
    assert resolve_scenario(loaded) == values
    assert values["game_bigworld_chat"]["relay_peers"] == [2]
    assert Path(values["game_bigworld_chat"]["relay_directory"]) == tmp_path / "peers"


@pytest.mark.parametrize("inline", [False, True])
def test_chat_energy_is_optional_and_resolves_defaults(tmp_path, inline):
    """Keep default startup independent of the profile and match JSON with TOML."""
    scene = tmp_path / "scene.json"
    scene.write_text('{"class_id": 11, "spawn": [1, 2, 3]}', encoding="utf-8")
    mask = tmp_path / "mask.bin"
    mask.write_bytes(b"synthetic")
    profile = tmp_path / "energy.json"
    profile.write_text('{"world_cost": 0, "bigworld_cost": 0, "limit": 600}', encoding="utf-8")
    flags = ["--state", "test.db", "--game-scene", str(scene), "--game-send-mask-file", str(mask), "--game-port", "0"]
    settings = dict(api_port=8060, game_port=0, allow_registration=False, require_game=False)
    _, args = parse_options(flags, database=None, **settings)
    assert "chat_energy" not in game_options(args)[1]

    flags += ["--game-chat-energy", str(profile)]
    expected = {
        "world_cost": 0,
        "bigworld_cost": 0,
        "daily_amount": 100,
        "daily_min_level": 15,
        "limit": 600,
        "per_activity_point": 1,
    }
    _, args = parse_options(flags, database=None, **settings)
    assert game_options(args)[1]["chat_energy"] == expected
    files = convert_legacy(tmp_path / "world.toml", flags, inline=["chat_energy"] if inline else [])
    _, args = parse_options([], database="test.db", scenario=resolve_scenario(files), **settings)
    assert game_options(args)[1]["chat_energy"] == expected

    override = tmp_path / "override.json"
    override.write_text('{"bigworld_cost": 3}', encoding="utf-8")
    _, args = parse_options(
        ["--game-chat-energy", str(override)], database="test.db", scenario=resolve_scenario(files), **settings
    )
    assert game_options(args)[1]["chat_energy"] == expected | {"world_cost": 10, "bigworld_cost": 3, "limit": 5000}

    profile.write_text('{"world_cost": -1}', encoding="utf-8")
    _, args = parse_options(flags, database=None, **settings)
    with pytest.raises(ValueError):
        game_options(args)
