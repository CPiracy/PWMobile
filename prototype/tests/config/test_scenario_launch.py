"""Compare TOML scenarios with the original profile launchers."""

import json
import struct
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

    parser, defaults = parse_options(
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
    assert len(expected) == 100
    assert argument_name("mission_rules") == "game_mission_rules"
    assert vars(defaults)["game_recovery_points"] is None
    assert set(mapped) | launch == expected | {"game_recovery_points"}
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


@pytest.mark.parametrize("selection_cli", [False, True])
def test_synthetic_world_launch_separates_selected_maps_from_private_templates(tmp_path, capsys, selection_cli):
    """Load authored and discovered maps, a selected variant and an unallocated private template.

    Args:
        tmp_path: Isolated directory for authored metadata, terrain and database.
        capsys: Capture the completeness report.
        selection_cli: Whether the variant is selected through the CLI override.
    """
    from sqlalchemy import select

    from pwm.api.local_world import LocalWorldServer
    from pwm.config.acceptance import acceptance_gaps
    from pwm.db.homestead import Home
    from pwm.db.query import execute
    from pwm.game.global_game import GlobalGameServer

    public, variant, template, permanent = 900101, 900102, 900103, 900104
    tables = tmp_path / "mount/UpdateResPackage/ResData/test/Table"
    tables.mkdir(parents=True)
    (tables / "ProfessionConfig_Com_JD.txt").write_text(
        "Id\tDefaultSceneClassId\tDefaultScenePosX\tDefaultScenePosY\tDefaultScenePosZ\tDataId0\tDataId1\n"
        f"0\t{public}\t0.25\t2.4\t0.25\t900201\t900202\n"
    )
    (tables / "SceneClass_JD.txt").write_text(
        "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\tScenePolesInfo"
        "\tEntry_x\tEntry_y\tEntry_z\tSafe_x\tSafe_y\tSafe_z\n"
        f"{public}\t1\t1\t0\t{public}\t0\ttest.poles\t0.25\t2.4\t0.25\t0.75\t2.5\t0.25\n"
        f"{variant}\t1\t1\t0\t{public}\t0\ttest.poles\t0.75\t2.4\t0.25\t0.25\t2.5\t0.25\n"
        f"{template}\t1\t1\t900301\t{template}\t0\ttest.poles\t1.25\t2.5\t0.25\t1.25\t2.5\t0.25\n"
        f"{permanent}\t1\t1\t0\t{permanent}\t0\ttest.poles\t1.75\t2.4\t0.25\t2.25\t2.5\t0.25\n"
    )
    maps = tmp_path / "mount/SubResPackage/Map"
    maps.mkdir(parents=True)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    (maps / "test.poles").write_bytes(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 0.5, 10.0, 5, 1) + cell * 5)
    (tmp_path / "test.bin").write_bytes(b"synthetic")
    config = tmp_path / "world.toml"
    selection = "" if selection_cli else f"local_derivatives = [{variant}]"
    config.write_text(f"""
[server]
game_port = 0

[scenario]
{selection}
recovery_cast_fallback_ms = 1234
home_min_level = 7

[scenario.inputs]
profession_cdn_root = "mount"
send_mask_file = "test.bin"

[scenario.profiles.scene]
class_id = {public}
spawn = "cdn"
ground_poles = "mount/SubResPackage/Map/test.poles"
require_ground_contact = true
intro_cutscene = 900401

[scenario.profiles.home_scene]
class_id = {template}
spawn = [1.25, 2.5, 0.25]
ground_poles = "mount/SubResPackage/Map/test.poles"
require_ground_contact = true
""")
    flags = ["--game-local-derivatives", str(variant)] if selection_cli else []
    args = configured_options(ConfigFiles.load([config]), flags)
    assert args.game_extra_scene is None
    assert args.game_local_derivatives == [variant]
    scene, options = game_options(args)
    selected, discovered = options["extra_scenes"]
    home = options["home_scene"]
    assert (scene.class_id, selected.class_id, home.class_id, discovered.class_id) == (
        public,
        variant,
        template,
        permanent,
    )
    assert scene.ground is selected.ground is home.ground is discovered.ground
    assert (tuple(scene.spawn), tuple(selected.spawn), tuple(home.spawn), tuple(discovered.spawn)) == (
        (0.25, 2.5, 0.25),
        (0.75, 2.5, 0.25),
        (1.25, 2.5, 0.25),
        (1.75, 2.5, 0.25),
    )
    assert (scene.recovery_point, selected.recovery_point, home.recovery_point, discovered.recovery_point) == (
        (0.75, 2.5, 0.25),
        (0.25, 2.5, 0.25),
        (1.25, 2.5, 0.25),
        (2.25, 2.5, 0.25),
    )
    gaps = acceptance_gaps(scene, options, scene_root=args.game_profession_cdn_root)
    assert not any("local source scene" in gap.lower() or "recovery" in gap.lower() for gap in gaps)
    events = map(json.loads, capsys.readouterr().out.splitlines())
    (report,) = (event for event in events if event["event"] == "acceptance_scene_coverage")
    assert report["registered_by_route"] == {"local_source": 2, "derived": 1}
    assert not report["unconfigured_sources"]
    assert report["home_template"] == template
    assert not report["unselected_derivatives"]

    with LocalWorldServer(tmp_path / "world.db", port=0, allow_registration=True) as web:
        with GlobalGameServer(web, 0, scene, **options) as game:
            assert game.scenes == {public: scene, variant: selected, permanent: discovered}
            assert game.home_scene is home
            assert game.home_min_level == 7
            assert not game.visit_rooms and not game.public_lines
            with web.transaction() as database:
                assert not execute(database, select(Home.home_guid)).fetchall()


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


def test_terrain_null_markers_are_not_resolved_as_paths(tmp_path):
    """Keep disabled terrain fields when resolving layered configuration.

    Args:
        tmp_path: Isolated directory for a scene profile.
    """
    scene = tmp_path / "scene.toml"
    scene.write_text(
        "[scenario.profiles.scene]\nclass_id=7\nspawn=[0,0,0]\n"
        "ground_mesh={json_null=true}\nground_poles={json_null=true}\n"
    )
    from pwm.config.scenario import resolve_scenario

    options = resolve_scenario(ConfigFiles.load([scene]))
    assert options["game_scene"] == dict(class_id=7, spawn=[0, 0, 0], ground_mesh=None, ground_poles=None)


@pytest.mark.parametrize("mesh", ['"combined.json"', '["floor.json", "roof.json"]', '["roof.json", "floor.json"]'])
def test_scene_uses_all_local_ground_mesh_parts(tmp_path, mesh):
    """Use a floor and roof together and never discard a wall in another part.

    Args:
        tmp_path: Isolated directory for local terrain fixtures.
        mesh: TOML expression for one file or both orders of the same parts.
    """
    terrain = tmp_path / "terrain"
    terrain.mkdir()
    profile = tmp_path / "profile.toml"
    profile.write_text(
        "[server]\ngame_port=0\n"
        '[scenario.inputs]\nsend_mask_file="mask.bin"\n'
        "[scenario.profiles.scene]\nclass_id=7\nspawn=[0.25,2.0,0.25]\n"
        'ground_poles="ground.bin"\nrequire_ground_contact=true\n',
        encoding="utf-8",
    )
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 20, 2, 1)
    lower = struct.pack("<IBBHHHH", 0, 2, 0, 200, 150, 1000, 900)
    merged = struct.pack("<IBBHHHH", 0, 2, 0, 1000, 150, 1500, 1420)
    (tmp_path / "ground.bin").write_bytes(header + lower + merged)
    floor = [[[0, 2, 0], [0, 2, 1], [1, 2, 1]], [[0, 2, 0], [1, 2, 1], [1, 2, 0]]]
    roof = [[0, 9, 0], [2, 9, 0], [0, 9, 2]]
    wall = [[0.5, 1, 0], [0.5, 3, 0], [0.5, 3, 1]]
    parts = terrain / "parts.toml"
    parts.write_text(f"[scenario.profiles.scene]\nground_mesh={mesh}\n")
    (terrain / "floor.json").write_text(json.dumps({"scene_class": 7, "triangles": floor}))
    for obstructed in (False, True):
        overhead = [roof, wall] if obstructed else [roof]
        (terrain / "roof.json").write_text(json.dumps({"scene_class": 7, "triangles": overhead}))
        (terrain / "combined.json").write_text(json.dumps({"scene_class": 7, "triangles": floor + overhead}))
        files = ConfigFiles.load([profile, parts])
        scene, _ = game_options(configured_options(files))
        origin, target = (0.25, 2, 0.25), (0.625, 2, 0.25)
        assert scene.accepts_move(origin, target) is not obstructed
        assert scene.accepts_move(target, origin) is not obstructed
        assert scene.accepts_saved_position(target, scene.ground_profile)


@pytest.mark.parametrize("bad_part", [None, "other_scene", "empty", "bad_triangle", "bad_json", "array"])
def test_scene_rejects_an_invalid_mesh_part(tmp_path, bad_part):
    """Reject an invalid part even when the first part supplies a valid floor.

    Args:
        tmp_path: Isolated directory for local terrain fixtures.
        bad_part: Defect in the second mesh part, or None for a missing file.
    """
    from pwm.game.global_game import parse_scene

    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 0.5, 0.5, 20, 1, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 200, 150)
    (tmp_path / "ground.bin").write_bytes(header + floor)
    triangle = [[0, 2, 0], [0, 2, 0.5], [0.5, 2, 0]]
    data = {"scene_class": 7, "triangles": [triangle]}
    (tmp_path / "floor.json").write_text(json.dumps(data))
    invalid = {
        "other_scene": json.dumps(dict(data, scene_class=8)),
        "empty": json.dumps(dict(data, triangles=[])),
        "bad_triangle": json.dumps(dict(data, triangles=[[1, 2, 3]])),
        "bad_json": "{",
        "array": json.dumps([data]),
    }
    if bad_part is not None:
        (tmp_path / "bad.json").write_text(invalid[bad_part])
    profile = dict(
        class_id=7,
        spawn=[0.25, 2, 0.25],
        require_ground_contact=True,
        ground_poles="ground.bin",
        ground_mesh=["floor.json", "bad.json"],
    )
    with pytest.raises((ValueError, FileNotFoundError)):
        parse_scene(profile, directory=tmp_path)
