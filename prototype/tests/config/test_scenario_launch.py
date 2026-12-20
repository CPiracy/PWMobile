"""Compare TOML scenarios with the original profile launchers."""

import json
from dataclasses import fields
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from pwm import cli
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import Inputs, Profiles, Scenario, SceneProfile
from pwm.config.world import game_options, parse_options, world_options
from pwm.game.global_game import Scene


def configured_options(files, argv=()):
    """Read the exact option data passed by the CLI.

    Args:
        files: Editable settings documents.
        argv: Optional explicit scenario arguments.

    Returns:
        Parsed scenario, independent of listener startup.
    """
    from pwm.config.scenario import resolve_scenario

    return parse_options(
        argv,
        database=":memory:",
        api_port=0,
        game_port=files.model.server.game_port,
        allow_registration=False,
        require_game=False,
        scenario=resolve_scenario(files),
    )[1]


def test_all_legacy_flags_have_one_mapping():
    """Track all option names and scene fields as new scenario features land."""
    from pwm.config.scenario import argument_name

    parser, _ = parse_options(
        ["--state", ":memory:"],
        database=None,
        api_port=0,
        game_port=None,
        allow_registration=False,
        require_game=False,
    )
    mapped = [
        argument_name(key)
        for group in (Scenario, Inputs, Profiles)
        for key in group.model_fields
        if key not in {"inputs", "profiles"}
    ]
    launch = {"state", "port", "allow_registration", "game_port"}
    assert len(mapped) == len(set(mapped))
    expected = {action.dest for action in parser._actions} - {"help"}
    assert len(expected) == 94
    assert set(mapped) | launch == expected
    scene_fields = {field.name for field in fields(Scene) if field.init} - {"ground", "recovery_point"}
    assert set(SceneProfile.model_fields) == scene_fields | {"ground_poles", "derive_spawn_height"}


def test_old_and_new_launches_agree(tmp_path):
    """Match both parsed worlds and loaded TCP options with mixed profile shapes.

    Args:
        tmp_path: Isolated test directory.
    """
    profiles = {
        "story-timing": {"command": "arrive", "duration_seconds": 9},
        "partnership-appointment": {"starts_at": 200, "ends_at": 220},
        "round-seasons": [{"starts_at": 50, "ends_at": 70, "reward": "tonic"}],
        "game-scene": {"class_id": 11, "spawn": [1, 2, 3]},
        "game-extra-scene": {"class_id": 12, "spawn": [0, 0, 0]},
        "game-bag": {"slots": 2, "items": {"9": {"max_stack": 10, "bound": True}}},
        "game-airbus": [],
        "game-quest": [
            {
                "mission_id": 41,
                "scene_class": 11,
                "npc": {"data_id": 29, "position": [1, 2, 3], "radius": 4},
                "action": {"complete_on_accept": True},
            },
            {
                "mission_id": 42,
                "scene_class": 11,
                "npc": {"data_id": 29, "position": [1, 2, 3], "radius": 4},
                "action": {"complete_on_accept": True},
            },
        ],
        "game-mail": [],
    }
    mask = tmp_path / "test.bin"
    mask.write_bytes(b"synthetic")
    flags = [
        "--game-send-mask-file",
        str(mask),
        "--game-world-id",
        "6",
        "--party-follow",
        "--game-request-diagnostics",
        "--game-recovery-cast-fallback-ms",
        "5750",
        "--game-world-chat-cooldown",
        "0",
    ]
    for name, profile in profiles.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(profile), encoding="utf-8")
        flags.extend([f"--{name}", str(path)])
    _, old = parse_options(
        flags, database=":memory:", api_port=0, game_port=0, allow_registration=False, require_game=False
    )
    first = tmp_path / "world.toml"
    first.write_text(
        "[server]\ngame_port=0\n"
        "[scenario]\nworld_id=6\nparty_follow=true\nrequest_diagnostics=true\nrecovery_cast_fallback_ms=5750\nworld_chat_cooldown=0\n"
        "[scenario.inputs]\nsend_mask_file='test.bin'\n"
        "[scenario.profiles]\nairbus=[]\nmail=[]\n"
        "story_timing={command='arrive',duration_seconds=9}\n"
        "round_seasons=[{starts_at=50,ends_at=70,reward='tonic'}]\n"
        "partnership_appointment='partnership-appointment.json'\n"
        "quest=[{mission_id=41,scene_class=11,npc={data_id=29,position=[1,2,3],radius=4},action={complete_on_accept=true}},{mission_id=42,scene_class=11,npc={data_id=29,position=[1,2,3],radius=4},action={complete_on_accept=true}}]\n"
        "extra_scene=[{class_id=12,spawn=[0,0,0]}]\n"
        "[scenario.profiles.scene]\nclass_id=11\n"
    )
    second = tmp_path / "nested" / "data.toml"
    second.parent.mkdir()
    second.write_text(
        "[scenario.profiles.scene]\nspawn=[1,2,3]\n"
        "[scenario.profiles.bag]\nslots=2\n[scenario.profiles.bag.items.9]\nmax_stack=10\nbound=true"
    )
    files = ConfigFiles.load([second, first])
    current = configured_options(files)
    assert world_options(current) == world_options(old)
    assert game_options(current) == game_options(old)
    assert game_options(current) == game_options(old)
    files.save()
    assert files.model == ConfigFiles.load([first, second]).model


@pytest.mark.parametrize("catalog", [None, False, True])
@pytest.mark.parametrize("checkout", [False, True])
def test_recharge_catalog_and_test_checkout_are_independent(tmp_path, catalog, checkout):
    """Keep recharge visibility and synthetic checkout independent through TOML launch."""
    from pwm.config.acceptance import acceptance_gaps

    (tmp_path / "test.bin").write_bytes(b"synthetic")
    config = tmp_path / "world.toml"
    visibility = "" if catalog is None else f"recharge_catalog={str(catalog).lower()}\n"
    products = "test_recharges={trial=17}\n" if checkout else ""
    config.write_text(
        "[server]\ngame_port=0\n"
        "[scenario]\n" + visibility + "[scenario.inputs]\nsend_mask_file='test.bin'\n"
        "[scenario.profiles]\n" + products + "[scenario.profiles.scene]\nclass_id=11\nspawn=[1,2,3]\n",
        encoding="utf-8",
    )
    scene, options = game_options(configured_options(ConfigFiles.load([config])))
    assert options.get("recharge_catalog", False) is (catalog is True)
    assert options.get("test_recharges") == ({"trial": 17} if checkout else None)
    report = "\n".join(acceptance_gaps(scene, options))
    assert ("--game-recharge-catalog" in report) is (catalog is True)
    assert ("--game-test-recharges" in report) is checkout


def test_cli_arguments_replace_scenario_fields(monkeypatch, tmp_path):
    """Keep command-line paths relative to the caller and replace complete arrays.

    Args:
        monkeypatch: Launch capture.
        tmp_path: Temporary config files.
    """
    file = tmp_path / "scene.toml"
    file.write_text(
        "[server]\ngame_port=0\ndatabase='local.db'\n"
        "[scenario]\nworld_id=1\n"
        "[scenario.inputs]\nsend_mask_file='test.bin'\n"
        "[scenario.profiles]\nscene='main.json'\nextra_scene=['extra.json']\ndaily_sign_in_calendar='calendar.json'"
    )
    start = Mock()
    monkeypatch.setattr(cli, "start_world", start)
    result = CliRunner().invoke(cli.app, ["--config", str(file)])
    assert result.exit_code == 0, result.output
    assert start.call_args.kwargs["scenario"]["game_scene"] == tmp_path / "main.json"
    files = ConfigFiles.load([file])
    options = configured_options(
        files, ["--game-world-id", "8", "--game-extra-scene", "explicit.json", "--game-daily-sign-in"]
    )
    assert options.game_world_id == 8
    assert [str(path) for path in options.game_extra_scene] == ["explicit.json"]
    assert options.game_daily_sign_in and options.game_daily_sign_in_calendar is None


def test_private_references_outside_cdn(tmp_path):
    """Reject referenced account material under the public directory.

    Args:
        tmp_path: Disposable resource tree.
    """
    public = tmp_path / "public"
    public.mkdir()
    file = tmp_path / "web.toml"
    file.write_text(
        "[server]\ndatabase='local.db'\ncdn_root='public'\n[scenario.inputs]\naccounts_file='public/accounts.json'"
    )
    result = CliRunner().invoke(cli.app, ["--config", str(file)])
    assert result.exit_code == 2
    assert "accounts" in result.output and "cdn" in result.output
    assert not (tmp_path / "local.db").exists()


def test_scene_errors_leave_inputs_unchanged():
    """Preserve author input when a scene fails to parse."""
    from pwm.game.global_game import parse_scene

    data = {"class_id": 1, "spawn": [0, 0, 0], "npcs": "wrong"}
    with pytest.raises(ValueError, match="NPC"):
        parse_scene(data)
    assert data["npcs"] == "wrong"
