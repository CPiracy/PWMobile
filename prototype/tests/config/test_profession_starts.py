"""Check mounted profession data through the normal world loader."""

import json
import struct

import pytest

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options

HEADER = "Id\tDefaultSceneClassId\tDefaultScenePosX\tDefaultScenePosY\tDefaultScenePosZ\tDataId0\tDataId1\n"
ROWS = "0\t17\t0.25\t2.1\t0.25\t0\t31\n4\t18\t0.75\t4\t0.25\t41\t42\n"


@pytest.fixture
def world(tmp_path):
    """Prepare a two-city world with independent localization files."""
    for language in ("en", "fr"):
        directory = tmp_path / "UpdateResPackage" / "ResData" / language / "Table"
        directory.mkdir(parents=True)
        (directory / "ProfessionConfig_Com_JD.txt").write_text(HEADER + ROWS)
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    (tmp_path / "map.poles").write_bytes(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10, 2, 1) + floor * 2)
    (tmp_path / "test.bin").write_bytes(b"synthetic")
    path = tmp_path / "world.toml"
    path.write_text("""
[scenario.inputs]
profession_cdn_root = "."
send_mask_file = "test.bin"
[scenario.profiles.scene]
class_id = 17
spawn = "cdn"
ground_poles = "map.poles"
intro_cutscene = 301
[[scenario.profiles.extra_scene]]
class_id = 18
spawn = "cdn-surface"
ground_poles = "map.poles"
intro_cutscene = 302
""")
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(ConfigFiles.load([path])),
    )
    return args


@pytest.mark.parametrize("mounted", [False, True])
def test_recovery_preflight_and_fallback(world, tmp_path, mounted):
    """Report a missing timer and prefer the mounted duration over a TOML fallback."""
    from pwm.config.acceptance import acceptance_gaps

    world.game_scene["require_ground_contact"] = True
    world.game_scene["safe_point_fallback"] = [0.25, 2.5, 0.25]
    if mounted:
        for path in world.game_profession_cdn_root.rglob("ProfessionConfig_Com_JD.txt"):
            path.with_name("SkillXmlBase_JD.txt").write_text("Id\tSkillXmlID\tLoadTime\n9009\t9009\t2500\n")
    scene, options = game_options(world)
    assert any("SkillXmlBase" in gap for gap in acceptance_gaps(scene, options)) is not mounted
    path = tmp_path / "override.toml"
    path.write_text("[scenario]\nrecovery_cast_fallback_ms = 5750\n")
    overlay = resolve_scenario(ConfigFiles.load([path]))
    world.game_recovery_cast_fallback_ms = overlay["game_recovery_cast_fallback_ms"]
    scene, options = game_options(world)
    assert options["recovery_cast_ms"] == (2500 if mounted else 5750)
    assert not any("SkillXmlBase" in gap for gap in acceptance_gaps(scene, options))


def test_reload_profession_table(world):
    """Use updated starts and models on a second launch with unchanged TOML."""
    scene, options = game_options(world)
    (other,) = options["extra_scenes"]
    assert tuple(scene.spawn) == (0.25, 2.5, 0.25)
    assert scene.start_professions == (0,)
    assert scene.player_data_ids == {"0:0": 0, "0:1": 31}
    assert tuple(other.spawn) == (0.75, 2.5, 0.25)
    assert other.intro_cutscene == 302
    for table in world.game_profession_cdn_root.rglob("*.txt"):
        table.write_text(HEADER + ROWS.replace("0.25\t2.1", "0.75\t2.1").replace("31", "77"))
    updated, _ = game_options(world)
    assert updated.spawn[0] == 0.75
    assert updated.player_data_ids["0:1"] == 77
    assert scene.player_data_ids["0:1"] == 31


@pytest.mark.parametrize("change", ["different", "missing", "duplicate", "unmapped", "invalid", "manual", "height"])
def test_invalid_profession_world(world, change):
    """Reject ambiguous starts before opening a listener."""
    tables = sorted(world.game_profession_cdn_root.rglob("*.txt"))
    if change == "different":
        tables[0].write_text(HEADER + ROWS.replace("31", "88"))
    elif change == "manual":
        world.game_scene["start_professions"] = [5]
    elif change == "height":
        world.game_extra_scene[0]["spawn"] = "cdn"
    else:
        for path in tables:
            if change == "missing":
                path.unlink()
            elif change == "duplicate":
                path.write_text(HEADER + ROWS + ROWS)
            elif change == "invalid":
                path.write_text(HEADER + ROWS.replace("2.1", "nan"))
            else:
                path.write_text(HEADER + ROWS.replace("18", "19"))
    with pytest.raises(ValueError):
        game_options(world)


@pytest.mark.parametrize("catalog", ["valid", "missing", "no_fields", "empty", "outside"])
def test_recovery_source_per_scene(world, catalog, capsys):
    """Prefer a usable localized point and never change the normal spawn."""
    world.game_scene["require_ground_contact"] = True
    world.game_extra_scene[0]["require_ground_contact"] = True
    original, _ = game_options(world)
    world.game_scene["safe_point_fallback"] = [0.25, 2.5, 0.25]
    for path in world.game_profession_cdn_root.rglob("ProfessionConfig_Com_JD.txt"):
        if catalog == "missing":
            continue
        body = "Id\tSafe_x\tSafe_y\tSafe_z\n17\t0.75\t9\t0.25\n"
        if catalog == "no_fields":
            body = "Id\tType\n17\t1\n"
        elif catalog == "empty":
            body = "Id\tSafe_x\tSafe_y\tSafe_z\n17\t\t\t\n"
        elif catalog == "outside":
            body = body.replace("0.75", "10")
        path.with_name("SceneClass_JD.txt").write_text(body)
    assert not capsys.readouterr().out
    scene, options = game_options(world, report_recovery=True)
    reports = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    status = {"valid": "usable", "outside": "unusable"}.get(catalog, "missing")
    assert [(r["scene"], r["catalog"], r["source"]) for r in reports if r["event"] == "acceptance_recovery"] == [
        (17, status, "catalog" if catalog == "valid" else "fallback"),
        (18, "missing", "none"),
    ]
    assert scene.spawn == original.spawn
    assert scene.ground_profile == original.ground_profile
    assert scene.recovery_point == (0.75 if catalog == "valid" else 0.25, 2.5, 0.25)
    assert options["extra_scenes"][0].recovery_point is None
    from pwm.config.acceptance import acceptance_gaps

    errors = [gap for gap in acceptance_gaps(scene, options) if "safe_point_fallback" in gap]
    assert len(errors) == 1 and "Scene 18:" in errors[0]


@pytest.mark.parametrize(
    ("row", "has_point", "expected"),
    [
        (None, True, None),
        ("9008\t9008\t1250", True, None),
        ("9009\t9009\t1250", True, 1250),
        ("9009\t9009\t4321", True, 4321),
        ("9009\t9009\t1250", False, None),
    ],
)
def test_recovery_cast_time_follows_mounted_skill(world, row, has_point, expected):
    """Enable a valid mounted cast time only where at least one recovery point exists."""
    if has_point:
        world.game_scene["require_ground_contact"] = True
        world.game_scene["safe_point_fallback"] = [0.25, 2.5, 0.25]
    if row is not None:
        for path in world.game_profession_cdn_root.rglob("ProfessionConfig_Com_JD.txt"):
            path.with_name("SkillXmlBase_JD.txt").write_text("Id\tSkillXmlID\tLoadTime\n" + row + "\n")
    scene, options = game_options(world)
    assert (scene.recovery_point is not None) is has_point
    if expected is None:
        assert "recovery_cast_ms" not in options
    else:
        assert options["recovery_cast_ms"] == expected


@pytest.mark.parametrize(
    "rows",
    [
        ("9009\t9008\t1250",) * 2,
        ("9009\t9009\t0",) * 2,
        ("9009\t9009\t-1",) * 2,
        ("9009\t9009\t2147483648",) * 2,
        ("9009\t9009\t1.5",) * 2,
        ("9009\t9009\t",) * 2,
        ("9009\t9009\t1250", "9009\t9009\t1251"),
        ("9009\t9009\t1250", "9008\t9008\t1250"),
    ],
)
def test_recovery_cast_time_rejects_invalid_skill_data(world, rows):
    """Reject invalid or localized conflicting recovery skill data before startup."""
    world.game_scene["require_ground_contact"] = True
    world.game_scene["safe_point_fallback"] = [0.25, 2.5, 0.25]
    for path, row in zip(
        sorted(world.game_profession_cdn_root.rglob("ProfessionConfig_Com_JD.txt")), rows, strict=True
    ):
        path.with_name("SkillXmlBase_JD.txt").write_text("Id\tSkillXmlID\tLoadTime\n" + row + "\n")
    with pytest.raises(ValueError, match="SkillXmlBase|recovery cast"):
        game_options(world)


@pytest.mark.parametrize("fault", ["locale", "partial", "duplicate", "fallback"])
def test_invalid_recovery_data(world, fault):
    """Reject conflicting sources and unusable fallback coordinates."""
    world.game_scene["require_ground_contact"] = True
    world.game_scene["safe_point_fallback"] = [0.25, 2.5, 0.25]
    for index, path in enumerate(world.game_profession_cdn_root.rglob("ProfessionConfig_Com_JD.txt")):
        body = "Id\tSafe_x\tSafe_y\tSafe_z\n17\t0.75\t9\t0.25\n"
        if fault == "locale" and index:
            body = body.replace("0.75", "0.25")
        elif fault == "partial":
            body = body.replace("Safe_y", "Other")
        elif fault == "duplicate":
            body += "17\t0.75\t9\t0.25\n"
        elif fault == "fallback":
            world.game_scene["safe_point_fallback"] = [50, 2.5, 0.25]
            continue
        path.with_name("SceneClass_JD.txt").write_text(body)
    with pytest.raises(ValueError, match="SceneClass|safe_point_fallback"):
        game_options(world)


def test_inline_slide_grade(world, tmp_path):
    """Apply a stricter slope on only the configured scene.

    Args:
        world: Resolved two-map fixture.
        tmp_path: Temporary scenario directory.
    """
    path = tmp_path / "world.toml"
    original = path.read_text()
    path.write_text(original.replace("[scenario.profiles.scene]", "[scenario.profiles.scene]\nmax_slide_grade = 0.5"))
    scenario = resolve_scenario(ConfigFiles.load([path]))
    _, args = parse_options(
        [], database=":memory:", api_port=0, game_port=0, allow_registration=False, require_game=True, scenario=scenario
    )
    scene, options = game_options(args)
    assert scene.max_slide_grade == 0.5
    assert options["extra_scenes"][0].max_slide_grade == 1.0


def test_inline_recovery_for_home(world, tmp_path):
    """Load a private map fallback from TOML without inheriting another scene's point."""
    path = tmp_path / "world.toml"
    path.write_text(
        path.read_text()
        + """
[scenario.profiles.home_scene]
class_id = 19
spawn = [0.25, 2.5, 0.25]
ground_poles = "map.poles"
require_ground_contact = true
safe_point_fallback = [0.75, 2.5, 0.25]
"""
    )
    scenario = resolve_scenario(ConfigFiles.load([path]))
    _, args = parse_options(
        [], database=":memory:", api_port=0, game_port=0, allow_registration=False, require_game=True, scenario=scenario
    )
    scene, options = game_options(args)
    assert scene.recovery_point is None
    assert options["home_scene"].recovery_point == (0.75, 2.5, 0.25)
    for table in tmp_path.rglob("ProfessionConfig_Com_JD.txt"):
        table.with_name("SkillXmlBase_JD.txt").write_text("Id\tSkillXmlID\tLoadTime\n9009\t9009\t4321\n")
    _, options = game_options(args)
    assert options["recovery_cast_ms"] == 4321


@pytest.mark.parametrize("case", ["mounted", "minimal", "manual", "ambiguous", "missing", "translations"])
def test_discover_local_scenes(world, tmp_path, case):
    """Load only local primary classes and preserve the scene explicitly authored for a map."""
    maps = tmp_path / "SubResPackage/Map"
    maps.mkdir(parents=True)
    (tmp_path / "map.poles").rename(maps / "MyMap.poles")
    for profile in (world.game_scene, *world.game_extra_scene):
        profile["ground_poles"] = str(maps / "MyMap.poles")
    table = (
        "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\tScenePolesInfo"
        "\tEntry_x\tEntry_y\tEntry_z\tSafe_x\tSafe_y\tSafe_z\n"
    )
    for scene, kind, load, copy, source, block in (
        (17, 1, 1, 0, 17, 0),
        (18, 1, 1, 0, 18, 0),
        (19, 1, 1, 0, 19, 0),
        (20, 1, 1, 3, 20, 0),
        (21, 1, 1, 0, 19, 0),
        (22, 1, 1, 0, 22, 1),
        (23, 1, 0, 0, 23, 0),
        (24, 2, 1, 0, 24, 0),
    ):
        table += (
            f"{scene}\t{kind}\t{load}\t{copy}\t{source}\t{block}\t./Scene/mymap.poles"
            "\t0.75\t2.4\t0.25\t0.25\t2.5\t0.25\n"
        )
    for index, path in enumerate(tmp_path.rglob("ProfessionConfig_Com_JD.txt")):
        data = table.replace("0.75", "0.5") if case == "translations" and index else table
        if case in {"manual", "missing"}:
            data = data.replace("mymap.poles", "missing.poles")
        path.with_name("SceneClass_JD.txt").write_text(data)
    if case == "ambiguous":
        (maps / "MYMAP.poles").write_bytes(b"other")
        if len(list(maps.iterdir())) == 1:
            pytest.skip("Case-insensitive filesystem")
    if case == "mounted":
        world.game_home_scene = {"class_id": 25, "spawn": [1, 2, 3]}
    if case == "manual":
        world.game_extra_scene.append({"class_id": 19, "spawn": [1, 2, 3]})
    if case == "minimal":
        world.game_authored_scenes_only = True
    if case in {"translations", "missing", "ambiguous"}:
        with pytest.raises(ValueError, match="SceneClass|scene 19"):
            game_options(world)
        return
    scene, options = game_options(world)
    assert scene.class_id == 17 and scene.spawn[0] == 0.25
    extra = options["extra_scenes"]
    assert [s.class_id for s in extra] == ([18] if case == "minimal" else [18, 19])
    if case == "manual":
        assert tuple(extra[-1].spawn) == (1, 2, 3)
    elif case == "mounted":
        assert options["home_scene"].class_id == 25
        assert extra[-1].ground is scene.ground
        assert tuple(extra[-1].spawn) == (0.75, 2.5, 0.25)
        assert extra[-1].recovery_point == (0.25, 2.5, 0.25)
        assert extra[-1].start_professions == ()


def setup_starter_tables(world, tmp_path):
    """Start independent missions and share one guide per city without copying text."""
    import json

    for table in tmp_path.rglob("ProfessionConfig_Com_JD.txt"):
        table.write_text(
            HEADER.rstrip()
            + "\tXinShouMisId\n"
            + "".join(row + f"\t{mission}\n" for row, mission in zip(ROWS.splitlines(), (901, 972)))
        )
        table.with_name("MisBase_JD.txt").write_text(
            "Id\tMisType\tLogicType\tIsClientMis\tBonusID\n901\t2\t5\t0\t93\n972\t2\t5\t0\t93\n"
        )
        table.with_name("MisDictionary_JD.txt").write_text(
            "Id\tComitNpcSceneID\tComitNpcDataID\tComitPosX\tComitPosY\tComitPosZ\t"
            "TarNpcSceneID0\tTarPosX0\tTarPosY0\tTarPosZ0\n"
            "901\t17\t39\t1\t2\t3\t17\t0.25\t1.6\t0.25\n972\t18\t52\t7\t8\t9\t18\t0.75\t2.5\t0.25\n"
        )
        table.with_name("NpcAttr_JD.txt").write_text("Id\tLevel\tForceId\tDialogRadius\n39\t10\t1\t2\n52\t8\t1\t3\n")
    rewards = tmp_path / "rewards.json"
    rewards.write_text(json.dumps({"93": {"experience": 12, "silver": 11, "skill_soul": 3}}))
    world.game_starter_rewards = rewards
    return rewards


def test_starter_objectives_follow_the_profession_and_guide(world, tmp_path):
    """Supply the correct profession, terrain height and turn-in guide."""
    rewards = setup_starter_tables(world, tmp_path)
    scene, options = game_options(world)
    from pwm.game.global_missions import parse_missions

    quests = parse_missions(options["quest"])
    assert quests[901].start_professions == (0,)
    assert quests[972].start_professions == (4,)
    assert quests[901].experience == 12
    assert tuple(quests[901].action.position) == (0.25, 2.5, 0.25)
    assert scene.npcs[0].data_id == 39
    assert options["extra_scenes"][0].npcs[0].data_id == 52
    assert game_options(world)[0].npcs == scene.npcs
    rewards.write_text("{}")
    with pytest.raises(ValueError):
        game_options(world)


@pytest.mark.parametrize("change", ["localization", "height", "guide", "type", "chain"])
def test_starter_objectives_reject_invalid_data(world, tmp_path, change):
    """Reject inconsistent mission inputs before serving the world."""
    setup_starter_tables(world, tmp_path)
    for table in sorted(tmp_path.rglob("MisDictionary_JD.txt")):
        if change == "localization":
            table.write_text(table.read_text().replace("1.6", "1.7"))
            break
        if change == "height":
            table.write_text(table.read_text().replace("1.6", "0.5"))
        elif change == "guide":
            world.game_scene["npcs"] = [dict(server_id=99, data_id=39, position=[2, 2, 2], level=1, force=1)]
        elif change == "type":
            base = table.with_name("MisBase_JD.txt")
            base.write_text(base.read_text().replace("\t5\t", "\t9\t"))
        elif change == "chain":
            world.game_quest = {"mission_id": 901}
    with pytest.raises(ValueError):
        game_options(world)


def write_creation_flags(path, flags):
    """Add eligibility fields for both synthetic professions."""
    first, second = ROWS.splitlines()
    path.write_text(f"{HEADER.rstrip()}\tOpenCreate0\tOpenCreate1\tValidSex\n{first}\t{flags}\n{second}\t1\t0\t0\n")


@pytest.mark.parametrize(
    ("flags", "expected"),
    [("1\t1\t2", {(0, 0), (0, 1)}), ("0\t1\t2", {(0, 1)}), ("1\t1\t0", {(0, 0)}), ("0\t0\t1", set())],
)
def test_creation_flags_do_not_remove_saved_models(world, flags, expected):
    """Treat new character eligibility separately from rendering a saved role."""
    for path in world.game_profession_cdn_root.rglob("*.txt"):
        write_creation_flags(path, flags)
    primary, options = game_options(world)
    assert primary.player_data_ids == {"0:0": 0, "0:1": 31}
    assert options["creation_models"] == expected | {(4, 0)}


@pytest.mark.parametrize("flags", ["1\t2\t2", "1\t1\t3", "1\t\t0", "inconsistent", "partial"])
def test_invalid_or_inconsistent_creation_flags(world, flags):
    """Reject malformed or inconsistent availability across localized tables."""
    for index, path in enumerate(sorted(world.game_profession_cdn_root.rglob("*.txt"))):
        if flags == "partial":
            path.write_text(HEADER.rstrip() + "\tOpenCreate0\n" + ROWS)
        elif flags == "inconsistent":
            write_creation_flags(path, "1\t1\t2" if index else "1\t0\t0")
        else:
            write_creation_flags(path, flags)
    with pytest.raises(ValueError):
        game_options(world)


@pytest.mark.parametrize(
    ("route", "expected"),
    [({}, ()), ({"prerequisite_id": 901}, (901,)), ({"prerequisite_any_of": [901, 972]}, (901, 972))],
)
def test_authored_chain_follows_only_explicit_starters(world, tmp_path, route, expected):
    """Keep the original chain independent unless its author names a starter."""
    from pwm.game.global_missions import parse_missions

    setup_starter_tables(world, tmp_path)
    guide = dict(data_id=39, position=[1, 2, 3], radius=2)
    first = dict(scene_class=17, mission_id=4212, npc=guide, action=dict(position=[1, 2, 3], radius=1))
    world.game_quest = [dict(first, **route), dict(first, mission_id=4213)]
    missions = parse_missions(game_options(world)[1]["quest"])
    assert missions[4212].prerequisites == expected
    assert missions[4213].prerequisites == (4212,)
    assert world.game_quest[0] == dict(first, **route)
    world.game_quest = first
    assert not parse_missions(game_options(world)[1]["quest"])[4212].prerequisites
    world.game_quest = dict(first, mission_id=901)
    with pytest.raises(ValueError, match="Duplicate mission ID"):
        game_options(world)


def test_shared_terrain_is_reloaded_with_the_world(world):
    """Reuse a grid within one world but observe a terrain update on reload."""
    first, options = game_options(world)
    (other,) = options["extra_scenes"]
    assert first.ground is other.ground
    assert first.class_id != other.class_id and first.spawn != other.spawn

    path = world.game_profession_cdn_root / "map.poles"
    path.write_bytes(path.read_bytes().replace(struct.pack("<HH", 250, 200), struct.pack("<HH", 240, 200)))
    updated, options = game_options(world)
    assert updated.ground is options["extra_scenes"][0].ground
    assert updated.ground is not first.ground
    assert updated.spawn[1] == 2.4 and first.spawn[1] == 2.5


def test_external_scene_cache_distinguishes_relative_terrain_paths(world, tmp_path):
    """Resolve relative files per scene and avoid collisions between map directories."""
    from pwm.config.world import scenario_scene

    grids = {}
    scenes = []
    data = (world.game_profession_cdn_root / "map.poles").read_bytes()
    for number, name in enumerate(("east", "west", "east"), start=1):
        directory = tmp_path / name
        directory.mkdir(exist_ok=True)
        (directory / "map.poles").write_bytes(data)
        path = directory / "scene.json"
        path.write_text(json.dumps(dict(class_id=number, spawn=[0.25, 2.5, 0.25], ground_poles="map.poles")))
        scenes.append(scenario_scene(path, grids=grids))
    assert scenes[0].ground is scenes[2].ground
    assert scenes[0].ground is not scenes[1].ground
    assert len(grids) == 2


@pytest.mark.parametrize("column", ["Id", "Safe_x", "CopySceneID", "Label"])
def test_localized_scene_fields_are_unambiguous(tmp_path, column):
    """Reject duplicate gameplay headers even when every locale agrees."""
    from pwm.config.starter_missions import localized_rows

    for language in ("EN", "FR"):
        path = tmp_path / "UpdateResPackage/ResData" / language / "Table/SceneClass_JD.txt"
        path.parent.mkdir(parents=True)
        path.write_text(f"Id\tSafe_x\tCopySceneID\tLabel\t{column}\n91\t10\t0\tname\t98\n", encoding="utf-8")
    fields = ("Safe_x", "CopySceneID")
    if column == "Label":
        assert localized_rows(tmp_path, "SceneClass", {91}, fields)[91]["Safe_x"] == "10"
    else:
        with pytest.raises(ValueError, match="columns"):
            localized_rows(tmp_path, "SceneClass", None, fields)


@pytest.mark.parametrize("column", ["Id", "DefaultScenePosY", "DataId0"])
def test_profession_starts_reject_duplicate_columns(world, column):
    """Reject ambiguous starter data before the last duplicate value can win."""
    for table in world.game_profession_cdn_root.rglob("*.txt"):
        table.write_text(HEADER.rstrip() + "\t" + column + "\n" + ROWS.replace("\n", "\t0\n"))
    with pytest.raises(ValueError, match="columns"):
        game_options(world)


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("bad\t3\t0\t0\t11\t0", "Invalid"),
        ("41\t3\tbad\t0\t11\t0", "IsOriginalWorldLoad"),
        ("41\t3\t0\t0\tbad\t0", "SourceSceneClass"),
        ("41\t3\t0\t0\t11\tbad", "BlockID"),
        ("41\t3\t0\t0\t11\t0\textra", "Invalid"),
    ],
)
def test_invalid_routing_metadata_is_located_before_filtering(tmp_path, target, reason):
    """Report malformed routing fields even on rows excluded by earlier filters.

    Args:
        tmp_path: Isolated resource mount.
        target: Malformed row for an excluded scene.
        reason: Expected category or field in the diagnostic.
    """
    from pwm.config.scene_sources import local_scene_sources

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/SceneClass_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\n"
        "identifier\ttype\tload\tcopy\tsource\tblock\n# disabled\n11\t1\t1\t0\t11\t0\n" + target + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as error:
        local_scene_sources(tmp_path)
    assert reason in str(error.value)
    assert f"{path}:5" in str(error.value)
    assert "bad" not in str(error.value)
