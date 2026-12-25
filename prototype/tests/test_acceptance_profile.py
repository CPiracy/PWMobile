"""Check readiness of authored profiles without starting a world."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from rich.text import Text
from typer.testing import CliRunner

from pwm import cli

FULL_EXCHANGE = {
    "rate": 10,
    "fee": 0,
    "allow_silver_ingots": True,
    "allow_gold_ingots": True,
    "gold_coins_per_gold_ingot": 600,
    "silver_ingots_per_gold_ingot": 10,
}


@pytest.mark.parametrize(
    ("terms", "missing"),
    [
        (None, 5),
        ({"rate": 10, "fee": 0}, 4),
        (FULL_EXCHANGE | {"allow_silver_ingots": False}, 1),
        (FULL_EXCHANGE, 0),
    ],
)
def test_full_profile_checks_exchange_sources_even_with_all_targets_open(terms, missing, capsys):
    """Report each unavailable virtual exchange independently of real-money checkout.

    Args:
        terms: Optional exchange rules for the test world.
        missing: Number of expected missing exchange directions.
        capsys: Capture the structured preflight summary.
    """
    import json

    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene

    gaps = acceptance_gaps(Scene(11, (0, 0, 0)), {"currency_exchange": terms})
    assert sum("--game-currency-exchange" in gap for gap in gaps) == missing
    (report,) = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if '"acceptance_currency_exchange"' in line
    ]
    assert report["pair_count"] == 5 - missing
    assert len(report["missing_pairs"]) == missing
    if missing == 1:
        assert report["target_count"] == 3


def test_reports_missing_profile_data():
    """List independent blockers and missing role keys in one report."""
    from pwm.config.acceptance import acceptance_gaps

    scene = SimpleNamespace(
        class_id=11, player_data_ids={"1:0": 101, "2:1": 102}, start_professions=(1, 2), intro_cutscene=None
    )
    options = {
        "starting_stats": {
            "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
        }
    }
    report = "\n".join(acceptance_gaps(scene, options))
    assert "starting-stats" in report and "2:1" in report
    assert "quest" in report
    assert "bag" in report
    assert "mount" in report and "dye" in report
    assert "market" in report
    assert "recharge-catalog" not in report
    assert "test-recharges" not in report


@pytest.mark.parametrize(
    ("case", "field"),
    [
        ("input", "scenario.inputs.send_mask_file"),
        ("profile", "scenario.profiles.scene"),
        ("quest_list", "scenario.profiles.quest.1"),
        ("terrain", "scenario.profiles.scene.ground_poles"),
        ("extra_terrain", "scenario.profiles.extra_scene.0.ground_poles"),
    ],
)
def test_acceptance_check_reports_invalid_path_from_owning_document(tmp_path, monkeypatch, case, field):
    """Reject an invalid filename in the correct document before launch.

    Args:
        tmp_path: Isolated directory containing separate TOML sources.
        monkeypatch: Capture any unexpected runtime launch.
        case: Kind of path supplied in the profile.
        field: Full field path expected in the diagnostic.
    """
    server = tmp_path / "server.toml"
    server.write_text("[server]\ndatabase='state.db'\ngame_port=0\n", encoding="utf-8")
    folder = tmp_path / "profiles"
    folder.mkdir()
    profile = folder / "scenario.toml"
    invalid = r'"bad\u0000file"'
    inputs = "[scenario.inputs]\nsend_mask_file=" + (invalid if case == "input" else '"mask.bin"') + "\n"
    scene = "{class_id=11,spawn=[0,0,0]}"
    if case == "profile":
        scene = invalid
    elif case == "terrain":
        scene = "{class_id=11,spawn=[0,0,0],ground_poles=" + invalid + "}"
    definitions = "[scenario.profiles]\nscene=" + scene + "\n"
    if case == "quest_list":
        definitions += 'quest=["first.json",' + invalid + "]\n"
    elif case == "extra_terrain":
        definitions += "extra_scene=[{class_id=12,spawn=[0,0,0],ground_poles=" + invalid + "}]\n"
    profile.write_text(inputs + definitions, encoding="utf-8")
    start = Mock(side_effect=AssertionError("runtime launched"))
    monkeypatch.setattr(cli, "start_world", start)
    result = CliRunner().invoke(
        cli.app,
        ["--config", str(server), "--config", str(profile), "--check-acceptance-profile"],
    )
    assert result.exit_code == 2, result.output
    message = "".join(result.output.replace("│", "").split())
    assert "scenario.toml" in message and field in message, result.output
    assert "bad" in message and "file" in message
    assert not (tmp_path / "state.db").exists()
    start.assert_not_called()


@pytest.mark.parametrize("extra_scene", [False, True])
def test_acceptance_check_reports_invalid_scene_json_source(tmp_path, monkeypatch, extra_scene):
    """Report a decoded but invalid scene document before opening the world.

    Args:
        tmp_path: Isolated directory containing the server and profile documents.
        monkeypatch: Capture an unexpected world launch.
        extra_scene: Whether the invalid document is a secondary scene.
    """
    from pwm import runtime

    server = tmp_path / "server.toml"
    server.write_text("[server]\ndatabase='state.db'\ngame_port=0\n", encoding="utf-8")
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "mask.bin").write_bytes(b"synthetic")
    (folder / "broken-scene.json").write_text('{"class_id": 41}', encoding="utf-8")
    profile = folder / "scenario.toml"
    scenes = (
        'scene={class_id=11,spawn=[0,0,0]}\nextra_scene=["broken-scene.json"]\n'
        if extra_scene
        else 'scene="broken-scene.json"\n'
    )
    profile.write_text(
        "[scenario.inputs]\nsend_mask_file='mask.bin'\n[scenario.profiles]\n" + scenes,
        encoding="utf-8",
    )
    start = Mock(side_effect=AssertionError("world opened"))
    monkeypatch.setattr(runtime, "LocalWorldServer", start)
    result = CliRunner().invoke(
        cli.app,
        ["--config", str(server), "--config", str(profile), "--check-acceptance-profile"],
    )
    assert result.exit_code == 2, result.output
    assert "Invalid fields in scene profile" in result.output
    assert "broken-scene.json" in result.output
    assert "Traceback" not in result.output
    assert not (tmp_path / "state.db").exists()
    start.assert_not_called()


def test_scene_source_context_preserves_semantic_cause_and_missing_terrain(tmp_path):
    """Keep the original validation chain and operating system exception.

    Args:
        tmp_path: Isolated directory containing the authored scene document.
    """
    from pwm.game.global_game import load_scene

    path = tmp_path / "scene.json"
    path.write_text('{"class_id": 41}', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid fields in scene profile") as invalid:
        load_scene(path)
    assert isinstance(invalid.value.__cause__, TypeError)
    assert invalid.value.__notes__ == [f"JSON profile: {path}"]
    path.write_text('{"class_id":41,"spawn":[0,0,0],"ground_poles":"missing.poles"}', encoding="utf-8")
    with pytest.raises(FileNotFoundError) as missing:
        load_scene(path)
    assert missing.value.filename.endswith("missing.poles")
    assert missing.value.__notes__ == [f"JSON profile: {path}"]


@pytest.mark.parametrize("case", ["missing", "file", "invalid_name"])
def test_acceptance_check_reports_invalid_configured_cdn_root(tmp_path, monkeypatch, case):
    """Report the exact unavailable resource directory and its owning TOML.

    Args:
        tmp_path: Isolated directory containing separate launch documents.
        monkeypatch: Capture any unexpected runtime launch.
        case: Missing directory, regular file or invalid filename.
    """
    server = tmp_path / "server.toml"
    server.write_text("[server]\ndatabase='state.db'\ngame_port=0\n", encoding="utf-8")
    folder = tmp_path / "inputs"
    folder.mkdir()
    owner = folder / "cdn.toml"
    target = folder / "assets"
    if case == "file":
        target.write_text("synthetic", encoding="utf-8")
    value = r'"bad\u0000volume"' if case == "invalid_name" else '"assets"'
    owner.write_text("[server]\ncdn_root=" + value + "\n", encoding="utf-8")
    profile = tmp_path / "scenario.toml"
    profile.write_text(
        "[scenario.inputs]\nsend_mask_file='mask.bin'\n[scenario.profiles]\nscene={class_id=11,spawn=[0,0,0]}\n",
        encoding="utf-8",
    )
    start = Mock(side_effect=AssertionError("runtime launched"))
    monkeypatch.setattr(cli, "start_world", start)
    result = CliRunner().invoke(
        cli.app,
        ["--config", str(server), "--config", str(owner), "--config", str(profile), "--check-acceptance-profile"],
    )
    assert result.exit_code == 2, result.output
    message = "".join(Text.from_ansi(result.output).plain.replace("│", "").split())
    assert "".join(str(owner).split()) in message and "server.cdn_root" in message, result.output
    if case == "invalid_name":
        assert "bad" in message and "volume" in message and "\x00" not in result.output
    else:
        assert "".join(str(target).split()) in message, result.output
    assert not (tmp_path / "state.db").exists()
    start.assert_not_called()


@pytest.mark.parametrize("mounted", [False, True])
def test_acceptance_check_does_not_open_database(monkeypatch, tmp_path, mounted):
    """Report gaps before launching, even without a starter reward file.

    Args:
        monkeypatch: Replacement world factories.
        tmp_path: Isolated profile directory.
        mounted: Whether the profile uses a mounted profession catalog.
    """
    from pwm import runtime

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    monkeypatch.setattr(runtime, "world_options", lambda args: {})
    load_game = Mock(return_value=(scene, {}))
    monkeypatch.setattr(runtime, "game_options", load_game)
    start = Mock(side_effect=AssertionError("listener opened"))
    monkeypatch.setattr(runtime, "LocalWorldServer", start)
    database = tmp_path / "state.db"
    arguments = [
        "--database",
        str(database),
        "--game-port",
        "0",
        "--check-acceptance-profile",
        "--",
        "--game-scene",
        "scene.json",
        "--game-send-mask-file",
        "mask.bin",
    ]
    if mounted:
        path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
        path.parent.mkdir(parents=True)
        path.write_text("Id\tIsClientMis\tNextMisID0\n311\t0\t-1\n", encoding="utf-8")
        arguments.extend(["--game-profession-cdn-root", str(tmp_path)])
    result = CliRunner().invoke(cli.app, arguments)
    assert result.exit_code == 2, result.output
    assert load_game.call_args.kwargs["report_recovery"] is True
    assert ("CDN additional missing server missions: 1, first IDs: 311" in result.output) is mounted
    assert "starting-stats" in result.output and "quest" in result.output
    assert '"event": "acceptance_inputs"' in result.output
    assert '"scene_count": 1' in result.output and '"mission_count": 0' in result.output
    assert '"currency_exchange": false' in result.output and '"limit_shop": false' in result.output
    assert '"market": false' in result.output and '"system_market": false' in result.output
    for profile in ("shop", "token_shop", "exchange", "activeness", "progression", "practice"):
        assert f'"{profile}": false' in result.output
    assert not database.exists()
    start.assert_not_called()


def test_synthetic_authored_examples_pass_full_acceptance_cli(tmp_path):
    """Check the two composable examples without opening the configured database.

    Args:
        tmp_path: Isolated directory for the synthetic mask and database path.
    """
    import json
    from pathlib import Path

    examples = Path(__file__).parents[1] / "config/examples"
    mask = tmp_path / "synthetic.bin"
    mask.write_bytes(b"synthetic")
    database = tmp_path / "world.db"
    result = CliRunner().invoke(
        cli.app,
        [
            "--config",
            str(examples / "virtual-trade-test.toml"),
            "--config",
            str(examples / "synthetic-acceptance-test.toml"),
            "--database",
            str(database),
            "--check-acceptance-profile",
            "--",
            "--game-send-mask-file",
            str(mask),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Authored acceptance profile requirements present." in result.output
    assert not database.exists()
    events = [json.loads(line) for line in result.output.splitlines() if line.startswith("{")]
    (inputs,) = (event for event in events if event["event"] == "acceptance_inputs")
    assert inputs["scene_count"] == inputs["mission_count"] == 1
    assert not inputs["recharge_catalog"] and not inputs["test_recharges"]
    assert not any(event["event"] in {"acceptance_scene_coverage", "acceptance_mission_coverage"} for event in events)


@pytest.mark.parametrize(
    ("change", "mall_balance", "error"),
    [
        ({}, None, None),
        ({"recharge_catalog": False}, None, None),
        ({"recharge_catalog": True}, None, "--game-recharge-catalog"),
        ({"test_recharges": {"trial": 17}}, None, "--game-test-recharges"),
        ({"recharge_catalog": False, "test_recharges": {"trial": 17}}, None, "--game-test-recharges"),
        ({"recharge_catalog": True, "test_recharges": {"trial": 17}}, None, "--game-recharge-catalog"),
        ({}, 300, None),
        ({}, 301, "initial YuanBao balance"),
        ({"starting_balances": {"0": 100, "2": 300}}, None, "same starting silver"),
        ({"starting_balances": {"0": 200000, "2": 75}}, None, "initial wallet balance"),
        ({"scene_class": 2}, None, "Market entrance NPC"),
        ({"npc_data_id": 404}, None, "Market entrance NPC"),
        ({"items": {}}, None, "eligible items"),
    ],
)
def test_complete_authored_profile_can_be_checked_without_start(monkeypatch, tmp_path, change, mall_balance, error):
    """Accept configured data without enabling checkout or opening listeners."""
    from config.trade_examples import complete_catalogues

    from pwm import runtime
    from pwm.game.global_inventory import BagItem, BagProfile
    from pwm.game.global_mount_skins import MountSkin

    scene = SimpleNamespace(
        class_id=1,
        npcs=(SimpleNamespace(data_id=612),),
        player_data_ids={"1:0": 101},
        start_professions=(1,),
        intro_cutscene=110,
    )
    options = {
        "starting_stats": {
            "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
        },
        "quest": {
            "mission_id": 1,
            "scene_class": 1,
            "npc": None,
            "start_professions": [1],
            "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 2},
            "action": {"complete_on_accept": True},
        },
        "bag": BagProfile(
            10,
            {
                1: BagItem(1, True, costume=4, costume_visual=131),
                24535: BagItem(99, True),
                2: BagItem(1, True, mount_skin=MountSkin(1, 0, 1, 2)),
            },
            mount_skins_enabled=True,
        ),
        "auction": {
            "items": [24535],
            "starting_silver": 200000,
            "buyout_starting_balance": 300,
            "max_lots": 1,
            "base_min": 10,
            "base_max": 50,
            "buyout_min": 20,
            "buyout_max": 100,
            "fee_rate": 3,
            "max_fee": 22,
            "step_percent": 5,
            "presentation_seconds": 240,
        },
        "currency_exchange": FULL_EXCHANGE,
        "system_market": {"page_size": 2, "categories": {"supply": [24535]}},
        "market": {
            "scene_class": 1,
            "npc_data_id": 612,
            "radius": 2,
            "seller_quotas": {"1": 60},
            "open_windows": [[0, 1440]],
            "offset_minutes": 0,
            "slots": 2,
            "listing_tax": 10,
            "deal_tax": 10,
            "starting_balances": {"0": 200000, "2": 300},
            "items": {"24535": {"quota": 10, "currency": 2, "price_min": 100, "price_max": 800, "price_step": -1}},
            **{name: value for name, value in change.items() if name not in ("recharge_catalog", "test_recharges")},
        },
        **{name: change[name] for name in ("recharge_catalog", "test_recharges") if name in change},
    }
    stores = complete_catalogues()
    options["bag"].items.update(stores["bag"].items)
    for name in ("shop", "mall", "exchange", "common_limit_shop", "limit_shop", "token_shop"):
        options[name] = stores[name]
    wallet = options["market"]["starting_balances"]
    options["shop"].update(scene_class=1, npc_data_id=612, starting_balances={"0": wallet["0"]})
    options["common_limit_shop"]["starting_silver"] = wallet["0"]
    options["token_shop"]["starting_yuanbao"] = wallet["2"]
    options["mall"]["starting_yuanbao"] = wallet["2"]
    if mall_balance is not None:
        offer = dict(
            item_id=24535, stack=1, price=5, discount=3, sell_start=-1, sell_end=-1, sale_start=-1, sale_end=-1
        )
        options["mall"] = {"starting_yuanbao": mall_balance, "offers": {"1": offer}}
    monkeypatch.setattr(runtime, "world_options", lambda args: {})
    monkeypatch.setattr(runtime, "game_options", lambda args, *, report_recovery: (scene, options))
    start = Mock(side_effect=AssertionError("listener opened"))
    monkeypatch.setattr(runtime, "LocalWorldServer", start)
    database = tmp_path / "state.db"
    result = CliRunner().invoke(
        cli.app,
        [
            "--database",
            str(database),
            "--game-port",
            "0",
            "--check-acceptance-profile",
            "--",
            "--game-scene",
            "scene.json",
            "--game-send-mask-file",
            "mask.bin",
        ],
    )
    assert result.exit_code == (2 if error else 0), result.output
    assert (error or "requirements present") in result.output
    assert '"mission_count": 1' in result.output
    assert '"market": true' in result.output
    for option, diagnostic in (
        ("recharge_catalog", "--game-recharge-catalog is for isolated visibility checks only"),
        ("test_recharges", "--game-test-recharges is for isolated checkout tests only"),
    ):
        enabled = bool(change.get(option))
        assert f'"{option}": {str(enabled).lower()}' in result.output
        assert (diagnostic in result.output) is enabled
    assert not database.exists()
    start.assert_not_called()


@pytest.mark.parametrize(
    ("field", "point", "expected"),
    [
        ("action", [0.75, 2.5, 0.25], None),
        ("action", [0.75, 2.5, 0.5], "objective"),
        ("action", [0.75, 7.5, 0.25], "objective"),
        ("npc", [-0.01, 2.5, 0.25], "acceptance"),
        ("turn_in_npc", [1.0, 2.5, 0.25], "delivery"),
    ],
)
def test_quest_centers_require_support_even_when_radius_overlaps_ground(field, point, expected):
    """Check the same grounded centers that the server uses during interaction.

    Args:
        field: Mission location to move.
        point: Center of the contact or action.
        expected: Unsupported location label or None.
    """
    import struct

    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene
    from pwm.game.navigation import PoleGrid

    start = [0.25, 2.5, 0.25]
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + cell * 2)
    scene = Scene(11, tuple(start), ground=ground, require_ground_contact=True)
    quest = {
        "scene_class": 11,
        "mission_id": 713,
        "npc": {"data_id": 602, "position": start, "radius": 2},
        "turn_in_npc": {"data_id": 603, "position": start, "radius": 2},
        "action": {"position": start, "radius": 1},
    }
    quest[field]["position"] = point
    gaps = [gap for gap in acceptance_gaps(scene, {"quest": quest}) if "Mission 713:" in gap]
    assert gaps == ([] if expected is None else [f"Mission 713: unsupported {expected} center in scene 11"])


def test_dye_readiness_requires_a_supported_recipe():
    """Detect unavailable Dye even with a functioning mount catalogue."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_costumes import BLACK_DYE_ITEM, CHARMING_YOUTH, CHARMING_YOUTH_VISUAL
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    items = {1: BagItem(1, True, costume=CHARMING_YOUTH, costume_visual=CHARMING_YOUTH_VISUAL)}
    options = {"bag": BagProfile(10, items)}
    assert "Dye Depot" in "\n".join(acceptance_gaps(scene, options))
    items[BLACK_DYE_ITEM] = BagItem(99, True)
    assert "Dye Depot" not in "\n".join(acceptance_gaps(scene, options))


@pytest.mark.parametrize(
    ("extra_professions", "scene_id", "error"),
    [
        ((1,), 11, "Multiple starting scenes for profession 1"),
        ((2,), 41, "Starting mission 110 must use the initial scene 11"),
        ((2,), 33, "Mission scene is missing"),
    ],
)
def test_preflight_rejects_unusable_starting_routes(extra_professions, scene_id, error):
    """Report the same broken profession and mission routes as a real world launch."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene

    origin = Scene(11, (0, 0, 0), start_professions=(1,))
    other = Scene(41, (0, 0, 0), start_professions=extra_professions)
    mission = {
        "mission_id": 110,
        "scene_class": scene_id,
        "npc": None,
        "start_professions": [1],
        "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 2},
        "action": {"complete_on_accept": True},
    }
    with pytest.raises(ValueError, match=error):
        acceptance_gaps(origin, {"extra_scenes": (other,), "quest": mission})


@pytest.mark.parametrize("configured, missing", [([], "2273, 4212"), ([2273], "4212"), ([4212, 2273], "")])
def test_practice_reports_missing_missions_for_nodes_and_breakthroughs(configured, missing):
    """Report unregistered Practice prerequisites once, including separate breakthrough gates."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    practice = {
        "node_id": 5020,
        "min_level": 9,
        "mission_id": 2273,
        "silver_cost": 1500,
        "breakthrough": {"stage": 17, "pill_id": 2075, "required_mission": 4212},
    }
    missions = [
        {
            "mission_id": mission,
            "scene_class": 11,
            "npc": {"data_id": 123, "position": [0, 0, 0], "radius": 2},
            "action": {"complete_on_accept": True},
        }
        for mission in configured
    ]
    options = {"bag": BagProfile(10, {2075: BagItem(10, True)}), "practice": practice, "quest": missions}
    gaps = [gap for gap in acceptance_gaps(scene, options) if gap.startswith("--game-practice")]
    assert gaps == ([f"--game-practice: missing quest prerequisites {missing}"] if missing else [])


@pytest.mark.parametrize(
    ("bonus", "ranked", "base", "missing"),
    [
        ("physical_attack_max", False, None, True),
        ("physical_attack_min", True, None, True),
        ("physical_attack_min", False, (23, 23), False),
        ("max_hp", True, None, False),
    ],
)
def test_practice_attack_requires_a_reportable_base(bonus, ranked, base, missing):
    """Check that the configured rank bonus can reach the character stats."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    step = {"silver_cost": 10, "bonus": {bonus: 15}}
    practice = {"node_id": 5021, "min_level": 1}
    practice.update({"ranks": [{"silver_cost": 1}, step]} if ranked else step)
    bag = BagProfile(10, {1: BagItem(1, True)}, physical_attack_base=base)
    gaps = acceptance_gaps(scene, {"bag": bag, "practice": practice})
    assert any("physical_attack_base" in gap and "5021" in gap for gap in gaps) is missing


def test_practice_breakthrough_requires_usable_pills_in_the_same_bag():
    """Catch missing and conflicting Practice materials before opening the world."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    practice = {
        "node_id": 70123,
        "min_level": 4,
        "silver_cost": 37,
        "luck_bonus": 13,
        "breakthrough": {"stage": 2, "pill_id": 2075},
    }
    items = {1: BagItem(1, True)}
    options = {"bag": BagProfile(10, items), "practice": practice}
    with pytest.raises(ValueError, match="pill"):
        acceptance_gaps(scene, options)
    items[2075] = BagItem(10, True, wallet_credit=(0, 100))
    with pytest.raises(ValueError, match="pill"):
        acceptance_gaps(scene, options)
    items[2075] = BagItem(10, True)
    assert not any("pill" in gap for gap in acceptance_gaps(scene, options))


@pytest.mark.parametrize("complete", [False, True])
def test_required_acceptance_profile_controls_normal_startup(monkeypatch, tmp_path, complete):
    """Stop an incomplete launch before binding, or continue through the normal factory."""
    from pwm import runtime
    from pwm.config import acceptance

    config = tmp_path / "acceptance.toml"
    config.write_text("[server]\nrequire_acceptance_profile = true\ngame_port = 0\n", encoding="utf-8")
    database = tmp_path / "world.db"
    monkeypatch.setattr(runtime, "game_options", lambda args, *, report_recovery: (object(), {}))
    monkeypatch.setattr(runtime, "world_options", lambda args: {})
    check = Mock(return_value=[] if complete else ["missing starting stats"])
    monkeypatch.setattr(acceptance, "acceptance_gaps", check)
    start = Mock(side_effect=OSError("test world factory reached"))
    monkeypatch.setattr(runtime, "LocalWorldServer", start)
    result = CliRunner().invoke(
        cli.app,
        [
            "--config",
            str(config),
            "--database",
            str(database),
            "--",
            "--game-scene",
            "scene.json",
            "--game-send-mask-file",
            "local.bin",
        ],
    )
    assert result.exit_code == 2, result.output
    assert ("test world factory reached" if complete else "missing starting stats") in result.output
    assert not database.exists()
    check.assert_called_once()
    assert start.call_count == int(complete)


def test_fate_checks_catalogue_and_slot_requirements_before_launch():
    """Reject missing materials and quest links even when the ordinary backpack is valid."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    items = {1: BagItem(1, True)}
    charms = {
        "slots": {"0": [1]},
        "strength": 1,
        "resonance_strength": 1,
        "upgrade": {"item_id": 2, "quantity": 1, "strength": 1},
    }
    options = {"bag": BagProfile(10, items), "fate_presets": True, "fate_charms": charms}
    with pytest.raises(ValueError, match="Fate charm material"):
        acceptance_gaps(scene, options)
    items[2] = BagItem(99, True)
    assert not any("Fate" in gap for gap in acceptance_gaps(scene, options))
    charms["slot_missions"] = {"0": 7115}
    with pytest.raises(ValueError, match="Fate slot"):
        acceptance_gaps(scene, options)


@pytest.mark.parametrize("intro", [None, 281])
def test_preflight_checks_intros_only_for_starting_scenes(intro):
    """Report a missing city introduction once, excluding ordinary destinations."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene

    city = Scene(11, (0, 0, 0), start_professions=(0,), intro_cutscene=279)
    other = Scene(38, (0, 0, 0), start_professions=(2, 3), intro_cutscene=intro)
    market = Scene(1333, (0, 0, 0))
    gaps = acceptance_gaps(city, {"extra_scenes": (other, market)})
    messages = [message for message in gaps if "intro_cutscene" in message]
    assert messages == (["--game-scene: missing intro_cutscene for starting scene 38"] if intro is None else [])


@pytest.mark.parametrize(
    ("following", "expected"),
    [
        ("", "missing catalog rows: 312, 313"),
        ("312\t0\t-1\t-1\n313\t1\t-1\t-1\n", "missing server missions: 312"),
        ("312\t1\t314\t-1\n313\t1\t311\t-1\n314\t0\t-1\t-1\n", "missing server missions: 314"),
        ("312\t1\t-1\t-1\n313\t1\t-1\t-1\n", None),
    ],
)
def test_cdn_mission_coverage(tmp_path, following, expected):
    """Trace generic and profession branches through client-only tasks and cycles."""
    from pwm.config.acceptance import acceptance_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tNextClassMisID0\n"
        "#metadata\tINT\tINT\tINT\n311\t0\t312\t313\n400\t0\t401\t-1\n" + following,
        encoding="utf-8-sig",
    )
    scene = SimpleNamespace(class_id=1, player_data_ids={}, start_professions=(1,), intro_cutscene=1)
    mission = {
        "mission_id": 311,
        "scene_class": 1,
        "npc": None,
        "start_professions": [1],
        "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 2},
        "action": {"complete_on_accept": True},
    }
    options = {"quest": mission}
    assert not any("CDN" in gap for gap in acceptance_gaps(scene, options))
    gaps = [gap for gap in acceptance_gaps(scene, options, mission_root=tmp_path) if "CDN" in gap]
    assert gaps.pop() == "CDN additional missing server missions: 1, first IDs: 400"
    assert gaps.pop() == "CDN additional missing catalog rows: 1, first IDs: 401"
    if expected is None:
        assert not gaps
    else:
        assert len(gaps) == 1 and expected in gaps[0]


@pytest.mark.parametrize(
    "change", ["duplicate", "locale", "truncated", "header", "swapped", "duplicate_branch", "missing_branch"]
)
def test_cdn_links_reject_ambiguous_mission_data(tmp_path, change):
    """Stop preflight when a localized table cannot identify valid successors."""
    from pwm.config.acceptance import mission_chain_gaps

    root = tmp_path / "UpdateResPackage/ResData"
    source = "Id\tIsClientMis\tNextMisID0\tNextJobMisID0\n801\t0\t802\t-1\n"
    if change == "duplicate_branch":
        source = source.replace("NextJobMisID0", "NextMisID0")
    for language in ("EN", "FR"):
        path = root / language / "Table/MisBase_JD.txt"
        path.parent.mkdir(parents=True)
        path.write_text(source, encoding="utf-8")
    path.write_text(
        {
            "duplicate": source + "801\t0\t802\t-1\n",
            "locale": source.replace("-1", "803"),
            "duplicate_branch": source,
            "missing_branch": source.replace("NextJobMisID0", "Other"),
            "swapped": source.replace("802\t-1", "-1\t802"),
            "truncated": source + "802\t1\n",
            "header": source.replace("NextMisID0", "Other"),
        }[change],
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="mission link"):
        mission_chain_gaps(tmp_path, {})


@pytest.mark.parametrize("start", [-1, True, 1000, 1001, 0, 999])
def test_preflight_validates_optional_offer_windows(start):
    """Require a nonempty interval before database startup, even for JSON input."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=1, player_data_ids={}, start_professions=())
    bag = BagProfile(10, {9: BagItem(1, True)})
    offer = dict(
        item_id=9, stack=1, price=3, discount=2, limit=1, starts_at=start, expires_at=1000, show_sort=1, shop_type=0
    )
    shop = dict(version=1, starting_bound_ingots=0, offers={"1": offer})
    options = dict(bag=bag, limit_shop=shop)
    if type(start) is int and 0 <= start < 1000:
        acceptance_gaps(scene, options)
    else:
        with pytest.raises(ValueError, match="Limit Shop"):
            acceptance_gaps(scene, options)


@pytest.mark.parametrize("fee", [-1, 10, True])
def test_preflight_validates_the_coin_exchange_profile(fee):
    """Refuse invalid currency terms before launching a test world."""
    from pwm.config.acceptance import acceptance_gaps

    scene = SimpleNamespace(class_id=1, player_data_ids={}, start_professions=())
    with pytest.raises(ValueError, match="Currency exchange"):
        acceptance_gaps(scene, {"currency_exchange": {"rate": 10, "fee": fee}})


@pytest.mark.parametrize(
    ("catalog", "error"),
    [
        ("shop", "local shop"),
        ("mall", "local Mall"),
        ("common_limit_shop", "Common Limit Shop"),
        ("exchange", "Hero's Order"),
        ("token_shop", "Token Exchange"),
    ],
)
def test_preflight_validates_configured_store_catalogs(catalog, error):
    """Reject incomplete store definitions before opening the world database."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=1, player_data_ids={}, start_professions=())
    bag = BagProfile(10, {9: BagItem(1, True)})
    with pytest.raises(ValueError, match=error):
        acceptance_gaps(scene, {"bag": bag, catalog: {"offers": {}}})


@pytest.mark.parametrize("gate", [False, True])
def test_preflight_reports_contiguous_automatic_levels_by_starting_profession(gate):
    """Stop at a missing middle transition or the effective runtime limit."""
    from unittest.mock import patch

    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene

    scene = Scene(11, (0, 0, 0), start_professions=(1, 4, 9))
    levels = {
        str(level): {
            "exp_required": 41,
            "stat_increases_by_profession": {str(key): {"max_hp": 27} for key in professions},
        }
        for level, professions in [(1, [4, 9]), (2, [9]), (3, [4, 9])]
    }
    progression = {"automatic": {"max_auto_level": 4, "server_level": 5, "levels": levels}}
    options = {"progression": progression}
    if gate:
        options["level_gate"] = dict(
            max_auto_level=2, server_level=5, season_prepare_start_level=5, unlock_time=1, required_mission=None
        )
        progression["2"] = {"exp_required": 105, "stat_increases": {"strength": 1}}
    with patch("pwm.config.acceptance.record") as record:
        acceptance_gaps(scene, options)
    record.assert_any_call(
        "acceptance_automatic_levels", limit=2 if gate else 4, through_level={1: 1, 4: 2, 9: 2 if gate else 4}
    )


@pytest.mark.parametrize(("level", "required"), [(1, None), (1, 200), (2, None)])
def test_level_gate_requires_loaded_rules_and_missions(level, required):
    """Check level gates against the same transitions and quests as normal startup."""
    from pwm.config.acceptance import acceptance_gaps

    scene = SimpleNamespace(class_id=1, player_data_ids={}, start_professions=())
    gate = dict(
        max_auto_level=level, server_level=3, season_prepare_start_level=3, unlock_time=1, required_mission=required
    )
    rules = {"1": {"exp_required": 2, "stat_increases": {"strength": 1}}}
    options = dict(level_gate=gate, progression=rules)
    if level == 1 and required is None:
        acceptance_gaps(scene, options)
    else:
        with pytest.raises(ValueError, match="manual level gate"):
            acceptance_gaps(scene, options)


@pytest.mark.parametrize(
    ("minimum", "alternative", "blocked"),
    [(2, False, False), (3, False, True), (3, True, False)],
)
def test_level_gate_requires_a_mission_path_below_the_locked_level(minimum, alternative, blocked):
    """Report a circular level requirement unless another predecessor is reachable."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene

    scene = Scene(11, (0, 0, 0), start_professions=(4,))
    contact = {
        "scene_class": 11,
        "npc": {"data_id": 831, "position": [0, 0, 0], "radius": 2},
        "action": {"complete_on_accept": True},
    }
    bridge = {
        "mission_id": 201,
        "scene_class": 11,
        "npc": None,
        "client_accept": {"logic_id": 501, "min_level": minimum, "profession": 4},
        "turn_in_on_interaction": True,
        "action": {"position": [1, 0, 0], "radius": 1, "requires_interaction": True},
    }
    final = dict(contact, mission_id=202, prerequisite_any_of=[200, 201] if alternative else [201])
    gate = dict(max_auto_level=2, server_level=3, season_prepare_start_level=3, unlock_time=1, required_mission=202)
    options = {
        "level_gate": gate,
        "progression": {
            "automatic": {
                "max_auto_level": 2,
                "server_level": 3,
                "levels": {"1": {"exp_required": 2, "stat_increases_by_profession": {"4": {"strength": 1}}}},
            },
            "2": {"exp_required": 2, "stat_increases": {"strength": 1}},
        },
        "quest": [dict(contact, mission_id=200), bridge, final],
    }
    gaps = acceptance_gaps(scene, options)
    assert ("Level gate: mission 202 has no route at or below level 2 for profession 4" in gaps) is blocked


def test_mission_coverage_separates_client_and_authored_entries(tmp_path, capsys):
    """Count the whole mounted catalog even when a starting branch stops early."""
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\n11\t0\t12\n12\t1\t13\n13\t0\t14\n14\t0\t0\n15\t0\t0\n",
        encoding="utf-8",
    )
    missions = {
        key: SimpleNamespace(start_professions=(1,) if key == 11 else ()) for key in (11, 12, 14, *range(99, 88, -1))
    }
    gap, other = mission_chain_gaps(tmp_path, missions)
    assert gap.endswith("missing server missions: 13")
    assert other == "CDN additional missing server missions: 1, first IDs: 15"
    event = json.loads(capsys.readouterr().out)
    assert event["event"] == "acceptance_mission_coverage"
    assert event["catalog_rows"] == 5
    assert event["missing_link_targets"] == 0
    assert event["client_only"] == 1
    assert event["server_configured"] == 2
    assert event["server_missing"] == 2
    assert event["server_missing_by_type"] == [{"mis_type": None, "logic_type": None, "count": 2}]
    assert event["outside_catalog"] == 11
    assert event["outside_catalog_examples"] == list(range(89, 99))
    assert event["configured_client_only"] == 1
    assert event["configured_client_only_examples"] == [12]
    assert event["recurring_server_configured"] == 0

    assert mission_chain_gaps(tmp_path, missions, recurring_ids={13, 15}) == []
    mounted = json.loads(capsys.readouterr().out)
    assert mounted["server_configured"] == 4
    assert mounted["recurring_server_configured"] == 2
    assert mounted["server_missing"] == 0
    assert mounted["starting_chain_frontiers"][0]["missing_server_missions"] == 0


def test_missing_continuation_types_are_refined_by_automatic_flags(tmp_path, capsys):
    """Distinguish a known action type from a supported trigger combination."""
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tMisType\tLogicType\tAutoAccept\tAutoComit\tAutoAcceptTrigerType\n"
        "11\t0\t12\t2\t3\t0\t0\t1\n"
        "12\t0\t0\t2\t7\t1\t1\t1\n"
        "13\t0\t0\t2\t7\t0\t0\t1\n"
        "14\t0\t0\t2\t3\t1\t0\t1\n"
        "15\t0\t0\t2\t3\t1\t0\t11\n"
        "16\t0\t0\t2\t3\t0\t1\t1\n"
        "17\t0\t0\t2\t6\t0\t1\t1\n"
        "18\t0\t0\t2\t3\t1\t1\t1\n"
        "19\t0\t0\t2\t5\t0\t0\t1\n"
        "20\t1\t0\t2\t3\t0\t0\t1\n"
        "21\t0\t0\t2\t7\t1\t0\t1\n"
        "22\t0\t0\t2\t13\t0\t0\t1\n",
        encoding="utf-8",
    )
    mission_chain_gaps(tmp_path, {11: SimpleNamespace(start_professions=(1,))})
    event = json.loads(capsys.readouterr().out)
    assert event["missing_server_continuation_types"] == {"candidate": 10}
    assert event["candidate_modes"] == {
        "manual": 3,
        "automatic_delivery": 1,
        "area_interaction": 1,
        "unsupported_trigger": 1,
        "unsupported_automatic": 1,
        "unsupported_turn_in": 1,
        "automatic_both": 2,
    }
    assert event["candidate_mode_examples"]["automatic_both"] == [12, 18]
    assert event["candidate_mode_examples"]["manual"] == [13, 19, 22]


def test_candidate_parent_coverage_counts_unique_missions_and_direct_links(tmp_path, capsys):
    """Distinguish direct links from missing parents and independent catalog entries.

    Args:
        tmp_path: Disposable local catalog.
        capsys: Captured preflight events.
    """
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tNextMisID1\tMisType\tLogicType\tAutoAccept\tAutoComit\n"
        "11\t0\t13\t13\t2\t3\t0\t0\n"
        "12\t1\t13\t14\t2\t3\t0\t0\n"
        "13\t0\t0\t0\t2\t3\t0\t0\n"
        "14\t0\t0\t0\t2\t3\t0\t0\n"
        "15\t0\t0\t0\t2\t3\t0\t0\n"
        "16\t0\t13\t17\t2\t3\t0\t0\n"
        "17\t0\t0\t0\t2\t7\t1\t1\n",
        encoding="utf-8",
    )
    mission_chain_gaps(tmp_path, {key: SimpleNamespace(start_professions=()) for key in (11, 16)})
    event = json.loads(capsys.readouterr().out)
    assert event["candidate_parent_counts"] == {
        "manual": {"configured": 1, "unconfigured": 1, "none": 1},
        "automatic_both": {"configured": 1},
    }
    assert event["candidate_direct_examples"] == {
        "manual": [{"mission_id": 13, "parents": [11, 16]}],
        "automatic_both": [{"mission_id": 17, "parents": [16]}],
    }


def test_side_routes_follow_client_links_and_stop_at_first_missing_server_step(tmp_path, capsys):
    """Report one shortest continuation across multiple contacts and client cycles.

    Args:
        tmp_path: Isolated catalog directory.
        capsys: Captured profile diagnostics.
    """
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tNextMisID1\n"
        "11\t0\t12\t0\n12\t0\t0\t0\n"
        "21\t0\t22\t23\n22\t1\t23\t24\n23\t1\t22\t25\n"
        "24\t0\t26\t0\n25\t0\t26\t0\n26\t0\t0\t0\n"
        "31\t0\t24\t12\n32\t0\t99\t0\n",
        encoding="utf-8",
    )
    missions = {key: SimpleNamespace(start_professions=()) for key in (31, 32, 21)}
    missions[11] = SimpleNamespace(start_professions=(1,))
    gaps = mission_chain_gaps(tmp_path, missions)
    event = json.loads(capsys.readouterr().out)
    assert event["server_missing"] == 4
    assert event["side_chain_missing"] == 2
    assert event["side_chain_examples"] == [[31, 24], [21, 23, 25]]
    assert any("missing server missions: 12" in gap for gap in gaps)
    assert any("missing catalog rows: 1, first IDs: 99" in gap for gap in gaps)


def test_catalog_comparison_separates_local_prerequisites_from_unused_links(tmp_path, capsys):
    """Report differences in direct links without treating the catalog as an admission rule.

    Args:
        tmp_path: Isolated catalog directory.
        capsys: Structured coverage output.
    """
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tNextMisID1\n"
        "11\t0\t12\t13\n12\t0\t14\t14\n13\t0\t14\t15\n14\t0\t0\t0\n15\t0\t0\t0\n",
        encoding="utf-8",
    )
    missions = {
        key: SimpleNamespace(start_professions=(), prerequisites=prerequisites)
        for key, prerequisites in [(11, ()), (12, (11,)), (13, (11,)), (14, (12,)), (15, (11,)), (19, (11,))]
    }
    assert not mission_chain_gaps(tmp_path, missions)
    event = json.loads(capsys.readouterr().out)
    assert event["prerequisite_difference_count"] == 2
    assert event["prerequisite_difference_examples"] == [
        {"mission_id": 14, "profile_only": [], "catalog_only": [13]},
        {"mission_id": 15, "profile_only": [11], "catalog_only": [13]},
    ]


def test_mission_coverage_groups_missing_server_entries(tmp_path, capsys):
    """Classify only missing server rows by their mounted mission and logic types."""
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tMisType\tLogicType\n"
        "11\t0\t12\t2\t5\n12\t1\t13\t2\t3\n13\t0\t14\t2\t3\n"
        "14\t0\t0\t2\t3\n15\t0\t0\t2\t5\n16\t0\t0\t5\t3\n",
        encoding="utf-8",
    )
    missions = {11: SimpleNamespace(start_professions=(1,))}
    mission_chain_gaps(tmp_path, missions)
    event = json.loads(capsys.readouterr().out)
    assert event["server_missing"] == 4
    assert event["candidate_modes"] == {"unknown": 3}
    assert event["starting_chain_frontiers"][0]["examples"] == [
        {"kind": "server_mission", "mission_id": 13, "path": [11, 12, 13], "mis_type": 2, "logic_type": 3}
    ]
    assert event["server_missing_by_type"] == [
        {"mis_type": 2, "logic_type": 3, "count": 2},
        {"mis_type": 2, "logic_type": 5, "count": 1},
        {"mis_type": 5, "logic_type": 3, "count": 1},
    ]


def test_starting_chain_frontiers_show_shortest_structural_examples(tmp_path, capsys):
    """Report each start and its professions, stopping at the first missing row or profile."""
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tNextClassMisID0\tNextMisID1\n"
        "1\t0\t3\t2\t5\n2\t1\t7\t1\t0\n3\t0\t7\t8\t0\n"
        "5\t1\t6\t0\t0\n6\t1\t7\t0\t0\n7\t0\t9\t0\t0\n"
        "9\t0\t0\t0\t0\n20\t0\t3\t0\t0\n30\t0\t0\t0\t0\n",
        encoding="utf-8",
    )
    missions = {
        20: SimpleNamespace(start_professions=(8,)),
        3: SimpleNamespace(start_professions=()),
        1: SimpleNamespace(start_professions=(4, 0)),
        30: SimpleNamespace(start_professions=(9,)),
    }
    assert mission_chain_gaps(tmp_path, missions) == [
        "CDN starting chains (4 configured, 9 catalog rows): missing catalog rows: 8",
        "CDN starting chains (4 configured, 9 catalog rows): missing server missions: 7",
        "CDN additional missing server missions: 1, first IDs: 9",
    ]
    event = json.loads(capsys.readouterr().out)
    assert event["starting_chain_frontiers"] == [
        {
            "start_mission_id": 1,
            "start_professions": [0, 4],
            "missing_catalog_rows": 1,
            "missing_server_missions": 1,
            "examples": [
                {"kind": "server_mission", "mission_id": 7, "path": [1, 2, 7]},
                {"kind": "catalog_row", "mission_id": 8, "path": [1, 3, 8]},
            ],
        },
        {
            "start_mission_id": 20,
            "start_professions": [8],
            "missing_catalog_rows": 1,
            "missing_server_missions": 1,
            "examples": [
                {"kind": "server_mission", "mission_id": 7, "path": [20, 3, 7]},
                {"kind": "catalog_row", "mission_id": 8, "path": [20, 3, 8]},
            ],
        },
        {
            "start_mission_id": 30,
            "start_professions": [9],
            "missing_catalog_rows": 0,
            "missing_server_missions": 0,
            "examples": [],
        },
    ]


def test_starting_chain_frontier_limits_examples_without_hiding_counts(tmp_path, capsys):
    """Keep the exact number of missing profiles with bounded deterministic path examples."""
    import json

    from pwm.config.acceptance import mission_chain_gaps

    ids = list(range(11, 23))
    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    rows = [
        ["Id", "IsClientMis", *(f"NextMisID{i}" for i in range(len(ids)))],
        ["1", "0", *map(str, reversed(ids))],
        *([str(key), "0", *("0" for _ in ids)] for key in ids),
    ]
    path.write_text("\n".join("\t".join(row) for row in rows), encoding="utf-8")
    (gap,) = mission_chain_gaps(tmp_path, {1: SimpleNamespace(start_professions=(0,))})
    assert gap.endswith("missing server missions: " + ", ".join(map(str, ids)))
    (frontier,) = json.loads(capsys.readouterr().out)["starting_chain_frontiers"]
    assert frontier["missing_catalog_rows"] == 0
    assert frontier["missing_server_missions"] == len(ids)
    assert frontier["examples"] == [{"kind": "server_mission", "mission_id": key, "path": [1, key]} for key in ids[:10]]


@pytest.mark.parametrize("row", ["0", "0\t\t0\t2\t3", "0\tbad\t0\t2\t3", "1\t12\tbad\t2\t3", "0\t12\t0\t2\tbad"])
def test_malformed_mission_row_reports_source_line(tmp_path, row):
    """Report damaged rows with reordered columns without echoing raw cell contents."""
    from pwm.config.mission_catalog import read_mission_links

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "IsClientMis\tId\tNextMisID0\tMisType\tLogicType\n"
        "flag\tidentifier\tlink\ttype\tlogic\n0\t11\t0\t2\t3\n" + row + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"Invalid mission links .*MisBase_JD\.txt:4$") as caught:
        read_mission_links(tmp_path)
    assert "bad" not in str(caught.value)


@pytest.mark.parametrize("change", ["mismatch", "missing", "duplicate", "truncated"])
def test_mission_coverage_rejects_ambiguous_types(tmp_path, change):
    """Require agreement when catalogued mission types are available."""
    from pwm.config.acceptance import mission_chain_gaps

    source = "Id\tIsClientMis\tNextMisID0\tMisType\tLogicType\n11\t0\t0\t2\t3\n"
    changed = {
        "mismatch": source.replace("2\t3", "2\t5"),
        "missing": source.replace("\tLogicType", "").replace("\t3\n", "\n"),
        "duplicate": source.replace("LogicType", "MisType"),
        "truncated": source.replace("\t3\n", "\n"),
    }[change]
    for language, data in (("EN", source), ("FR", changed)):
        path = tmp_path / "UpdateResPackage/ResData" / language / "Table/MisBase_JD.txt"
        path.parent.mkdir(parents=True)
        path.write_text(data, encoding="utf-8")
    with pytest.raises(ValueError, match="mission link"):
        mission_chain_gaps(tmp_path, {})


@pytest.mark.parametrize("configured", [None, 150000, 150220])
def test_preflight_validates_mission_reward_items(configured):
    """Identify a missing reward before a player can accept the mission."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    quest = {
        "mission_id": 7115,
        "scene_class": 11,
        "npc": {"data_id": 123, "position": [0, 0, 0], "radius": 2},
        "action": {"complete_on_accept": True},
        "items": [{"item_id": 150220, "quantity": 6}],
    }
    bag = BagProfile(10, {configured: BagItem(99, True)}) if configured else None
    if configured == 150220:
        acceptance_gaps(scene, {"quest": quest, "bag": bag})
    else:
        with pytest.raises(ValueError, match="Mission reward item.*150220.*7115"):
            acceptance_gaps(scene, {"quest": quest, "bag": bag})


def test_commented_mission_rows_do_not_enter_the_catalog(tmp_path):
    """Ignore disabled rows even when their other columns form a valid quest."""
    from pwm.config.mission_catalog import read_mission_links

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\nidentifier\tflag\tlink\n11\t0\t0\n#12\t0\t13\n#heading\n",
        encoding="utf-8",
    )
    assert set(read_mission_links(tmp_path)) == {11}


def test_orphan_targets_outside_starting_chains(tmp_path, capsys):
    """Count each missing successor once even with complete server coverage."""
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tNextClassMisID0\n1\t0\t0\t-1\n2\t1\t8\t7\n3\t0\t7\t0\n",
        encoding="utf-8",
    )
    missions = {key: SimpleNamespace(start_professions=(1,) if key == 1 else ()) for key in (1, 3)}
    assert mission_chain_gaps(tmp_path, missions) == ["CDN additional missing catalog rows: 2, first IDs: 7, 8"]
    event = json.loads(capsys.readouterr().out)
    assert event["missing_link_targets"] == 2
    assert event["server_missing"] == 0


@pytest.mark.parametrize("configured", [True, False])
def test_complete_start_chain_does_not_hide_unrelated_missions(tmp_path, configured):
    """Check all mounted server rows without requiring client-only missions."""
    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\n1\t0\t2\n2\t1\t-1\n" + "".join(f"{key}\t0\t-1\n" for key in range(25, 10, -1)),
        encoding="utf-8",
    )
    missions = {1: SimpleNamespace(start_professions=(1,))}
    if configured:
        missions.update({key: SimpleNamespace(start_professions=()) for key in range(11, 26)})
    gaps = mission_chain_gaps(tmp_path, missions)
    if configured:
        assert not gaps
    else:
        (gap,) = gaps
        assert gap == "CDN additional missing server missions: 15, first IDs: 11, 12, 13, 14, 15, 16, 17, 18, 19, 20"


@pytest.mark.parametrize("change", ["matching", "numeric_spelling", "mismatch", "duplicate", "absent"])
def test_scene_coverage_distinguishes_sources_from_instances(tmp_path, change, capsys):
    """Explain every routing row without promoting copies to live scenes.

    Args:
        tmp_path: Isolated routing tables.
        change: Variation of the localized metadata.
        capsys: Captured acceptance events.
    """
    import json

    from pwm.config.acceptance import acceptance_gaps

    scene = SimpleNamespace(class_id=11, start_professions=(), player_data_ids={})
    table = (
        "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\n"
        "11\t1\t1\t0\t11\t0\n"
        "38\t1\t1\t0\t38\t0\n"
        "41\t1\t1\t0\t11\t0\n"
        "52\t1\t1\t72\t52\t0\n"
        "53\t1\t0\t0\t53\t1\n"
        "60\t1\t1\t0\t60\t-1\n"
        "61\t3\t1\t0\t61\t0\n"
    )
    if change != "absent":
        for language in ("EN", "FR"):
            path = tmp_path / "UpdateResPackage/ResData" / language / "Table/SceneClass_JD.txt"
            path.parent.mkdir(parents=True)
            data = table
            if language == "FR" and change == "mismatch":
                data = data.replace("38\t0\n", "11\t0\n")
            if language == "FR" and change == "numeric_spelling":
                data = data.replace("38\t1\t1\t0\t38\t0", "038\t01\t+1\t00\t038\t+0")
            if change == "duplicate":
                data += "11\t1\t1\t0\t11\t0\n"
            path.write_text(data, encoding="utf-8")
    if change in {"duplicate", "mismatch"}:
        with pytest.raises(ValueError, match="SceneClass"):
            acceptance_gaps(scene, {}, scene_root=tmp_path)
        return
    gaps = acceptance_gaps(scene, {}, scene_root=tmp_path)
    assert ("Missing SceneClass for mounted scene coverage" in gaps) is (change == "absent")
    events = map(json.loads, capsys.readouterr().out.splitlines())
    (event,) = (r for r in events if r["event"] == "acceptance_scene_coverage")
    if change == "absent":
        assert event["state"] == "missing"
        return
    assert event["catalog_rows"] == 7
    assert event["routing_counts"] == {
        "local_source": 2,
        "derived": 1,
        "copy": 1,
        "not_original_world": 1,
        "other_block": 1,
        "other_type": 1,
    }
    assert event["registered_by_route"] == {"local_source": 1}
    assert event["unregistered_examples"]["derived"] == [41]
    assert event["unregistered_examples"]["copy"] == [52]
    assert event["unregistered_examples"]["local_source"] == [38]
    assert event["copy_rows"] == 1
    assert event["local_sources"] == 2
    assert event["unconfigured_sources"] == [38]


@pytest.mark.parametrize(
    ("copy_reference", "as_copy", "conflict"), [(0, False, False), (72, True, False), (0, True, True)]
)
def test_mission_copy_template_does_not_cover_a_permanent_source(tmp_path, capsys, copy_reference, as_copy, conflict):
    """Distinguish a registered map profile from its on-demand mission use."""
    import json
    import struct

    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene
    from pwm.game.navigation import PoleGrid

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/SceneClass_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\n"
        "11\t1\t1\t0\t11\t0\n"
        f"38\t1\t1\t{copy_reference}\t38\t0\n",
        encoding="utf-8",
    )
    spawn = (0.25, 2.5, 0.25)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + cell * 2)
    source, destination = (
        Scene(key, spawn, ground=ground, require_ground_contact=True, recovery_point=spawn) for key in (11, 38)
    )
    action = (
        {"copy_scene": {"scene_class": 38, "min_level": 1, "profession": 0, "excluded_missions": []}}
        if as_copy
        else {"complete_on_accept": True}
    )
    mission = {
        "mission_id": 17,
        "scene_class": 11,
        "npc": {"data_id": 6, "position": list(spawn), "radius": 1},
        "action": action,
    }
    gaps = acceptance_gaps(source, {"extra_scenes": [destination], "quest": mission}, scene_root=tmp_path)
    assert ("Local source scene 38 is configured as a mission copy template" in gaps) is conflict
    events = map(json.loads, capsys.readouterr().out.splitlines())
    (event,) = (r for r in events if r["event"] == "acceptance_scene_coverage")
    assert event["mission_copy_templates"] == ([38] if as_copy else [])
    assert event["local_sources_as_copy_templates"] == ([38] if conflict else [])


@pytest.mark.parametrize("route", ["practice", "group", "group_floor"])
@pytest.mark.parametrize("local_source", [False, True])
def test_admission_template_does_not_cover_a_permanent_source(tmp_path, capsys, route, local_source):
    """Report each configured visit or practice destination independently of permanent maps."""
    import json
    import struct

    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene
    from pwm.game.navigation import PoleGrid

    spawn = (0.25, 2.5, 0.25)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + cell * 2)
    terrain = {"ground": ground, "require_ground_contact": True, "recovery_point": spawn}
    if route == "practice":
        primary = Scene(11, spawn, practice_admission={"scene_class": 38, "role_ids": [1, 2]}, **terrain)
        extra = [Scene(38, spawn, **terrain)]
        candidate = 38
    else:
        floors = [38] if route == "group_floor" else []
        primary = Scene(6, spawn, phoenix_readiness=True, party_instance_size=3, party_floors=floors, **terrain)
        extra = [Scene(key, spawn, exit_to=6, **terrain) for key in (43, *floors)]
        candidate = 38 if floors else 43
    path = tmp_path / "UpdateResPackage/ResData/EN/Table/SceneClass_JD.txt"
    path.parent.mkdir(parents=True)
    rows = f"{primary.class_id}\t1\t1\t0\t{primary.class_id}\t0\n"
    for profile in extra:
        key = profile.class_id
        reference = 0 if local_source and key == candidate else 72
        rows += f"{key}\t1\t1\t{reference}\t{key}\t0\n"
    path.write_text("Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\n" + rows)
    gaps = acceptance_gaps(primary, {"extra_scenes": extra}, scene_root=tmp_path)
    label = "practice admission" if route == "practice" else "group visit"
    assert (f"Local source scene {candidate} is configured as a {label} template" in gaps) is local_source
    events = map(json.loads, capsys.readouterr().out.splitlines())
    (event,) = (r for r in events if r["event"] == "acceptance_scene_coverage")
    assert event["practice_admission_templates"] == ([38] if route == "practice" else [])
    assert event["group_visit_templates"] == {"practice": [], "group": [43], "group_floor": [38, 43]}[route]
    assert event["local_sources_as_admission_templates"] == ([candidate] if local_source else [])


def test_scene_coverage_lists_unselected_derivative_sources(tmp_path, capsys):
    """Distinguish optional local variants from aliases with unavailable sources."""
    import json

    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene

    header = "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\n"
    rows = [
        (11, 1, 1, 0, 11, 0),
        (12, 1, 1, 0, 12, 0),
        (13, 1, 1, 0, 13, 5),
        (14, 1, 1, 7, 14, 0),
        *[(key, 1, 1, 0, 11, 0) for key in range(50, 62)],
        (62, 1, 1, 0, 12, 0),
        (63, 1, 1, 0, 99, 0),
        (64, 1, 1, 0, 13, 0),
        (65, 1, 1, 0, 14, 0),
        (66, 1, 1, 0, 50, 0),
        (67, 1, 1, 0, 11, 7),
        (68, 1, 1, 0, 11, 0),
        (69, 1, 1, 0, 11, 0),
    ]
    path = tmp_path / "UpdateResPackage/ResData/EN/Table/SceneClass_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(header + "".join("\t".join(map(str, row)) + "\n" for row in rows))
    scene, selected, home = (Scene(key, (0, 0, 0)) for key in (11, 68, 69))
    gaps = acceptance_gaps(scene, {"extra_scenes": [selected], "home_scene": home}, scene_root=tmp_path)
    assert [gap for gap in gaps if "local source scene" in gap] == ["Missing local source scene 12"]
    events = map(json.loads, capsys.readouterr().out.splitlines())
    (event,) = (r for r in events if r["event"] == "acceptance_scene_coverage")
    assert len(event["unregistered_examples"]["derived"]) == 10
    derivatives = event["unselected_derivatives"]
    assert [entry["class_id"] for entry in derivatives] == list(range(50, 68))
    assert [
        (entry["source_class_id"], entry["source_route"], entry["selection_reason"], entry["source_registered"])
        for entry in derivatives
    ] == [
        *[(11, "local_source", "local_source", True) for _ in range(12)],
        (12, "local_source", "local_source", False),
        (99, None, "missing_source", False),
        (13, "other_block", "nonlocal_source", False),
        (14, "copy", "nonlocal_source", False),
        (50, "derived", "nonlocal_source", False),
        (11, "local_source", "other_block", True),
    ]


def test_mounted_acceptance_requires_verified_recovery_on_every_configured_scene(tmp_path):
    """Report unverified public, additional and home scenes before opening a mounted world.

    Args:
        tmp_path: Isolated routing table directory.
    """
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/SceneClass_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\n"
        "11\t1\t1\t0\t11\t0\n38\t1\t1\t0\t38\t0\n",
        encoding="utf-8",
    )
    scene, extra, home = (Scene(key, (0, 0, 0)) for key in (11, 38, 999))
    options = {"extra_scenes": [extra], "home_scene": home}
    gaps = acceptance_gaps(scene, options, scene_root=tmp_path)
    assert "Missing local source scene 38" not in gaps
    assert [gap for gap in gaps if "unverified recovery" in gap] == [
        f"Scene {key}: unverified recovery without require_ground_contact" for key in (11, 38, 999)
    ]
    assert not any("unverified recovery" in gap for gap in acceptance_gaps(scene, options))


@pytest.mark.parametrize("home_id", [11, 38, 999])
def test_scene_coverage_checks_private_template_separately(tmp_path, capsys, home_id):
    """Report even unlisted homes without merging private and regular scene IDs."""
    import json

    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/SceneClass_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\n"
        "11\t1\t1\t0\t11\t0\n38\t1\t1\t0\t38\t0\n",
        encoding="utf-8",
    )
    scene = Scene(11, (0, 0, 0))
    options = {"home_scene": Scene(home_id, (0, 0, 0))}
    if home_id == scene.class_id:
        with pytest.raises(ValueError, match="separate scene"):
            acceptance_gaps(scene, options, scene_root=tmp_path)
        return
    gaps = acceptance_gaps(scene, options, scene_root=tmp_path)
    assert "Missing local source scene 38" in gaps
    events = map(json.loads, capsys.readouterr().out.splitlines())
    (event,) = (r for r in events if r["event"] == "acceptance_scene_coverage")
    assert event["home_template"] == home_id
    assert event["outside_catalog"] == ([999] if home_id == 999 else [])
    assert event["unconfigured_sources"] == [38]


@pytest.mark.parametrize(
    ("bad_row", "line"),
    [
        ("identifier\tflag\tlink\nbad\tbad\t0", 3),
        ("identifier\tflag\tlink\nother\tdescription\ttext", 3),
        ("# note\nidentifier\tflag\tlink\nbad\tbad\t0", 4),
        ("bad\tbad\t0", 2),
        ("11\t0\t0\textra", 2),
    ],
)
def test_mission_table_cannot_hide_a_damaged_record(tmp_path, bad_row, line):
    """Distinguish a single description row from malformed data.

    Args:
        tmp_path: Temporary resource mount.
        bad_row: Invalid prefix before the first valid record.
        line: Physical line of the damaged record in the file.
    """
    from pwm.config.mission_catalog import read_mission_links

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(f"Id\tIsClientMis\tNextMisID0\n{bad_row}\n12\t0\t0\n", encoding="utf-8")
    with pytest.raises(ValueError, match=rf"Invalid mission links .*MisBase_JD\.txt:{line}$"):
        read_mission_links(tmp_path)


@pytest.mark.parametrize(("localized", "issue"), [("11\t0\t7", "changed"), ("12\t0\t0", "extra"), ("", "missing")])
def test_mission_table_disagreement_names_the_file_and_record(tmp_path, localized, issue):
    """Locate a mismatch across languages without disclosing row contents.

    Args:
        tmp_path: Temporary resource mount.
        localized: Replacement for the reference record in the second language.
        issue: Expected diagnostic category.
    """
    from pwm.config.mission_catalog import read_mission_links

    for language, data in (("EN", "11\t0\t0"), ("FR", localized)):
        path = tmp_path / f"UpdateResPackage/ResData/{language}/Table/MisBase_JD.txt"
        path.parent.mkdir(parents=True)
        path.write_text(f"Id\tIsClientMis\tNextMisID0\n# description\n{data}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Inconsistent mission links") as error:
        read_mission_links(tmp_path)
    assert str(path) in str(error.value)
    assert f"{issue} ID {12 if issue == 'extra' else 11}" in str(error.value)
    if issue != "missing":
        assert f"{path}:3" in str(error.value)


@pytest.mark.parametrize(
    ("change", "missing"),
    [
        ({"npc": {"scene_class": 3, "data_id": 5, "position": [0, 0, 0], "radius": 2}}, 3),
        ({"turn_in_npc": {"scene_class": 4, "data_id": 6, "position": [0, 0, 0], "radius": 2}}, 4),
        ({"action": {"copy_scene": {"scene_class": 5, "min_level": 1, "profession": 1, "excluded_missions": []}}}, 5),
        (
            {
                "action": {"position": [0, 0, 0], "radius": 0.5, "requires_interaction": True},
                "turn_in_on_interaction": True,
                "enter_scene_on_turn_in": 6,
            },
            6,
        ),
        ({}, None),
    ],
)
def test_preflight_reports_unregistered_quest_scenes(change, missing):
    """Reject references to unavailable maps even when the quest itself is configured.

    Args:
        change: Quest fields that override the registered map.
        missing: Expected unavailable scene ID, or None for a valid route.
    """
    from pwm.config.acceptance import acceptance_gaps

    scene = SimpleNamespace(class_id=1, player_data_ids={}, start_professions=())
    mission = {
        "mission_id": 17,
        "scene_class": 1,
        "npc": {"data_id": 5, "position": [0, 0, 0], "radius": 2},
        "turn_in_npc": {"data_id": 6, "position": [0, 0, 0], "radius": 2},
        "action": {"position": [0, 0, 0], "radius": 0.5},
        **change,
    }
    gaps = acceptance_gaps(scene, {"quest": mission})
    expected = [] if missing is None else [f"Mission 17: missing registered scene {missing}"]
    assert [gap for gap in gaps if gap.startswith("Mission 17:")] == expected


def test_profession_frontiers_choose_a_compatible_branch_and_keep_unknown_client_steps(tmp_path, capsys):
    """Keep structural coverage while finding paths consistent with known profession gates."""
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tNextClassMisID0\n"
        "1\t0\t2\t3\n2\t0\t4\t5\n3\t0\t6\t-1\n4\t0\t-1\t-1\n5\t0\t-1\t-1\n6\t1\t4\t-1\n"
    )
    missions = {
        1: SimpleNamespace(start_professions=(0, 1)),
        2: SimpleNamespace(start_professions=(), copy_scene=SimpleNamespace(allowed_professions=(0,))),
        3: SimpleNamespace(start_professions=(), client_accept=SimpleNamespace(allowed_professions=(1,))),
    }
    gaps = mission_chain_gaps(tmp_path, missions)
    assert len(gaps) == 1 and gaps[0].endswith("missing server missions: 4, 5")
    event = json.loads(capsys.readouterr().out)
    assert event["starting_chain_frontiers"][0]["examples"][0]["path"] == [1, 2, 4]
    first, second = event["starting_chain_profession_frontiers"]
    assert first["start_professions"] == [0] and second["start_professions"] == [1]
    assert first["missing_server_missions"] == 2
    assert first["examples"][0]["unconfigured_client_missions"] == []
    assert second["missing_server_missions"] == 1
    assert second["examples"] == [
        {
            "kind": "server_mission",
            "mission_id": 4,
            "path": [1, 3, 6, 4],
            "unconfigured_client_missions": [6],
        }
    ]


def test_configured_route_frontier_stops_at_an_unreachable_authored_merge(tmp_path, capsys):
    """Report a known prerequisite blocker before a later unconfigured server mission.

    Args:
        tmp_path: Isolated catalog directory.
        capsys: Captured profile diagnostics.
    """
    import json

    from pwm.config.acceptance import mission_chain_gaps
    from pwm.game.global_missions import parse_missions

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tIsClientMis\tNextMisID0\tNextClassMisID0\n"
        "1\t0\t2\t3\n2\t0\t4\t-1\n3\t1\t4\t-1\n4\t0\t5\t-1\n5\t0\t-1\t-1\n"
    )
    contact = {"data_id": 77, "position": [0, 0, 0], "radius": 1}
    missions = parse_missions(
        [
            {
                "mission_id": 1,
                "scene_class": 1,
                "npc": None,
                "start_professions": [0, 1],
                "turn_in_npc": contact,
                "action": {"complete_on_accept": True},
            },
            {
                "mission_id": 2,
                "scene_class": 1,
                "npc": contact,
                "prerequisite_id": 1,
                "action": {"copy_scene": {"scene_class": 2, "min_level": 1, "profession": 0, "excluded_missions": []}},
            },
            {
                "mission_id": 4,
                "scene_class": 1,
                "npc": contact,
                "prerequisite_id": 2,
                "action": {"complete_on_accept": True},
            },
        ]
    )
    gaps = mission_chain_gaps(tmp_path, missions)
    assert len(gaps) == 1 and gaps[0].endswith("missing server missions: 5")
    event = json.loads(capsys.readouterr().out)
    first, second = event["starting_chain_profession_frontiers"]
    assert first["examples"][0]["path"] == [1, 2, 4, 5]
    assert second["examples"][0]["path"] == [1, 3, 4, 5]
    first, second = event["starting_chain_configured_route_frontiers"]
    assert first["start_professions"] == [0] and second["start_professions"] == [1]
    assert first["missing_server_missions"] == 1 and first["missing_configured_routes"] == 0
    assert second["missing_server_missions"] == 0 and second["missing_configured_routes"] == 1
    assert second["examples"] == [
        {
            "kind": "configured_route",
            "mission_id": 4,
            "path": [1, 3, 4],
            "prerequisites": [2],
            "unconfigured_client_missions": [3],
        }
    ]


@pytest.mark.parametrize(
    ("policy", "quantities", "fits"),
    [
        ("bag", [(101, 20)], True),
        ("bag", [(101, 21)], False),
        ("mail", [(101, 21)], False),
        ("bag_or_mail", [(101, 21)], False),
        ("bag", [(101, 11), (102, 1)], False),
        ("mail", [(101, 11), (102, 1)], True),
        ("bag_or_mail", [(101, 11), (102, 1)], True),
        ("bag", [(101, 11), (101, 9)], True),
        ("bag", [(101, 11), (101, 10)], False),
        ("bag_or_mail", [(101, 11), (101, 10)], True),
    ],
)
def test_preflight_validates_mission_reward_delivery_capacity(policy, quantities, fits):
    """Reject permanent delivery failures even when every reward item exists."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.config.models import Economy
    from pwm.game.global_inventory import BagItem, BagProfile

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    quest = {
        "mission_id": 17,
        "scene_class": 11,
        "npc": {"data_id": 123, "position": [0, 0, 0], "radius": 2},
        "action": {"complete_on_accept": True},
        "items": [{"item_id": key, "quantity": quantity} for key, quantity in quantities],
    }
    bag = BagProfile(2, {101: BagItem(10, True), 102: BagItem(10, True)})
    options = {"quest": quest, "bag": bag}
    economy = Economy(delivery={"reward": policy})
    if fits:
        acceptance_gaps(scene, options, economy=economy)
    else:
        with pytest.raises(ValueError, match="Mission reward.*17"):
            acceptance_gaps(scene, options, economy=economy)


@pytest.mark.parametrize(
    ("target_id", "exit_to", "missing"),
    [(None, 11, "target 7002"), (7001, 11, "target 7002"), (7002, 12, "return to scene 11"), (7002, 11, None)],
)
def test_preflight_checks_copy_victory_before_starting_the_world(target_id, exit_to, missing):
    """Report a broken battle route even when no mission needs dropped items.

    Args:
        target_id: Configured enemy, or None to omit the combat profile.
        exit_to: Return scene selected by the operator.
        missing: Expected diagnostic fragment for a broken route.
    """
    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene, SceneNpc

    position = (0.25, 2.5, 0.25)
    source = Scene(11, position)
    trial = Scene(185, position, exit_to=exit_to, npcs=tuple(SceneNpc(i, 6292, position, 1, 3) for i in (7001, 7002)))
    quest = {
        "mission_id": 713,
        "scene_class": 11,
        "npc": {"data_id": 5657, "position": list(position), "radius": 2},
        "action": {
            "copy_scene": {
                "scene_class": 185,
                "min_level": 1,
                "profession": 4,
                "excluded_missions": [],
                "defeat_targets": [7002],
                "return_position": list(position),
            }
        },
    }
    options = {"extra_scenes": (trial,), "quest": quest}
    if target_id is not None:
        options["combat"] = {
            "attacks": [
                {"profession": 4, "skill_id": 42001, "min_level": 1, "damage": 10, "radius": 2.5, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 185, "server_id": target_id, "hp": 10, "requires_mission": 713}],
        }
    gaps = [gap for gap in acceptance_gaps(source, options) if "mission 713" in gap]
    if missing is None:
        assert not gaps
    else:
        assert len(gaps) == 1 and missing in gaps[0]


@pytest.mark.parametrize(
    ("action", "issue"),
    [
        (None, "missing mission 7622"),
        ({"complete_on_accept": True}, "mission 7622 completes on acceptance"),
        ({"position": [0.75, 2.5, 0.25], "radius": 0.2}, None),
    ],
)
def test_portal_needs_a_mission_that_can_remain_accepted(action, issue):
    """Check the gate required for an actual portal request before opening a listener.

    Args:
        action: Objective of the configured gate mission, if present.
        issue: Expected diagnostic fragment, or None for a usable gate.
    """
    import struct

    from pwm.config.acceptance import acceptance_gaps
    from pwm.game.global_game import Scene
    from pwm.game.navigation import PoleGrid

    start, end = [0.25, 2.5, 0.25], [0.75, 2.5, 0.25]
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + cell * 2)
    scene = Scene(
        9011,
        tuple(start),
        ground=ground,
        require_ground_contact=True,
        mission_portal={"portal_id": 17, "mission_id": 7622, "source": start, "radius": 0.2, "destination": end},
    )
    quest = {
        "scene_class": 9011,
        "mission_id": 7622,
        "npc": {"data_id": 602, "position": start, "radius": 0.2},
        "action": action,
    }
    gaps = acceptance_gaps(scene, {"quest": quest if action else None})
    assert [gap for gap in gaps if "portal 17" in gap] == ([] if issue is None else [f"Scene 9011 portal 17: {issue}"])


@pytest.mark.parametrize(
    ("type_pair", "category"),
    [
        (None, "unknown"),
        ((2, 2), "candidate"),
        ((2, 3), "candidate"),
        ((2, 6), "candidate"),
        ((2, 7), "candidate"),
        ((2, 12), "candidate"),
        ((2, 14), "unsupported"),
        ((2, 13), "candidate"),
        ((1, 3), "unsupported"),
        ((3, 2), "unsupported"),
        ((4, 2), "unsupported"),
        ((2, 5), "candidate"),
        ((4, 5), "candidate"),
        ((3, 3), "candidate"),
    ],
)
def test_missing_server_continuations_only_report_type_candidates(tmp_path, capsys, type_pair, category):
    """Distinguish unknown types and client-only actions from server rule candidates.

    Args:
        tmp_path: Isolated catalog directory.
        capsys: Captured profile diagnostics.
        type_pair: Optional mission and objective types.
        category: Expected classification for a missing server continuation.
    """
    import json

    from pwm.config.acceptance import mission_chain_gaps

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    path.parent.mkdir(parents=True)
    suffix = "\tMisType\tLogicType" if type_pair else ""
    fields = f"\t{type_pair[0]}\t{type_pair[1]}" if type_pair else ""
    path.write_text(
        f"Id\tIsClientMis\tNextMisID0{suffix}\n1\t0\t2{fields}\n2\t1\t3{fields}\n3\t0\t4{fields}\n4\t0\t0{fields}\n"
    )
    missions = {1: SimpleNamespace(start_professions=(1,))}
    gaps = mission_chain_gaps(tmp_path, missions)
    event = json.loads(capsys.readouterr().out)
    assert event["server_missing"] == 2
    assert event["missing_server_continuation_types"] == {category: 2}
    assert event["starting_chain_frontiers"][0]["examples"][0]["mission_id"] == 3
    assert any("missing server missions: 3" in gap for gap in gaps)


@pytest.mark.parametrize(
    ("waves", "blocked"),
    [
        ([], False),
        ([[7001, 7002]], False),
        ([[7001], [7002]], False),
        ([[7002], [7001]], True),
        ([[7002]], True),
        ([[]], True),
        ([[7002], [7001, 7002]], False),
    ],
)
def test_scripted_victory_needs_a_visible_path_through_earlier_waves(waves, blocked):
    """Check transitive enemy prerequisites in the order the player sees them.

    Args:
        waves: Actor IDs visible during each event before the final fight.
        blocked: Whether the final target is unreachable.
    """
    from pwm.game.global_combat import copy_victory_gaps, parse_combat
    from pwm.game.global_game import Scene, SceneNpc
    from pwm.game.global_missions import parse_missions

    position = (0.25, 2.5, 0.25)
    trial = Scene(185, position, exit_to=11, npcs=tuple(SceneNpc(i, 6292, position, 1, 3) for i in (7001, 7002, 7003)))
    copy = {
        "scene_class": 185,
        "min_level": 1,
        "profession": 4,
        "excluded_missions": [],
        "defeat_targets": [7003],
        "return_position": list(position),
    }
    if waves:
        copy["events"] = [{"story": 10 + i, "npcs": actors} for i, actors in enumerate(waves)]
    missions = parse_missions(
        {
            "mission_id": 713,
            "scene_class": 11,
            "npc": {"data_id": 5657, "position": list(position), "radius": 2},
            "action": {"copy_scene": copy},
        }
    )
    combat = {
        "attacks": [
            {"profession": 4, "skill_id": 42001, "min_level": 1, "damage": 10, "radius": 2.5, "cooldown_ms": 1000}
        ],
        "targets": [
            {
                "scene_class": 185,
                "server_id": enemy,
                "hp": 10,
                "requires_mission": 713,
                "requires_defeated": [] if enemy == 7001 else [enemy - 1],
            }
            for enemy in (7003, 7002, 7001)
        ],
    }
    _, targets, _ = parse_combat(combat, {185: trial}, missions)
    gaps = copy_victory_gaps(missions[713], trial, targets)
    if blocked:
        assert len(gaps) == 1 and "mission 713" in gaps[0] and "unreachable target 7003" in gaps[0]
    else:
        assert gaps == []
