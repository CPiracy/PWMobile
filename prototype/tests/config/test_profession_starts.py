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
    """Prefer a usable localized point and report fallback reasons without changing spawn.

    Args:
        world: Launch options for two grounded scenes.
        catalog: Recovery data variation.
        capsys: Captured readiness diagnostics.
    """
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
    diagnostic = next(r for r in reports if r["event"] == "acceptance_recovery" and r["scene"] == 17)
    assert diagnostic.get("catalog_error") == ("Entry is outside the navigation grid" if catalog == "outside" else None)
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


@pytest.mark.parametrize(
    "case", ["mounted", "minimal", "manual", "numeric_spelling", "ambiguous", "missing", "translations"]
)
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
        if case == "numeric_spelling" and index:
            data = data.replace("19\t1\t1\t0\t19\t0", "019\t01\t+1\t00\t019\t+0")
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


@pytest.mark.parametrize(
    ("selection", "error"),
    [
        ([21], None),
        ([20], "local derivative"),
        ([22], "local derivative"),
        ([23], "local derivative"),
        ([24], "local derivative"),
        ([25], "local derivative"),
        ([26], "local derivative"),
        ([27], "local derivative"),
        ([21, 21], "Duplicate"),
        ([19], "local derivative"),
    ],
)
def test_selected_derivatives_use_independent_entries_and_share_the_grid(world, tmp_path, selection, error):
    """Only opt in to an unblocked local derivative with a primary source.

    Args:
        world: Configured starting scenes and a synthetic terrain file.
        tmp_path: Mounted resource root.
        selection: Reviewed IDs from the operator profile.
        error: Expected validation error or None.
    """
    maps = tmp_path / "SubResPackage/Map"
    maps.mkdir(parents=True)
    (maps / "shared.poles").write_bytes((tmp_path / "map.poles").read_bytes())
    table = (
        "Id\tType\tIsOriginalWorldLoad\tCopySceneID\tSourceSceneClass\tBlockID\tScenePolesInfo"
        "\tEntry_x\tEntry_y\tEntry_z\tSafe_x\tSafe_y\tSafe_z\n"
    )
    for scene, kind, load, copy, source, block in (
        (19, 1, 1, 0, 19, 0),
        (20, 1, 1, 3, 19, 0),
        (21, 1, 1, 0, 19, 0),
        (22, 1, 1, 0, 19, 1),
        (23, 1, 0, 0, 19, 0),
        (24, 2, 1, 0, 19, 0),
        (25, 1, 1, 0, 21, 0),
        (26, 1, 1, 0, -1, 0),
    ):
        x = 0.25 if scene == 19 else 0.75
        table += f"{scene}\t{kind}\t{load}\t{copy}\t{source}\t{block}\tshared.poles\t{x}\t2.4\t0.25\t{x}\t2.5\t0.25\n"
    for path in tmp_path.rglob("ProfessionConfig_Com_JD.txt"):
        path.with_name("SceneClass_JD.txt").write_text(table)
    config = tmp_path / "maps.toml"
    config.write_text(f"[scenario]\nlocal_derivatives = {selection}\n")
    _, arguments = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(ConfigFiles.load([tmp_path / "world.toml", config])),
    )
    if error:
        with pytest.raises(ValueError, match=error):
            game_options(arguments)
        return
    _, options = game_options(arguments)
    _, primary, variant = options["extra_scenes"]
    assert (primary.class_id, variant.class_id) == (19, 21)
    assert primary.ground is variant.ground
    assert primary.spawn == primary.recovery_point == (0.25, 2.5, 0.25)
    assert variant.spawn == variant.recovery_point == (0.75, 2.5, 0.25)
    assert not variant.start_professions


@pytest.mark.parametrize("authored_only", [True, False])
def test_local_derivatives_require_discovery_and_terrain(world, authored_only):
    """Reject explicit map selections if discovery cannot honor them.

    Args:
        world: Starting scenes without mounted scene tables or a map directory.
        authored_only: Whether discovery was explicitly disabled.
    """
    world.game_authored_scenes_only = authored_only
    world.game_local_derivatives = [21]
    with pytest.raises(ValueError, match="Local derivatives require mounted"):
        game_options(world)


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


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("canonical", None),
        ("source_alias", None),
        ("reward_alias", None),
        ("duplicate_in_file", r"Duplicate starter bonus IDs.*93"),
        ("duplicate_in_files", r"Duplicate starter bonus IDs.*93"),
        ("invalid_id", r"Invalid starter bonus ID.*0"),
        ("missing_reward", r"Missing or invalid reward for mission 901 .*bonus ID 93"),
    ],
)
def test_starter_reward_references_have_numeric_identity(world, tmp_path, case, error):
    """Match one numeric bonus reference and reject conflicting authored values.

    Args:
        world: Synthetic two-profession world.
        tmp_path: Disposable directory for reward and mission documents.
        case: Numeric identity or conflicting reference case.
        error: Expected diagnostic, or None for a valid profile.
    """
    rewards = setup_starter_tables(world, tmp_path)
    values = json.loads(rewards.read_text())
    conflict = {"experience": 99, "silver": 99}
    if case == "source_alias":
        for table in tmp_path.rglob("MisBase_JD.txt"):
            table.write_text(table.read_text().replace("\t93\n", "\t093\n"))
    elif case == "reward_alias":
        rewards.write_text(json.dumps({"093": values["93"]}))
    elif case == "duplicate_in_file":
        rewards.write_text(json.dumps(values | {"093": conflict}))
    elif case == "duplicate_in_files":
        second = tmp_path / "duplicate-rewards.json"
        second.write_text(json.dumps({"093": conflict}))
        world.game_starter_rewards = [rewards, second]
    elif case == "invalid_id":
        rewards.write_text(json.dumps(values | {"0": conflict}))
    elif case == "missing_reward":
        rewards.write_text("{}")
    if error is not None:
        with pytest.raises(ValueError, match=error):
            game_options(world)
        return
    _, options = game_options(world)
    from pwm.game.global_missions import parse_missions

    quests = parse_missions(options["quest"])
    assert [(quests[key].experience, quests[key].silver) for key in (901, 972)] == [(12, 11), (12, 11)]


@pytest.mark.parametrize("case", ["valid", "duplicate", "invalid"])
def test_starter_rewards_merge_commented_toml_and_legacy_json(world, tmp_path, case):
    """Resolve the same reward IDs across formats while retaining existing validation.

    Args:
        world: Synthetic two-profession world.
        tmp_path: Disposable directory for the additional reward input.
        case: Distinct, conflicting or invalid reward values.
    """
    legacy = setup_starter_tables(world, tmp_path)
    custom = tmp_path / "custom.toml"
    bonus = "093" if case == "duplicate" else "94"
    silver = '"seven"' if case == "invalid" else "7"
    custom.write_text(f'# Authored rewards\n[rewards."{bonus}"]\nexperience = 5\nsilver = {silver}\n', encoding="utf-8")
    world.game_starter_rewards = [legacy, custom]
    for table in tmp_path.rglob("MisBase_JD.txt"):
        table.write_text(table.read_text().replace("972\t2\t5\t0\t93", "972\t2\t5\t0\t94"))
    from pwm.game.global_missions import parse_missions

    if case != "valid":
        diagnostic = "Duplicate starter bonus IDs" if case == "duplicate" else "Invalid mission silver award"
        with pytest.raises(ValueError, match=diagnostic):
            parse_missions(game_options(world)[1]["quest"])
        return
    _, options = game_options(world)
    quests = parse_missions(options["quest"])
    assert [(quests[key].experience, quests[key].silver) for key in (901, 972)] == [(12, 11), (5, 7)]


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
    from pwm.config.mission_catalog import localized_rows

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


def test_extra_value_cannot_shift_a_profession_model(world):
    """Reject an inserted field even if the resulting model IDs are valid in every locale.

    Args:
        world: Two matching sets of profession records.
    """
    for path in world.game_profession_cdn_root.rglob("*.txt"):
        path.write_text(HEADER + ROWS.replace("0\t31\n", "7\t0\t31\n"))
    with pytest.raises(ValueError, match=r"profession.*ProfessionConfig_Com_JD.txt:2"):
        game_options(world)


def test_extra_value_cannot_shift_safe_coordinates(tmp_path):
    """Reject a shifted coordinate when selecting a specific map from the catalog.

    Args:
        tmp_path: Temporary input directory for the locale.
    """
    from pwm.config.mission_catalog import localized_rows

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/SceneClass_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text("Id\tSafe_x\tSafe_y\tSafe_z\n91\t100\t1\t2\t3\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"SceneClass.*SceneClass_JD.txt:2"):
        localized_rows(tmp_path, "SceneClass", {91}, ("Safe_x", "Safe_y", "Safe_z"))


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


def setup_guide_deliveries(world, tmp_path):
    """Build two independent city routes with one shared predecessor group.

    Args:
        world: Parsed synthetic profile for two maps.
        tmp_path: Directory for source tables and local reward values.

    Returns:
        Path to the local reward definitions.
    """
    rewards = setup_starter_tables(world, tmp_path)
    rewards.write_text(json.dumps({str(key): {"experience": key, "silver": 11} for key in (93, 94, 95)}))
    missions = [
        (901, 5, 93, -1, 831, 17, 39),
        (902, 5, 93, -1, 831, 17, 39),
        (972, 5, 93, -1, 854, 18, 52),
        (831, 3, 94, 71, -1, 17, 39),
        (854, 3, 95, 72, -1, 18, 52),
    ]
    for table in tmp_path.rglob("ProfessionConfig_Com_JD.txt"):
        table.write_text(table.read_text() + "1\t17\t0.25\t2.1\t0.25\t32\t33\t902\n")
        base = [
            "Id\tMisType\tLogicType\tIsClientMis\tBonusID\tLimitID\tNextMisID0\tScriptID\tAutoAccept\t"
            "AutoComit\tEventTriggerID\tIsCanAbandon\tLogicID0\tLogicID1\tLogicID2"
        ]
        placements = [
            "Id\tComitNpcSceneID\tComitNpcDataID\tComitPosX\tComitPosY\tComitPosZ\t"
            "AceptNpcSceneID\tAceptNpcDataID\tAceptPosX\tAceptPosY\tAceptPosZ\t"
            "TarNpcSceneID0\tTarNpcDataID0\tTarPosX0\tTarPosY0\tTarPosZ0\t"
            "AceptIsFly\tComitIsFly\tTarPosIsFly0"
        ]
        for key, logic, bonus, limit, successor, city, npc in missions:
            base.append(f"{key}\t2\t{logic}\t0\t{bonus}\t{limit}\t{successor}\t-1\t0\t0\t-1\t1\t99\t-1\t-1")
            x = 0.25 if city == 17 else 0.75
            position = f"{city}\t{npc}\t{x}\t2.5\t0.25"
            placements.append(f"{key}\t{position}\t{position}\t{position}\t0\t0\t0")
        table.with_name("MisBase_JD.txt").write_text("\n".join(base) + "\n")
        table.with_name("MisDictionary_JD.txt").write_text("\n".join(placements) + "\n")
    return rewards


def test_mounted_missions_accept_permanent_system_titles(world, tmp_path):
    """Reuse the existing mission title award for both starters and guide deliveries."""
    from pwm.game.global_missions import parse_missions

    rewards = setup_guide_deliveries(world, tmp_path)
    values = json.loads(rewards.read_text())
    values["93"]["title_id"] = 114
    values["94"]["title_id"] = 150
    values["999"] = {"experience": 0, "silver": 0, "title_id": 999}
    rewards.write_text(json.dumps(values))
    for path in tmp_path.rglob("MisBase_JD.txt"):
        path.with_name("TitleData_JD.txt").write_text("Id\tClass\tOwnerTime\n114\t0\t-1\n150\t0\t-1\n")
    world.game_guide_delivery_limits = [71, 72]
    missions = parse_missions(game_options(world)[1]["quest"])
    assert {mission_id: mission.title_id for mission_id, mission in missions.items()} == {
        901: 114,
        902: 114,
        972: 114,
        831: 150,
        854: None,
    }


@pytest.mark.parametrize(
    ("title", "rows", "error"),
    [
        (None, ("114\t0\t-1",) * 2, "Invalid title award"),
        (True, ("114\t0\t-1",) * 2, "Invalid title award"),
        ("114", ("114\t0\t-1",) * 2, "Invalid title award"),
        (0, ("114\t0\t-1",) * 2, "Invalid title award"),
        (2147483648, ("114\t0\t-1",) * 2, "Invalid title award"),
        (999, ("114\t0\t-1",) * 2, "TitleData"),
        (114, (None, None), "TitleData"),
        (114, ("114\t0\t60",) * 2, "permanent system title"),
        (114, ("114\t1\t-1",) * 2, "permanent system title"),
        (114, ("114\t0\t-1", "114\t0\t60"), "TitleData"),
        (114, ("114\t0\t-1", "150\t0\t-1"), "TitleData"),
        (114, ("114\t0\t-1\n114\t0\t-1", "114\t0\t-1"), "TitleData"),
    ],
)
def test_mounted_missions_reject_unsupported_title_rewards(world, tmp_path, title, rows, error):
    """Reject invalid, unverified, expiring or custom titles during normal profile loading."""
    rewards = setup_starter_tables(world, tmp_path)
    values = json.loads(rewards.read_text())
    values["93"]["title_id"] = title
    rewards.write_text(json.dumps(values))
    for path, row in zip(sorted(tmp_path.rglob("MisBase_JD.txt")), rows, strict=True):
        if row is not None:
            path.with_name("TitleData_JD.txt").write_text("Id\tClass\tOwnerTime\n" + row + "\n")

    with pytest.raises(ValueError, match=error):
        game_options(world)


def test_guide_deliveries_use_links_and_reward_references(world, tmp_path):
    """Load reviewed conditions across maps and require one of the recorded predecessors.

    Args:
        world: Two-city launch settings.
        tmp_path: Isolated content root.
    """
    from pwm.config.acceptance import mission_chain_gaps
    from pwm.game.global_missions import parse_missions

    rewards = setup_guide_deliveries(world, tmp_path)
    _, options = game_options(world)
    assert set(parse_missions(options["quest"])) == {901, 902, 972}
    config = tmp_path / "guides.toml"
    config.write_text(
        '[scenario]\nguide_delivery_limits = [72, 71]\n[scenario.inputs]\nstarter_rewards="rewards.json"\n'
    )
    files = ConfigFiles.load([tmp_path / "world.toml", config])
    _, arguments = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    primary, options = game_options(arguments)
    missions = parse_missions(options["quest"])
    assert not mission_chain_gaps(tmp_path, missions)
    assert len(primary.npcs) == len(options["extra_scenes"][0].npcs) == 1
    assert missions[831].prerequisites == (901, 902)
    assert missions[854].prerequisites == (972,)
    assert missions[831].scene_class == 17 and missions[854].scene_class == 18
    assert missions[831].npc.data_id == 39 and missions[854].npc.data_id == 52
    assert missions[831].npc.area.radius == 2 and missions[854].npc.area.radius == 3
    assert missions[831].action.radius == 0.5
    assert missions[831].allow_npc_talk and missions[854].allow_npc_talk
    assert not missions[901].allow_npc_talk
    assert missions[831].can_abandon
    assert (missions[831].experience, missions[854].experience) == (94, 95)
    values = json.loads(rewards.read_text())
    values["94"]["experience"] = 37
    rewards.write_text(json.dumps(values))
    assert parse_missions(game_options(arguments)[1]["quest"])[831].experience == 37
    assert missions[831].experience == 94


@pytest.mark.parametrize(
    "change",
    [
        "missing_reward",
        "invalid_reward",
        "unknown_limit",
        "duplicate_limit",
        "wrong_map",
        "unknown_branch",
        "client",
        "script",
        "unreviewed_type",
        "actor",
        "mismatched_locale",
        "multiple_targets",
        "unreachable",
        "automatic",
        "event",
        "no_input",
    ],
)
def test_incomplete_guide_deliveries_reject_launch(world, tmp_path, change):
    """Refuse an unsupported or ambiguous route before opening the database.

    Args:
        world: Two-city launch settings.
        tmp_path: Isolated content root.
        change: Deliberate defect in the profile or its source tables.
    """
    rewards = setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    if change == "missing_reward":
        rewards.write_text('{"93":{"experience":2,"silver":3}}')
    elif change == "invalid_reward":
        values = json.loads(rewards.read_text())
        values["94"]["silver"] = -1
        rewards.write_text(json.dumps(values))
    elif change == "unknown_limit":
        world.game_guide_delivery_limits = [999]
    elif change == "duplicate_limit":
        world.game_guide_delivery_limits = [71, 71]
    elif change == "no_input":
        world.game_starter_rewards = None
    else:
        changes = {
            "wrong_map": ("MisDictionary", "AceptNpcSceneID", 18),
            "actor": ("MisDictionary", "TarNpcDataID0", 52),
            "unreachable": ("MisDictionary", "TarPosY0", 50),
            "unknown_branch": ("MisBase", "NextMisID0", -1),
            "client": ("MisBase", "IsClientMis", 1),
            "script": ("MisBase", "ScriptID", 27),
            "unreviewed_type": ("MisBase", "LogicType", 7),
            "mismatched_locale": ("MisBase", "LimitID", 72),
            "multiple_targets": ("MisBase", "LogicID1", 700),
            "automatic": ("MisBase", "AutoAccept", 1),
            "event": ("MisBase", "EventTriggerID", 17),
        }
        name, column, value = changes[change]
        for table in sorted(tmp_path.rglob(f"{name}_JD.txt")):
            rows = [line.split("\t") for line in table.read_text().splitlines()]
            for row in rows[1:]:
                if row[0] in ({"901", "902"} if change == "unknown_branch" else {"831"}):
                    row[rows[0].index(column)] = str(value)
            table.write_text("".join("\t".join(row) + "\n" for row in rows))
            if change == "mismatched_locale":
                break
    with pytest.raises(ValueError):
        game_options(world)
    assert not list(tmp_path.rglob("*.db"))


@pytest.mark.parametrize("problem", [None, "cycle", "orphan", "branch", "collision", "empty_bonus"])
def test_ordered_deliveries_require_a_complete_reviewed_route(world, tmp_path, problem):
    """Read several hops in dependency order and reject unproven alternatives.

    Args:
        world: Launch options for two cities.
        tmp_path: Isolated mounted sources and author settings.
        problem: Optional route or reward ambiguity to detect at launch.
    """
    from pwm.game.global_missions import parse_missions

    rewards = setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [73, 71]
    for path in tmp_path.rglob("MisBase_JD.txt"):
        rows = [line.split("\t") for line in path.read_text().splitlines()]
        header, *data = rows
        first = next(row for row in data if row[0] == "831")
        last = first.copy()
        last[0] = "777"
        last[header.index("LimitID")] = "73"
        last[header.index("IsCanAbandon")] = "0"
        first[header.index("NextMisID0")] = "777"
        data.insert(0, last)
        if problem == "cycle":
            last[header.index("NextMisID0")] = "831"
        elif problem == "branch":
            header.append("NextMisID1")
            for row in data:
                row.append("854" if row is first else "-1")
        elif problem == "empty_bonus":
            last[header.index("BonusID")] = "-1"
        path.write_text("".join("\t".join(row) + "\n" for row in (header, *data)))
        placements = path.with_name("MisDictionary_JD.txt")
        text = placements.read_text()
        contact = next(row for row in text.splitlines() if row.startswith("831\t"))
        placements.write_text(text + contact.replace("831\t", "777\t", 1) + "\n")
    if problem == "orphan":
        world.game_guide_delivery_limits = [73]
    elif problem == "collision":
        duplicate = game_options(world)[1]["quest"][-1]
        world.game_quest = tmp_path / "duplicate.json"
        world.game_quest.write_text(json.dumps(duplicate))
    elif problem == "empty_bonus":
        values = json.loads(rewards.read_text())
        values["-1"] = values["94"]
        rewards.write_text(json.dumps(values))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    missions = parse_missions(game_options(world)[1]["quest"])
    assert list(missions)[-2:] == [831, 777]
    assert missions[777].prerequisites == (831,)
    assert not missions[777].can_abandon
    assert missions[777].npc == missions[831].npc


@pytest.mark.parametrize(("strict", "move_parent"), [(False, False), (False, True), (True, True)])
def test_deliveries_must_stand_on_the_guide_floor(world, tmp_path, strict, move_parent):
    """Reject an unsupported contact even when its height matches the preceding guide.

    Args:
        world: Launch options for two cities with terrain.
        tmp_path: Isolated sources and settings.
        strict: Require contact on every player move.
        move_parent: Place the previous guide in the air as well.
    """
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    world.game_scene["require_ground_contact"] = strict
    for table in tmp_path.rglob("MisDictionary_JD.txt"):
        rows = [line.split("\t") for line in table.read_text().splitlines()]
        for row in rows[1:]:
            if row[0] == "831":
                for column in ("ComitPosY", "AceptPosY", "TarPosY0"):
                    row[rows[0].index(column)] = "50"
            elif move_parent and row[0] in ("901", "902"):
                row[rows[0].index("ComitPosY")] = "50"
        table.write_text("".join("\t".join(row) + "\n" for row in rows))
    with pytest.raises(ValueError, match="Guide contact"):
        game_options(world)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "title_reward",
        "split",
        "duplicate_bonus_files",
        "duplicate_rule_files",
        "duplicate_bonus_key",
        "duplicate_action_key",
        "temporary_title_reward",
        "unknown_limit",
        "logic_reference",
        "missing_reward",
        "spawn_count",
        "duplicate_spawn",
        "duplicate_position",
        "unreachable_spawn",
        "target_contact",
        "target_scene",
        "duplicate_limit",
    ],
)
def test_authored_continuation_rules_bind_to_local_catalog(world, tmp_path, problem):
    """Load two distinct authored defeat objectives through the same rule format.

    Args:
        world: Launch options for the synthetic cities.
        tmp_path: Isolated catalog and scenario files.
        problem: Optional profile variation or invalid input.
    """
    from pwm.game.global_missions import parse_missions

    rewards = setup_guide_deliveries(world, tmp_path)
    values = json.loads(rewards.read_text())
    values.update({"201": {"experience": 12, "silver": 30}, "202": {"experience": 15, "silver": 36}})
    if problem in ("title_reward", "temporary_title_reward"):
        values["201"]["title_id"] = 114
        duration = -1 if problem == "title_reward" else 60
        for path in tmp_path.rglob("MisBase_JD.txt"):
            path.with_name("TitleData_JD.txt").write_text(f"Id\tClass\tOwnerTime\n114\t0\t{duration}\n")
    rewards.write_text(json.dumps(values))
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        for parent_id, mission_id, limit_id, logic_id, bonus_id in (
            (831, 655, 101, 501, 201),
            (854, 656, 102, 502, 202),
        ):
            parent = next(row for row in data if int(row[0]) == parent_id)
            child = parent.copy()
            for name, value in (
                ("Id", mission_id),
                ("LimitID", limit_id),
                ("LogicType", 6),
                ("LogicID0", logic_id),
                ("BonusID", bonus_id),
            ):
                child[header.index(name)] = str(value)
            parent[header.index("NextMisID0")] = str(mission_id)
            data.append(child)
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        for parent_id, mission_id, target_id in ((831, 655, 761), (854, 656, 762)):
            child = next(row.copy() for row in data if int(row[0]) == parent_id)
            child[0] = str(mission_id)
            child[header.index("TarNpcDataID0")] = str(target_id)
            child[header.index("TarPosY0")] = "3.3"
            if mission_id == 655 and problem == "target_contact":
                child[header.index("TarNpcDataID0")] = "39"
            if mission_id == 655 and problem == "target_scene":
                child[header.index("TarNpcSceneID0")] = "18"
            data.append(child)
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        actors = path.with_name("NpcAttr_JD.txt")
        actors.write_text(actors.read_text() + "761\t1\t2\t2\n762\t1\t2\t2\n")
    config = tmp_path / "continuations.json"
    config.write_text(
        json.dumps(
            [
                {
                    "limit_id": 101,
                    "logic_id": 501,
                    "action": {
                        "loot": {
                            "count": 4,
                            "per_defeat": 1,
                            "spawn": [{"server_id": 6510 + i, "offset": [0, i * 0.04]} for i in range(4)],
                        }
                    },
                },
                {
                    "limit_id": 102,
                    "logic_id": 502,
                    "action": {
                        "loot": {
                            "count": 6,
                            "per_defeat": 2,
                            "spawn": [{"server_id": 6520 + i, "offset": [0, i * 0.04]} for i in range(3)],
                        }
                    },
                },
            ]
        )
    )
    definitions = json.loads(config.read_text())
    if problem == "unknown_limit":
        definitions[0]["limit_id"] = 999
    elif problem == "logic_reference":
        definitions[0]["logic_id"] = 999
    elif problem == "missing_reward":
        del values["201"]
        rewards.write_text(json.dumps(values))
    elif problem == "spawn_count":
        definitions[0]["action"]["loot"]["spawn"].pop()
    elif problem == "duplicate_spawn":
        definitions[0]["action"]["loot"]["spawn"][1]["server_id"] = 6510
    elif problem == "duplicate_position":
        definitions[0]["action"]["loot"]["spawn"][1]["offset"] = [0, 0]
    elif problem == "unreachable_spawn":
        definitions[0]["action"]["loot"]["spawn"][1]["offset"] = [100, 100]
    elif problem == "duplicate_limit":
        definitions[1]["limit_id"] = 101
    config.write_text(json.dumps(definitions))
    overlay = tmp_path / "continuations.toml"
    overlay.write_text(
        "[scenario]\nguide_delivery_limits = [71, 72]\n"
        '[scenario.inputs]\nstarter_rewards = "rewards.json"\nmission_rules = "continuations.json"\n'
    )
    if problem == "duplicate_bonus_key":
        rewards.write_text('{"201": {},' + rewards.read_text()[1:])
    if problem == "duplicate_action_key":
        config.write_text('[{"logic_id": 404,' + config.read_text()[2:])
    if problem in ("split", "duplicate_bonus_files", "duplicate_rule_files"):
        extra = tmp_path / "more"
        extra.mkdir()
        (extra / "bonus.json").write_text(json.dumps({"201": values["201"]}))
        if problem != "duplicate_bonus_files":
            del values["201"]
        rewards.write_text(json.dumps(values))
        (extra / "rules.json").write_text(json.dumps(definitions[1:]))
        if problem != "duplicate_rule_files":
            config.write_text(json.dumps(definitions[:1]))
        overlay.write_text(
            "[scenario]\nguide_delivery_limits = [71, 72]\n"
            '[scenario.inputs]\nstarter_rewards = ["more/bonus.json", "rewards.json"]\n'
            'mission_rules = ["more/rules.json", "continuations.json"]\n'
        )
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(ConfigFiles.load([tmp_path / "world.toml", overlay])),
    )
    if problem == "temporary_title_reward":
        with pytest.raises(ValueError, match="permanent system title"):
            game_options(args)
        return
    if problem and problem not in ("title_reward", "split"):
        with pytest.raises(ValueError):
            game_options(args)
        return
    scene, options = game_options(args)
    missions = parse_missions(options["quest"])
    assert missions[655].prerequisites == (831,)
    assert missions[656].prerequisites == (854,)
    assert (missions[655].loot.npc_data_id, missions[655].loot.count, missions[655].loot.per_defeat) == (761, 4, 1)
    assert (missions[656].loot.npc_data_id, missions[656].loot.count, missions[656].loot.per_defeat) == (762, 6, 2)
    assert missions[655].experience == 12 and missions[656].silver == 36
    assert missions[655].title_id == (114 if problem == "title_reward" else None)

    assert any(npc.server_id == 6510 and npc.data_id == 761 for npc in scene.npcs)
    assert any(npc.server_id == 6520 and npc.data_id == 762 for npc in options["extra_scenes"][0].npcs)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "wrong_script",
        "wrong_event",
        "invalid_area_action",
        "missing_prerequisite",
        "conditional_parent",
        "unknown_type",
        "multiple_targets",
        "wrong_actor_map",
        "off_ground",
    ],
)
def test_authored_reach_rule_can_deliver_at_an_area_and_register_next_contact(world, tmp_path, problem):
    """Preserve successive authored movement and interaction objectives with a new actor."""
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        parent = next(row for row in data if row[0] == "831")
        for mission, limit, logic, kind, flag, value in (
            (655, 101, 501, 7, "ScriptID", 600),
            (656, 102, 502, 12, "EventTriggerID", 601),
        ):
            child = parent.copy()
            for name, cell in (
                ("Id", mission),
                ("LimitID", limit),
                ("LogicType", kind),
                ("LogicID0", logic),
                ("ScriptID", -1),
                ("EventTriggerID", -1),
                ("NextMisID0", -1),
                (flag, value),
            ):
                child[header.index(name)] = str(cell)
            parent[header.index("NextMisID0")] = str(mission)
            data.append(child)
            parent = child
        if problem == "conditional_parent":
            header.append("NextMisID1")
            for row in data:
                row.append("854" if row[0] == "831" else "-1")
        elif problem == "unknown_type":
            data[-1][header.index("LogicType")] = "6"
        elif problem == "multiple_targets":
            data[-1][header.index("LogicID1")] = "888"
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        parent = next(row for row in data if row[0] == "831")
        first = parent.copy()
        first[0] = "655"
        first[header.index("ComitNpcDataID")] = "0"
        first[header.index("ComitPosX")] = "0.75"
        first[header.index("TarNpcSceneID0")] = "0"
        first[header.index("TarNpcDataID0")] = "0"
        second = parent.copy()
        second[0] = "656"
        for prefix, suffix in (("Acept", ""), ("Comit", ""), ("Tar", "0")):
            second[header.index(prefix + "NpcDataID" + suffix)] = "761"
            second[header.index(prefix + "PosX" + suffix)] = "0.75"
        second[header.index("TarPosY0")] = "3.3"
        if problem == "wrong_actor_map":
            second[header.index("AceptNpcSceneID")] = "18"
        elif problem == "off_ground":
            second[header.index("AceptPosY")] = "50"
        locations.write_text("\n".join("\t".join(row) for row in (header, *data, first, second)) + "\n")
        actors = path.with_name("NpcAttr_JD.txt")
        actors.write_text(actors.read_text() + "761\t5\t1\t2\n")
    world.game_mission_rules = tmp_path / "rules.json"
    world.game_mission_rules.write_text(
        json.dumps(
            [
                {
                    "limit_id": 101,
                    "logic_id": 501,
                    "script_id": 600,
                    "action": {"reach": {"point": "delivery", "radius": 0.25, "requires_interaction": True}},
                },
                {
                    "limit_id": 102,
                    "logic_id": 502,
                    "event_id": 601,
                    "action": {"reach": {"point": "target", "radius": 0.25, "requires_interaction": True}},
                },
            ]
        )
    )
    definitions = json.loads(world.game_mission_rules.read_text())
    if problem == "wrong_script":
        definitions[0]["script_id"] = 601
    elif problem == "wrong_event":
        definitions[1]["event_id"] = 602
    elif problem == "invalid_area_action":
        definitions[0]["action"]["reach"]["requires_interaction"] = False
    elif problem == "missing_prerequisite":
        definitions.pop(0)
    world.game_mission_rules.write_text(json.dumps(definitions))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    scene, options = game_options(world)
    missions = parse_missions(options["quest"])
    first, second = missions[655], missions[656]
    assert first.prerequisites == (831,) and first.npc.data_id == 39
    assert first.action.position == (0.75, 2.5, 0.25) and first.requires_interaction
    assert first.turn_in_npc.data_id is None and first.turn_in_on_interaction
    assert first.turn_in_npc.area.radius == first.action.radius
    assert second.prerequisites == (655,) and second.npc.data_id == 761
    assert second.action.position == first.action.position and second.requires_interaction
    assert not second.turn_in_on_interaction
    assert any(npc.data_id == 761 and npc.position == second.action.position for npc in scene.npcs)


@pytest.mark.parametrize("source", ["catalog", "scene", "unrelated", "off_ground"])
def test_story_entry_requires_an_explicit_checked_scene_route(world, tmp_path, source):
    """Use a distinct scene arrival only when its copy rule opts in."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    world.game_extra_scene[-1]["spawn"] = [0.75, 2.5, 0.25]
    if source != "catalog":
        rules[1]["entry_source"] = "scene"
    if source == "unrelated":
        rules[0]["entry_source"] = "scene"
    if source == "off_ground":
        world.game_extra_scene[-1]["spawn"][1] = 9
    world.game_mission_rules.write_text(json.dumps(rules))
    if source != "scene":
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, options = game_options(world)
    assert parse_missions(options["quest"])[656].copy_scene.scene_class == 19
    assert tuple(next(scene for scene in options["extra_scenes"] if scene.class_id == 19).spawn) == (0.75, 2.5, 0.25)


def add_synthetic_continuation(
    tmp_path,
    parent_id,
    mission_id,
    limit_id,
    logic_id,
    logic_type,
    target_height,
    *,
    bonus_id=None,
    delivery=True,
    target_npc_id=0,
    target_scene_id=None,
):
    """Add one authored continuation to the synthetic mounted tables.

    Args:
        tmp_path: Directory containing the synthetic catalog.
        parent_id: Existing mission from which the child continues.
        mission_id: New mission identifier.
        limit_id: Matching authored limit.
        logic_id: Matching authored logic reference.
        logic_type: Supported source category for the action.
        target_height: Mounted objective coordinate before ground correction.
        bonus_id: Optional independent fixed reward reference.
        delivery: Whether the child has a delivery actor.
        target_npc_id: Optional synthetic objective actor.
        target_scene_id: Optional synthetic destination instead of the current scene.
    """
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        parent = next(row for row in data if int(row[0]) == parent_id)
        child = parent.copy()
        for field, value in (
            ("Id", mission_id),
            ("LimitID", limit_id),
            ("LogicType", logic_type),
            ("LogicID0", logic_id),
            ("NextMisID0", -1),
        ):
            child[header.index(field)] = str(value)
        if bonus_id is not None:
            child[header.index("BonusID")] = str(bonus_id)
        parent[header.index("NextMisID0")] = str(mission_id)
        path.write_text("\n".join("\t".join(row) for row in [header, *data, child]) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        child = next(row.copy() for row in data if int(row[0]) == parent_id)
        child[0] = str(mission_id)
        child[header.index("TarNpcDataID0")] = str(target_npc_id)
        if target_scene_id is not None:
            child[header.index("TarNpcSceneID0")] = str(target_scene_id)
        child[header.index("TarPosX0")] = "0.75"
        child[header.index("TarPosY0")] = str(target_height)
        if not delivery:
            child[header.index("ComitNpcDataID")] = "0"
        locations.write_text("\n".join("\t".join(row) for row in [header, *data, child]) + "\n")


def test_authored_rule_examples_form_a_synthetic_chain(world, tmp_path):
    """Load both published authoring examples unchanged with independent neutral references.

    Args:
        world: Launch options for the synthetic cities.
        tmp_path: Isolated catalog and starter reward documents.
    """
    from pathlib import Path

    from pwm.game.global_missions import parse_missions

    starters = setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    examples = Path(__file__).parents[2] / "config/examples"
    world.game_mission_rules = examples / "authored-mission-rules-test.toml"
    world.game_starter_rewards = [starters, examples / "authored-mission-rewards-test.toml"]
    for parent, mission, limit, logic, kind, bonus in (
        (831, 7101, 910101, 920101, 3, 930101),
        (7101, 7102, 910102, 920102, 12, 930102),
        (7102, 7103, 910103, 920103, 3, 930103),
    ):
        add_synthetic_continuation(tmp_path, parent, mission, limit, logic, kind, 2.5, bonus_id=bonus)
    _, options = game_options(world)
    missions = parse_missions(options["quest"])
    first, second, third = (missions[key] for key in (7101, 7102, 7103))
    assert first.prerequisites == (831,) and first.complete_on_accept
    assert second.prerequisites == (7101,) and second.countdown_seconds == 7
    assert third.prerequisites == (7102,) and third.action.position == (0.75, 2.5, 0.25)
    assert third.action.radius == 0.25 and not third.requires_interaction
    assert [(mission.experience, mission.silver) for mission in (first, second, third)] == [(2, 5), (3, 7), (5, 11)]


def test_authored_mission_plan_compiles_to_complete_synthetic_chain(world, tmp_path, capsys):
    """Report missing rows, compile explicit templates and load their authored profiles.

    Args:
        world: Launch options for the synthetic cities.
        tmp_path: Isolated catalog, generated profiles and authoring outputs.
        capsys: Capture the diagnostic and compiler JSON documents.
    """
    import tomllib
    from pathlib import Path

    from compile_authored_mission_rules import main as compile_rules
    from draft_mission_worklist import draft_worklist
    from inspect_missing_missions import main as inspect_missing
    from validate_authored_overlay import main as validate_overlay

    from pwm.config.acceptance import mission_chain_gaps
    from pwm.game.global_combat import copy_victory_gaps, mission_loot_gaps, parse_combat
    from pwm.game.global_inventory import parse_bag
    from pwm.game.global_missions import parse_missions, register_copy_route, validate_mission_rewards

    setup_guide_deliveries(world, tmp_path)
    for parent, mission, limit, logic, kind, bonus in (
        (831, 7201, 940101, 950101, 3, 960101),
        (7201, 7202, 940102, 950102, 12, 960102),
        (7202, 7203, 940103, 950103, 3, 960103),
    ):
        add_synthetic_continuation(tmp_path, parent, mission, limit, logic, kind, 2.5, bonus_id=bonus)
    add_synthetic_continuation(tmp_path, 7203, 7204, 940104, 950104, 6, 2.5, bonus_id=960104, target_npc_id=970302)
    add_synthetic_continuation(tmp_path, 7204, 7205, 940105, 950105, 7, 2.5, bonus_id=960105, target_scene_id=970101)
    for path in tmp_path.rglob("NpcAttr_JD.txt"):
        path.write_text(path.read_text() + "970302\t1\t2\t1\n")
        path.with_name("SceneClass_JD.txt").write_text(
            "Id\tType\tSourceSceneClass\tCopySceneID\tIsOriginalWorldLoad\tBlockID\tEntry_x\tEntry_y\tEntry_z\n"
            "970101\t2\t17\t970102\t0\t0\t0.25\t2.5\t0.25\n"
        )
    base = tmp_path / "world.toml"
    base.write_text(
        base.read_text()
        + """
[[scenario.profiles.extra_scene]]
class_id = 970101
spawn = [0.25, 2.5, 0.25]
ground_poles = "map.poles"
require_ground_contact = true
exit_to = 17
npcs = [{server_id=970201,data_id=970202,position=[0.75,2.5,0.25],level=1,force=2}]
"""
    )
    maps = tmp_path / "maps.toml"
    maps.write_text("""
[scenario.profiles.scene]
require_ground_contact = true

[scenario.profiles.bag]
slots = 2
items.980101 = {max_stack=5,bound=true}

[scenario.profiles.combat]
attacks = [
    {profession=0,skill_id=980301,min_level=1,damage=1,radius=1,cooldown_ms=1},
    {profession=1,skill_id=980302,min_level=1,damage=1,radius=1,cooldown_ms=1}
]
targets = [
    {scene_class=17,server_id=970301,hp=1,requires_mission=7204},
    {scene_class=970101,server_id=970201,hp=1,requires_mission=7205}
]
""")
    existing = tmp_path / "existing.toml"
    existing.write_text(
        '[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\nstarter_rewards="rewards.json"\n'
    )
    inspect_missing(["--profile", str(base), "--profile", str(maps), "--profile", str(existing), "--references"])
    report = json.loads(capsys.readouterr().out)
    assert report["selected"] == report["server_missing"] == 5
    assert report["admission"] == "unverified"
    assert [row["mission_id"] for row in report["missions"]] == [7201, 7202, 7203, 7204, 7205]
    assert not report["reference_summary"]["ambiguous_limit_ids"]
    worklist = draft_worklist(report)
    assert [(entry["mission_id"], entry["template"], entry["parameters"]) for entry in worklist["entries"]] == [
        (7201, None, None),
        (7202, None, None),
        (7203, None, None),
        (7204, None, None),
        (7205, None, None),
    ]
    report_path = tmp_path / "missing.json"
    report_path.write_text(json.dumps(report))
    plan_path = Path(__file__).parents[2] / "config/examples/authored-mission-plan-test.toml"
    output_dir = tmp_path / "compiled"
    compile_rules(["--report", str(report_path), "--plan", str(plan_path), "--output-dir", str(output_dir)])
    compiled = json.loads(capsys.readouterr().out)
    assert compiled["assigned_mission_ids"] == [7201, 7202, 7203, 7204, 7205]
    assert compiled["unassigned_count"] == 0
    assert [(row["mission_id"], row["limit_id"], row["logic_id"], row["bonus_id"]) for row in compiled["rules"]] == [
        (7201, 940101, 950101, 960101),
        (7202, 940102, 950102, 960102),
        (7203, 940103, 950103, 960103),
        (7204, 940104, 950104, 960104),
        (7205, 940105, 950105, 960105),
    ]
    assert compiled["fixed_rewards"] == {
        "960101": {"experience": 2, "silver": 3},
        "960102": {"experience": 4, "silver": 11},
        "960103": {"experience": 8, "silver": 10},
        "960104": {"experience": 12, "silver": 15, "items": [{"item_id": 980101, "quantity": 1}]},
        "960105": {"experience": 16, "silver": 23},
    }
    assert tomllib.loads((output_dir / "rules.toml").read_text()) == {"rules": compiled["rules"]}
    assert tomllib.loads((output_dir / "rewards.toml").read_text()) == {"rewards": compiled["fixed_rewards"]}
    draft_path = tmp_path / "compiled-draft.json"
    draft_path.write_text(json.dumps(compiled))
    validate_overlay(
        [
            "--profile",
            str(base),
            "--profile",
            str(maps),
            "--profile",
            str(existing),
            "--compiled-draft",
            str(draft_path),
        ]
    )
    overlay = json.loads(capsys.readouterr().out)
    assert overlay["status"] == "draft_validated"
    assert overlay["added_mission_ids"] == [7201, 7202, 7203, 7204, 7205]
    assert overlay["overlay_configured_missions"] - overlay["base_configured_missions"] == 5
    assert not any("missing server missions" in gap for gap in overlay["remaining_acceptance_gaps"])
    resolved = tmp_path / "resolved.toml"
    resolved.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["rewards.json","compiled/rewards.toml"]\nmission_rules="compiled/rules.toml"\n'
    )
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(ConfigFiles.load([base, maps, resolved])),
    )
    scene, options = game_options(args)
    missions = parse_missions(options["quest"])
    first, second, third, loot, copy = (missions[key] for key in (7201, 7202, 7203, 7204, 7205))
    assert first.prerequisites == (831,) and first.complete_on_accept
    assert second.prerequisites == (7201,) and second.countdown_seconds == 7
    assert third.prerequisites == (7202,) and third.action.position == (0.75, 2.5, 0.25)
    assert third.action.radius == 0.375 and not third.requires_interaction
    assert loot.prerequisites == (7203,)
    assert (loot.loot.npc_data_id, loot.loot.count, loot.loot.per_defeat) == (970302, 1, 1)
    assert loot.items == ((980101, 1),)
    assert any(actor.server_id == 970301 and actor.data_id == 970302 for actor in scene.npcs)
    assert copy.prerequisites == (7204,)
    assert copy.copy_scene.scene_class == 970101 and copy.copy_scene.defeat_targets == (970201,)
    assert copy.copy_scene.return_position == (0.25, 2.5, 0.25)
    assert [(mission.experience, mission.silver) for mission in (first, second, third, loot, copy)] == [
        (2, 3),
        (4, 11),
        (8, 10),
        (12, 15),
        (16, 23),
    ]
    registered = {profile.class_id: profile for profile in (scene, *options["extra_scenes"])}
    _, targets, _ = parse_combat(options["combat"], registered, missions)
    validate_mission_rewards(missions, parse_bag(options["bag"]))
    register_copy_route(copy, registered, {}, {})
    assert copy_victory_gaps(copy, registered[970101], targets) == []
    assert mission_loot_gaps(missions, registered, targets) == []
    assert mission_chain_gaps(tmp_path, missions) == []


@pytest.mark.parametrize(
    ("mission_id", "limit_id", "logic_id"),
    [(7001, 901001, 902001), (7807, 901037, 902039)],
)
@pytest.mark.parametrize(
    ("kind", "logic_type", "target_height", "error"),
    [
        ("immediate", 3, 3.5, None),
        ("wait", 12, 3.5, None),
        ("reach", 3, 3.5, None),
        ("reach", 5, 3.5, None),
        ("reach", 5, 3.5001, "Unreachable mission objective"),
        ("reach", 3, 3.5001, "Unreachable mission objective"),
        ("wait", 7, 3.5, "Unsupported authored action"),
        ("wait_without_delivery", 12, 3.5, "Invalid acceptance or countdown objective"),
    ],
)
def test_generic_authored_action_rules_bind_arbitrary_references(
    world, tmp_path, mission_id, limit_id, logic_id, kind, logic_type, target_height, error
):
    """Resolve the same action shapes for independent neutral mission and rule identifiers.

    Args:
        world: Launch options for the synthetic cities.
        tmp_path: Isolated catalog and rule documents.
        mission_id: Arbitrary continuation mission identifier.
        limit_id: Matching authored limit identifier.
        logic_id: Matching authored logic identifier.
        kind: Type of the authored objective.
        logic_type: Source catalog action category.
        target_height: Objective height on or past the permitted correction boundary.
        error: Expected failure diagnostic, or None for a valid rule.
    """
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(
        tmp_path,
        831,
        mission_id,
        limit_id,
        logic_id,
        logic_type,
        target_height,
        delivery=kind != "wait_without_delivery",
    )
    action = {
        "immediate": {"complete_on_accept": True},
        "wait": {"countdown_seconds": 7},
        "wait_without_delivery": {"countdown_seconds": 7},
        "reach": {"reach": {"point": "target", "radius": 0.125, "requires_interaction": False}},
    }[kind]
    world.game_mission_rules = tmp_path / "synthetic-rules.json"
    world.game_mission_rules.write_text(json.dumps([{"limit_id": limit_id, "logic_id": logic_id, "action": action}]))
    if error is not None:
        with pytest.raises(ValueError, match=error):
            game_options(world)
        return
    _, options = game_options(world)
    mission = parse_missions(options["quest"])[mission_id]
    assert mission.prerequisites == (831,)
    assert mission.turn_in_npc.data_id == mission.npc.data_id == 39
    assert mission.complete_on_accept is (kind == "immediate")
    assert mission.countdown_seconds == (7 if kind == "wait" else None)
    if kind == "reach":
        assert mission.action.position == (0.75, 2.5, 0.25)
        assert mission.action.radius == 0.125
        assert not mission.requires_interaction


@pytest.mark.parametrize(
    ("target", "target_id", "error"),
    [
        ((-1, -1, -1), -1, None),
        ((-1, -1, -1), 39, None),
        ((-1, -1, -1), 52, "Missing unambiguous delivery objective"),
        ((0.75, 2.5, 0.25), 39, "Missing unambiguous delivery objective"),
        ((0, 0, 0), -1, "Missing unambiguous delivery objective"),
    ],
)
def test_authored_reach_delivery_requires_unique_destination(world, tmp_path, target, target_id, error):
    """Preserve an identified movement goal and reject a conflicting mounted target.

    Args:
        world: Launch options for synthetic cities.
        tmp_path: Isolated catalog and rule documents.
        target: Mounted target coordinates or their absence sentinel.
        target_id: Mounted optional target actor.
        error: Expected failure diagnostic or None.
    """
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7105, 901015, 902015, 5, 2.5, target_npc_id=target_id)
    for path in tmp_path.rglob("MisDictionary_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        row = next(row for row in data if row[0] == "7105")
        for axis, value in zip("XYZ", target, strict=True):
            row[header.index(f"TarPos{axis}0")] = str(value)
        if target_id <= 0:
            row[header.index("TarNpcSceneID0")] = "-1"
        path.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
    world.game_mission_rules = tmp_path / "reach-rules.json"
    world.game_mission_rules.write_text(
        json.dumps(
            [
                {
                    "limit_id": 901015,
                    "logic_id": 902015,
                    "action": {"reach": {"point": "delivery", "radius": 0.5, "requires_interaction": False}},
                }
            ]
        )
    )
    if error:
        with pytest.raises(ValueError, match=error):
            game_options(world)
        return
    _, options = game_options(world)
    mission = parse_missions(options["quest"])[7105]
    assert mission.prerequisites == (831,)
    assert mission.action.position == mission.turn_in_npc.area.position
    assert mission.action.radius == 0.5 and not mission.complete_on_accept


@pytest.mark.parametrize(
    ("height", "correction", "error"),
    [
        (3.4, "delivery", None),
        (3.6, "delivery", "Mission contact lacks ground support"),
        (3.4, None, "Mission contact lacks ground support"),
        (-1, "delivery", "Mission contact lacks ground support"),
    ],
)
def test_authored_contact_height_correction_is_bounded(world, tmp_path, height, correction, error):
    """Correct an explicitly selected stale contact only on nearby unique terrain.

    Args:
        world: Launch options for synthetic cities.
        tmp_path: Isolated catalog and rule documents.
        height: Mounted delivery height.
        correction: Explicit contact selection or None.
        error: Expected failure diagnostic or None.
    """
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7105, 901015, 902015, 5, 2.5, target_npc_id=-1)
    for path in tmp_path.rglob("MisDictionary_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        row = next(row for row in data if row[0] == "7105")
        row[header.index("ComitPosY")] = str(height)
        path.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
    rule = {
        "limit_id": 901015,
        "logic_id": 902015,
        "action": {"reach": {"point": "target", "radius": 0.5, "requires_interaction": False}},
    }
    if correction:
        rule["correct_contact_height"] = correction
    world.game_mission_rules = tmp_path / "reach-rules.json"
    world.game_mission_rules.write_text(json.dumps([rule]))
    if error:
        with pytest.raises(ValueError, match=error):
            game_options(world)
        return
    _, options = game_options(world)
    mission = parse_missions(options["quest"])[7105]
    assert mission.turn_in_npc.area.position[1] == 2.5


@pytest.mark.parametrize(
    ("selected", "shared"),
    [((7101, 7102), True), ((7102,), True), ((7101,), False)],
)
def test_explicit_mission_selectors_bind_only_authored_rows(world, tmp_path, selected, shared):
    """Resolve individually selected objectives, including a reused numeric limit.

    Args:
        world: Launch options for the synthetic cities.
        tmp_path: Isolated catalog and rule documents.
        selected: Missions explicitly chosen by the author.
        shared: Whether both catalog rows reuse the same numeric limit.
    """
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71, 72]
    first_limit = 990101
    second_limit = first_limit if shared else 990102
    add_synthetic_continuation(tmp_path, 831, 7101, first_limit, 990201, 3, 2.5)
    add_synthetic_continuation(tmp_path, 854, 7102, second_limit, 990202, 12, 2.5)
    definitions = {
        7101: {"mission_id": 7101, "limit_id": first_limit, "logic_id": 990201, "action": {"complete_on_accept": True}},
        7102: {"mission_id": 7102, "limit_id": second_limit, "logic_id": 990202, "action": {"countdown_seconds": 7}},
    }
    world.game_mission_rules = tmp_path / "selected-rules.json"
    world.game_mission_rules.write_text(json.dumps([definitions[key] for key in selected]))
    _, options = game_options(world)
    missions = parse_missions(options["quest"])
    assert set(missions).intersection(definitions) == set(selected)
    if 7101 in selected:
        assert missions[7101].prerequisites == (831,) and missions[7101].complete_on_accept
    if 7102 in selected:
        assert missions[7102].prerequisites == (854,) and missions[7102].countdown_seconds == 7


def setup_authored_copy_rules(world, tmp_path):
    """Provide selected city routes and a grounded copy with explicit source branches."""

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    world.game_scene["require_ground_contact"] = True
    world.game_scene["safe_point_fallback"] = [0.25, 2.5, 0.25]
    world.game_extra_scene.append(
        {
            "class_id": 19,
            "spawn": [0.25, 2.5, 0.25],
            "ground_poles": str(tmp_path / "map.poles"),
            "exit_to": 17,
            "require_ground_contact": True,
            "safe_point_fallback": [0.25, 2.5, 0.25],
            "npcs": [{"server_id": 9000, "data_id": 761, "position": [0.75, 2.5, 0.25], "level": 1, "force": 3}],
        }
    )
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        header.extend(("NextAlphaMisID0", "NextBetaMisID0"))
        for row in data:
            row.extend(("-1", "-1"))
        parent = next(row for row in data if row[0] == "831")
        parent[header.index("NextMisID0")] = "655"
        immediate = parent.copy()
        for name, value in (
            ("Id", 655),
            ("LimitID", 101),
            ("LogicType", 3),
            ("LogicID0", 501),
            ("EventTriggerID", 600),
            ("NextMisID0", -1),
            ("NextAlphaMisID0", 656),
            ("NextBetaMisID0", 657),
        ):
            immediate[header.index(name)] = str(value)
        data.append(immediate)
        for mission, limit, logic in ((656, 102, 502), (657, 103, 503)):
            child = immediate.copy()
            for name, value in (
                ("Id", mission),
                ("LimitID", limit),
                ("LogicType", 7),
                ("LogicID0", logic),
                ("EventTriggerID", -1),
                ("NextAlphaMisID0", -1),
                ("NextBetaMisID0", -1),
            ):
                child[header.index(name)] = str(value)
            data.append(child)
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        parent = next(row for row in data if row[0] == "831")
        for key in (655, 656, 657):
            child = parent.copy()
            child[0] = str(key)
            if key != 655:
                child[header.index("TarNpcSceneID0")] = "19"
                child[header.index("TarNpcDataID0")] = "-1"
            data.append(child)
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        path.with_name("SceneClass_JD.txt").write_text(
            "Id\tType\tSourceSceneClass\tCopySceneID\tEntry_x\tEntry_y\tEntry_z\n19\t2\t17\t99\t0.25\t2.5\t0.25\n"
        )
    world.game_mission_rules = tmp_path / "copy-rules.json"
    rules = [
        {"limit_id": 101, "logic_id": 501, "event_id": 600, "action": {"complete_on_accept": True}},
        {
            "limit_id": 102,
            "logic_id": 502,
            "branch": {"column": "NextAlphaMisID0", "profession": 0},
            "action": {
                "copy_scene": {
                    "scene_class": 19,
                    "min_level": 1,
                    "profession": 0,
                    "excluded_missions": [657],
                    "defeat_targets": [9000],
                    "return_position": [0.25, 2.5, 0.25],
                }
            },
        },
    ]
    return rules


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "missing_branch",
        "wrong_branch",
        "profession_mismatch",
        "profession_outside",
        "wrong_destination",
        "missing_scene",
        "no_objective",
    ],
)
def test_authored_copy_rule_requires_its_explicit_profession_branch(world, tmp_path, problem):
    """Bind a mounted profession branch to its existing copy admission and ground route."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    original = json.dumps(rules)
    if problem == "missing_branch":
        del rules[1]["branch"]
    elif problem == "wrong_branch":
        rules[1]["branch"]["column"] = "NextBetaMisID0"
    elif problem == "profession_mismatch":
        rules[1]["action"]["copy_scene"]["profession"] = 1
    elif problem == "profession_outside":
        rules[1]["action"]["copy_scene"]["profession"] = rules[1]["branch"]["profession"] = 4
    elif problem == "wrong_destination":
        rules[1]["action"]["copy_scene"]["scene_class"] = 18
    elif problem == "missing_scene":
        world.game_extra_scene.pop()
    elif problem == "no_objective":
        del rules[1]["action"]["copy_scene"]["defeat_targets"]
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        if problem == "wrong_branch":
            world.game_mission_rules.write_text(original)
            assert 656 in parse_missions(game_options(world)[1]["quest"])
        return
    missions = parse_missions(game_options(world)[1]["quest"])
    assert missions[655].complete_on_accept and missions[655].prerequisites == (831,)
    mission = missions[656]
    assert mission.prerequisites == (655,)
    assert mission.copy_scene.profession == 0 and mission.copy_scene.scene_class == 19
    assert mission.copy_scene.defeat_targets == (9000,)
    assert 657 not in missions


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "missing_client_accept",
        "unconfigured_client_predecessor",
        "wrong_logic",
        "profession_outside",
        "wrong_target_hint",
        "missing_target_hint",
        "missing_return",
        "no_interaction",
    ],
)
def test_server_backed_client_milestone_unlocks_the_group_copy(world, tmp_path, problem):
    """Keep the explicit client milestone as a prerequisite for all admitted professions."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        client = next(row for row in data if row[0] == "655")
        for name, value in (
            ("IsClientMis", 1),
            ("LogicType", 14),
            ("EventTriggerID", -1),
            ("NextMisID0", 656),
            ("NextAlphaMisID0", -1),
            ("NextBetaMisID0", -1),
        ):
            client[header.index(name)] = str(value)
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        client = next(row for row in data if row[0] == "655")
        client[header.index("AceptNpcSceneID")] = "-1"
        client[header.index("AceptNpcDataID")] = "-1"
        copy = next(row for row in data if row[0] == "656")
        copy[header.index("TarNpcSceneID0")] = "-1"
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
    del rules[0]["event_id"]
    rules[0]["client_accept"] = {"logic_id": 501, "min_level": 1, "professions": [0, 1]}
    rules[0]["action"] = {"reach": {"point": "target", "radius": 0.25, "requires_interaction": True}}
    del rules[1]["branch"]
    del rules[1]["action"]["copy_scene"]["profession"]
    del rules[1]["action"]["copy_scene"]["return_position"]
    rules[1]["action"]["copy_scene"]["professions"] = [0, 1]
    rules[1]["mounted_target_scene"] = -1
    rules[1]["return_point"] = "giver"
    if problem == "missing_client_accept":
        del rules[0]["client_accept"]
    elif problem == "unconfigured_client_predecessor":
        rules.pop(0)
    elif problem == "wrong_logic":
        rules[0]["client_accept"]["logic_id"] = 999
    elif problem == "profession_outside":
        rules[0]["client_accept"]["professions"] = [0, 4]
    elif problem == "wrong_target_hint":
        rules[1]["mounted_target_scene"] = 18
    elif problem == "missing_target_hint":
        del rules[1]["mounted_target_scene"]
    elif problem == "missing_return":
        del rules[1]["return_point"]
    elif problem == "no_interaction":
        rules[0]["action"]["reach"]["requires_interaction"] = False
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    missions = parse_missions(game_options(world)[1]["quest"])
    milestone, copy = missions[655], missions[656]
    assert milestone.npc is None and milestone.client_accept.allowed_professions == (0, 1)
    assert milestone.requires_interaction and milestone.prerequisites == (831,)
    assert copy.prerequisites == (655,) and copy.copy_scene.allowed_professions == (0, 1)
    assert copy.copy_scene.return_position == (0.25, 2.5, 0.25)


@pytest.mark.parametrize("problem", [None, "without_opt_in", "without_branch", "server_source", "automatic_commit"])
def test_client_copy_requires_an_explicit_server_backing_rule(world, tmp_path, problem):
    """Keep the normal catalog behavior unless a client-side copy has a complete authored test route."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        row = next(row for row in data if row[0] == "656")
        row[header.index("IsClientMis")] = "0" if problem == "server_source" else "1"
        if problem == "automatic_commit":
            row[header.index("AutoComit")] = "1"
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
    if problem != "without_opt_in":
        rules[1]["client_copy"] = True
    if problem == "without_branch":
        del rules[1]["branch"]
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    mission = parse_missions(game_options(world)[1]["quest"])[656]
    assert mission.npc.data_id == 39 and mission.turn_in_npc.data_id == 39
    assert mission.copy_scene.defeat_targets == (9000,)
    assert mission.copy_scene.allowed_professions == (0,)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "missing_selection",
        "wrong_column",
        "wrong_source",
        "unknown_route",
        "duplicate",
        "manual_row",
        "wrong_trigger",
        "acceptance_npc",
        "automatic_interaction_predecessor",
    ],
)
def test_automatic_delivery_selects_an_explicit_mounted_predecessor(world, tmp_path, problem):
    """An automatic reward-ready delivery may use only an explicitly selected source link."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        header.extend(("NextMisID1", "AutoAcceptTrigerType"))
        for row in data:
            row.extend(("-1", "2" if row[0] == "656" and problem == "wrong_trigger" else "1"))
            if row[0] == "655" and problem == "automatic_interaction_predecessor":
                row[header.index("IsClientMis")] = "1"
                row[header.index("LogicType")] = "14"
                row[header.index("AutoComit")] = "1"
            if row[0] in ("655", "657"):
                row[header.index("NextMisID1")] = "656"
                row[header.index("NextAlphaMisID0")] = "-1"
            elif row[0] == "656":
                row[header.index("IsClientMis")] = "1"
                row[header.index("LogicType")] = "3"
                row[header.index("AutoAccept")] = "0" if problem == "manual_row" else "1"
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        row = next(row for row in data if row[0] == "656")
        giver = next(row for row in data if row[0] == "655")
        for name in ("TarNpcSceneID0", "TarNpcDataID0", "TarPosX0", "TarPosY0", "TarPosZ0"):
            row[header.index(name)] = giver[header.index(name)]
        if problem == "automatic_interaction_predecessor":
            for name in ("ComitNpcSceneID", "ComitNpcDataID", "ComitPosX", "ComitPosY", "ComitPosZ", "TarNpcDataID0"):
                giver[header.index(name)] = "-1"
        if problem != "acceptance_npc":
            for name in ("AceptNpcSceneID", "AceptNpcDataID", "AceptPosX", "AceptPosY", "AceptPosZ"):
                row[header.index(name)] = "-1"
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
    edge = {"mission_id": 655, "column": "NextMisID1"}
    target = {"limit_id": 102, "logic_id": 502, "action": {"complete_on_accept": True}, "automatic_from": [edge]}
    if problem == "missing_selection":
        del target["automatic_from"]
    elif problem == "wrong_column":
        edge["column"] = "NextMisID0"
    elif problem == "wrong_source":
        edge["mission_id"] = 831
    elif problem == "unknown_route":
        target["automatic_from"].append({"mission_id": 657, "column": "NextMisID1"})
    elif problem == "duplicate":
        target["automatic_from"].append(dict(edge))
    if problem == "automatic_interaction_predecessor":
        rules[0].update(
            client_action=True,
            turn_in_on_interaction=True,
            action={"reach": {"point": "target", "radius": 0.5, "requires_interaction": True}},
        )
    world.game_mission_rules.write_text(json.dumps([target, rules[0]]))
    if problem not in (None, "automatic_interaction_predecessor"):
        with pytest.raises(ValueError):
            game_options(world)
        return
    missions = parse_missions(game_options(world)[1]["quest"])
    assert missions[655].auto_accept_next == 656
    assert missions[655].turn_in_on_interaction is (problem == "automatic_interaction_predecessor")
    assert missions[656].prerequisites == (655,)
    assert missions[656].npc is None and missions[656].complete_on_accept
    assert not missions[656].can_abandon
    assert missions[656].turn_in_npc.data_id == 39
    assert 657 not in missions and missions[831].auto_accept_next is None


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "with_client_copy",
        "missing_declaration",
        "omitted_alternative",
        "unknown_alternative",
        "duplicate",
        "wrong_column",
        "no_available_route",
    ],
)
def test_explicit_alternatives_preserve_only_configured_prerequisite_routes(world, tmp_path, problem):
    """An incomplete graph may admit only the implemented members of a verified OR condition."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        header.append("NextMisID1")
        for row in data:
            row.append("-1")
            if row[0] in ("656", "657"):
                column = "NextMisID1" if row[0] == "657" and problem == "wrong_column" else "NextMisID0"
                row[header.index(column)] = "658"
            if row[0] == "657":
                row[header.index("IsClientMis")] = "1"
        terminal = next(row for row in data if row[0] == "655").copy()
        for name, value in (
            ("Id", 658),
            ("LimitID", 104),
            ("LogicID0", 504),
            ("EventTriggerID", -1),
            ("NextAlphaMisID0", -1),
            ("NextBetaMisID0", -1),
        ):
            terminal[header.index(name)] = str(value)
        data.append(terminal)
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        terminal = next(row for row in data if row[0] == "655").copy()
        terminal[0] = "658"
        data.append(terminal)
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")

    final = {
        "limit_id": 104,
        "logic_id": 504,
        "prerequisite_alternatives": [656, 657],
        "action": {"complete_on_accept": True},
    }
    if problem == "missing_declaration":
        del final["prerequisite_alternatives"]
    elif problem == "omitted_alternative":
        final["prerequisite_alternatives"] = [656]
    elif problem == "unknown_alternative":
        final["prerequisite_alternatives"] = [656, 657, 999]
    elif problem == "duplicate":
        final["prerequisite_alternatives"].append(657)
    elif problem == "no_available_route":
        rules.pop()
    elif problem == "with_client_copy":
        world.game_extra_scene[-1]["npcs"].append(
            {"server_id": 9001, "data_id": 761, "position": [0.25, 2.5, 0.25], "level": 1, "force": 3}
        )
        rules.append(
            {
                "limit_id": 103,
                "logic_id": 503,
                "client_copy": True,
                "branch": {"column": "NextBetaMisID0", "profession": 1},
                "action": {
                    "copy_scene": {
                        "scene_class": 19,
                        "min_level": 1,
                        "profession": 1,
                        "excluded_missions": [656],
                        "defeat_targets": [9001],
                        "return_position": [0.25, 2.5, 0.25],
                    }
                },
            }
        )
    world.game_mission_rules.write_text(json.dumps([final, *rules]))
    if problem not in (None, "with_client_copy"):
        with pytest.raises(ValueError):
            game_options(world)
        return
    missions = parse_missions(game_options(world)[1]["quest"])
    assert missions[658].prerequisites == ((656, 657) if problem == "with_client_copy" else (656,))
    assert missions[656].copy_scene.allowed_professions == (0,)
    if problem == "with_client_copy":
        assert missions[657].copy_scene.allowed_professions == (1,)
    else:
        assert 657 not in missions


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "missing_opt_in",
        "server_source",
        "mounted_delivery",
        "other_scene",
        "no_interaction",
        "target_actor",
        "automatic_commit",
        "configured_automatic_commit",
        "missing_source_flag",
        "missing_event",
        "different_event",
        "incompatible_type",
        "server_auto_commit",
        "no_commit_interaction",
    ],
)
def test_client_action_requires_an_explicit_npc_route_and_authorized_area_delivery(world, tmp_path, problem):
    """Model a client action with a normal giver and explicitly configured delivery mode."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    auto_commit = problem in (
        "configured_automatic_commit",
        "missing_source_flag",
        "missing_event",
        "different_event",
        "incompatible_type",
        "no_commit_interaction",
        "server_auto_commit",
    )
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        row = next(row for row in data if row[0] == "655")
        row[header.index("IsClientMis")] = "0" if problem in ("server_source", "server_auto_commit") else "1"
        row[header.index("LogicType")] = "3" if problem in ("incompatible_type", "server_auto_commit") else "14"
        if problem == "automatic_commit" or (auto_commit and problem != "missing_source_flag"):
            row[header.index("AutoComit")] = "1"
        if problem == "missing_event":
            row[header.index("EventTriggerID")] = "-1"
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        row = next(row for row in data if row[0] == "655")
        if problem not in ("mounted_delivery", "server_auto_commit"):
            for name in ("ComitNpcSceneID", "ComitNpcDataID", "ComitPosX", "ComitPosY", "ComitPosZ"):
                row[header.index(name)] = "-1"
        row[header.index("TarNpcSceneID0")] = "18" if problem == "other_scene" else "17"
        row[header.index("TarNpcDataID0")] = "39" if problem == "target_actor" else "-1"
        row[header.index("TarPosX0")] = "0.75"
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
    rules[0]["action"] = {
        "reach": {
            "point": "delivery" if problem == "server_auto_commit" else "target",
            "radius": 0.5,
            "requires_interaction": problem not in ("no_interaction", "no_commit_interaction"),
        }
    }
    if problem not in ("missing_opt_in", "server_auto_commit"):
        rules[0]["client_action"] = True
    if auto_commit:
        rules[0]["turn_in_on_interaction"] = True
    if problem == "missing_event":
        del rules[0]["event_id"]
    elif problem == "different_event":
        rules[0]["event_id"] = 601
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem not in (None, "configured_automatic_commit"):
        with pytest.raises(ValueError):
            game_options(world)
        return
    missions = parse_missions(game_options(world)[1]["quest"])
    action = missions[655]
    assert action.npc.data_id == 39 and action.turn_in_npc.data_id is None
    assert action.requires_interaction and action.action == action.turn_in_npc.area
    assert action.turn_in_on_interaction is auto_commit
    assert action.action.position == (0.75, 2.5, 0.25)
    assert missions[656].prerequisites == (655,)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "no_invitation",
        "wrong_logic",
        "different_professions",
        "plain_battle",
        "empty_objective",
        "mounted_giver",
        "client_source",
    ],
)
def test_client_requested_server_copy_uses_ordinary_admission(world, tmp_path, problem):
    """A mounted server copy without a giver accepts only its explicit client invitation."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        parent = next(row for row in data if row[0] == "655")
        parent[header.index("NextMisID0")] = "656"
        parent[header.index("NextAlphaMisID0")] = "-1"
        parent[header.index("NextBetaMisID0")] = "-1"
        row = next(row for row in data if row[0] == "656")
        row[header.index("IsClientMis")] = "1" if problem == "client_source" else "0"
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        row = next(row for row in data if row[0] == "656")
        if problem != "mounted_giver":
            for name in ("AceptNpcSceneID", "AceptNpcDataID", "AceptPosX", "AceptPosY", "AceptPosZ"):
                row[header.index(name)] = "-1"
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
    del rules[1]["branch"]
    if problem != "no_invitation":
        rules[1]["client_accept"] = {
            "logic_id": 999 if problem == "wrong_logic" else 502,
            "min_level": 1,
            "profession": 1 if problem == "different_professions" else 0,
        }
    if problem not in ("plain_battle", "empty_objective"):
        rules[1]["action"]["copy_scene"]["events"] = [{"cutscene": 33}]
    elif problem == "empty_objective":
        del rules[1]["action"]["copy_scene"]["defeat_targets"]
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem not in (None, "plain_battle"):
        with pytest.raises(ValueError):
            game_options(world)
        return
    mission = parse_missions(game_options(world)[1]["quest"])[656]
    assert mission.npc is None and mission.client_accept.logic_id == 502
    assert mission.client_accept.allowed_professions == mission.copy_scene.allowed_professions == (0,)
    assert mission.copy_scene.defeat_targets == (9000,)
    assert bool(mission.copy_scene.events) is (problem is None)
    assert mission.copy_scene.enter_on_accept is (problem is None)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "missing_kind",
        "missing_target",
        "missing_actor",
        "different_radius",
        "other_scene",
        "no_auto_commit",
        "mounted_delivery",
        "existing_npc",
        "wrong_point",
    ],
)
def test_client_object_commit_requires_local_catalog_actor_and_matching_radius(world, tmp_path, problem):
    """Authorize a client object without registering a second actor.

    Args:
        world: Local world settings for the mounted test tables.
        tmp_path: Isolated catalog and rule directory.
        problem: Invalid rule or catalog condition, or None for a valid interaction.
    """
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    target_id = {"missing_target": -1, "existing_npc": 39}.get(problem, 762)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        row = next(row for row in data if row[0] == "655")
        row[header.index("IsClientMis")] = "1"
        row[header.index("LogicType")] = "14"
        row[header.index("AutoComit")] = "0" if problem == "no_auto_commit" else "1"
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        row = next(row for row in data if row[0] == "655")
        if problem != "mounted_delivery":
            for name in ("ComitNpcSceneID", "ComitNpcDataID", "ComitPosX", "ComitPosY", "ComitPosZ"):
                row[header.index(name)] = "-1"
        row[header.index("TarNpcSceneID0")] = "18" if problem == "other_scene" else "17"
        row[header.index("TarNpcDataID0")] = str(target_id)
        row[header.index("TarPosX0")] = "0.75"
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        if problem != "missing_actor":
            actors = path.with_name("NpcAttr_JD.txt")
            actors.write_text(actors.read_text() + "762\t1\t1\t0.5\n")
    reach = {
        "point": "delivery" if problem == "wrong_point" else "target",
        "radius": {"existing_npc": 2, "different_radius": 1}.get(problem, 0.5),
        "requires_interaction": True,
    }
    if problem != "missing_kind":
        reach["target_kind"] = "object"
    rules[0].update(
        client_action=True,
        turn_in_on_interaction=problem != "no_auto_commit",
        action={"reach": reach},
    )
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    scene, options = game_options(world)
    action = parse_missions(options["quest"])[655]
    assert action.requires_interaction and action.turn_in_on_interaction
    assert action.action.radius == action.turn_in_npc.area.radius == 0.5
    assert action.action.position == action.turn_in_npc.area.position
    assert action.turn_in_npc.data_id is None
    assert all(actor.data_id != target_id for actor in scene.npcs)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "no_selection",
        "actor_delivery",
        "no_interaction",
        "unmatched_auto",
        "third_link",
        "timer",
        "copy",
        "actor_target",
        "other_position",
        "other_map",
    ],
)
def test_area_delivery_beside_automatic_followup(world, tmp_path, problem):
    """Allow a marked area interaction beside a separately configured automatic delivery."""
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        header.extend(("NextMisID1", "AutoAcceptTrigerType"))
        for row in data:
            row.extend(("-1", "1"))
            if row[0] == "655":
                row[header.index("NextAlphaMisID0")] = "-1"
                row[header.index("NextBetaMisID0")] = "831" if problem == "third_link" else "-1"
                row[header.index("NextMisID0")] = "657"
                row[header.index("NextMisID1")] = "656"
            if row[0] in ("656", "657"):
                row[header.index("LogicType")] = "3"
                row[header.index("AutoAccept")] = str(int(row[0] == "656"))
                row[header.index("AutoComit")] = str(int(row[0] == "657"))
                if row[0] == "657" and problem in ("timer", "copy"):
                    row[header.index("LogicType")] = "12" if problem == "timer" else "7"
        path.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
        locations = path.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in locations.read_text().splitlines()]
        giver = next(row for row in data if row[0] == "655")
        for key in ("656", "657"):
            row = giver.copy()
            row[0] = key
            if key == "656":
                for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"):
                    row[header.index("Acept" + field)] = "-1"
            else:
                if problem != "actor_delivery":
                    row[header.index("ComitNpcDataID")] = "-1"
                if problem != "actor_target":
                    row[header.index("TarNpcDataID0")] = "-1"
                if problem == "other_position":
                    row[header.index("TarPosX0")] = "0.75"
                if problem == "other_map":
                    row[header.index("TarNpcSceneID0")] = "19"
            data = [item for item in data if item[0] != key] + [row]
        locations.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
    automatic = {
        "limit_id": 102,
        "logic_id": 502,
        "action": {"complete_on_accept": True},
        "automatic_from": [{"mission_id": 655, "column": "NextMisID1"}],
    }
    area = {
        "limit_id": 103,
        "logic_id": 503,
        "turn_in_on_interaction": problem != "no_selection",
        "action": {"reach": {"point": "delivery", "radius": 0.5, "requires_interaction": problem != "no_interaction"}},
    }
    selected = [rules[0], area]
    if problem != "unmatched_auto":
        selected.append(automatic)
    world.game_mission_rules.write_text(json.dumps(selected))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    missions = parse_missions(game_options(world)[1]["quest"])
    assert missions[655].auto_accept_next == 656
    assert missions[657].prerequisites == (655,)
    assert missions[657].npc.data_id == 39 and missions[657].turn_in_npc.data_id is None
    assert missions[657].requires_interaction and missions[657].turn_in_on_interaction


def test_client_step_cannot_be_a_separate_quest(world, tmp_path):
    """Reject an authored quest that also appears as a client-only step."""
    setup_guide_deliveries(world, tmp_path)
    world.game_quest = [{"mission_id": 4213}]
    world.game_mission_rules = tmp_path / "contacts.json"
    world.game_mission_rules.write_text(
        json.dumps([dict(limit_id=101, logic_id=501, client_steps=[4213], action={"complete_on_accept": True})])
    )
    with pytest.raises(ValueError, match="Client steps already configured as quests.*4213"):
        game_options(world)


@pytest.mark.parametrize(
    ("bonus_id", "fallback_reward", "error"),
    [
        (0, {"experience": 2, "silver": 5}, None),
        (-1, {"experience": 0, "silver": 0, "skill_soul": 7}, None),
        (0, None, "Missing bonus reference"),
        (94, None, None),
        (94, {"experience": 2, "silver": 5}, "Fallback reward conflicts with bonus reference"),
        (0, {"experience": -1, "silver": 5}, "fallback_reward"),
        (0, {"experience": 2}, "fallback_reward"),
        (0, {"experience": 2, "silver": 5, "unexpected": 1}, "fallback_reward"),
    ],
)
def test_authored_fallback_reward_requires_missing_bonus_reference(world, tmp_path, bonus_id, fallback_reward, error):
    """Use a locally authored reward only when the numeric reward reference is absent.

    Args:
        world: Launch options for synthetic cities.
        tmp_path: Disposable mission catalog and configuration.
        bonus_id: Numeric source reference for the continuation.
        fallback_reward: Optional explicit reward from the author.
        error: Expected failure diagnostic, or None for a valid rule.
    """
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7901, 960101, 970101, 3, 2.5, bonus_id=bonus_id)
    rule = {"limit_id": 960101, "logic_id": 970101, "action": {"complete_on_accept": True}}
    if fallback_reward is not None:
        rule["fallback_reward"] = fallback_reward
    world.game_mission_rules = tmp_path / "synthetic-fallback.json"
    world.game_mission_rules.write_text(json.dumps([rule]))
    if error is not None:
        with pytest.raises(ValueError, match=error):
            game_options(world)
        return
    _, options = game_options(world)
    mission = parse_missions(options["quest"])[7901]
    expected = fallback_reward or {"experience": 94, "silver": 11}
    assert (mission.experience, mission.silver, mission.skill_soul) == (
        expected["experience"],
        expected["silver"],
        expected.get("skill_soul", 0),
    )


@pytest.mark.parametrize(
    ("logic_type", "open_at_npc", "linked", "target_id", "error"),
    [
        (3, True, False, 39, None),
        (5, True, False, 0, None),
        (5, True, True, 0, "Independent NPC mission"),
        (12, True, False, 39, None),
        (3, False, True, 39, None),
        (3, False, False, 39, "Missing prerequisite route"),
        (3, True, True, 39, "Independent NPC mission"),
        (7, True, False, 39, "Unsupported authored action"),
        (7, False, True, 0, None),
        (7, True, False, 0, "Unsupported authored action"),
        (7, False, True, 52, "Unsupported authored action"),
        (3, True, False, 52, "Unsupported authored action"),
    ],
)
def test_independent_npc_offers(world, tmp_path, logic_type, open_at_npc, linked, target_id, error):
    """Allow explicit, local side jobs without dropping any existing dependency.

    Args:
        world: Launch options for synthetic cities.
        tmp_path: Isolated catalog and TOML documents.
        logic_type: Objective type in the catalog.
        open_at_npc: Whether to allow a new independent offer.
        linked: Whether another mission leads to this one.
        target_id: Mounted objective actor.
        error: Expected diagnostic, or None for an admitted offer.
    """
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7411, 960101, 960102, logic_type, 2.5, target_npc_id=target_id)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        data[-1][header.index("MisType")] = "4"
        if not linked:
            parent = next(row for row in data if row[0] == "831")
            parent[header.index("NextMisID0")] = "-1"
        path.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
    timed = logic_type == 12 or (logic_type == 7 and (linked or not target_id))
    action = "countdown_seconds = 6" if timed else "complete_on_accept = true"
    if logic_type == 5:
        action = 'reach = { point = "target", radius = 0.5, requires_interaction = false }'
    world.game_mission_rules = tmp_path / "offers.toml"
    world.game_mission_rules.write_text(
        "[[rules]]\nmission_id = 7411\nlimit_id = 960101\nlogic_id = 960102\n"
        f"open_at_npc = {str(open_at_npc).lower()}\n[rules.action]\n{action}\n"
    )
    if error:
        with pytest.raises(ValueError, match=error):
            game_options(world)
        return
    _, options = game_options(world)
    offer = parse_missions(options["quest"])[7411]
    assert offer.prerequisites == ((831,) if linked else ())
    assert offer.npc.data_id == offer.turn_in_npc.data_id == 39
    assert not offer.start_professions and not offer.turn_in_on_interaction
    assert offer.countdown_seconds == (6 if timed else None)


@pytest.mark.parametrize("problem", [None, "no_swim", "dry", "wrong_script", "wrong_actor", "out_of_bounds"])
def test_submerged_copy_requires_the_mounted_water_target(world, tmp_path, problem):
    """Bind the copy interaction to an underwater point and the previous mission.

    Args:
        world: Disposable mounted world.
        tmp_path: Isolated catalog and terrain.
        problem: Optional route inconsistency.
    """
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    destination = world.game_extra_scene[-1]
    terrain = tmp_path / "lagoon.poles"
    land = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    water = struct.pack("<IBBHH", 0, 0, 1, 250, 100)
    terrain.write_bytes(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10, 3, 1) + land + land + water)
    destination.update(ground_poles=str(terrain), npcs=[], allow_pole_swim=problem != "no_swim", environment_id=-1)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        for table, changes in (
            (path, {655: {"NextAlphaMisID0": -1, "NextBetaMisID0": -1, "NextMisID0": 656}, 656: {"ScriptID": 88}}),
            (
                path.with_name("MisDictionary_JD.txt"),
                {
                    656: {
                        "TarNpcDataID0": 761 if problem == "wrong_actor" else -1,
                        "TarPosX0": {"dry": 0.25, "out_of_bounds": 11}.get(problem, 1.25),
                        "TarPosY0": 2.5 if problem == "dry" else 2.1,
                        "TarPosZ0": 0.25,
                    }
                },
            ),
        ):
            header, *data = [line.split("\t") for line in table.read_text().splitlines()]
            for row in data:
                for field, value in changes.get(int(row[0]), {}).items():
                    row[header.index(field)] = str(value)
            table.write_text("\n".join("\t".join(row) for row in (header, *data)) + "\n")
    rules[1] = {
        "limit_id": 102,
        "logic_id": 502,
        "script_id": 87 if problem == "wrong_script" else 88,
        "action": {"submerged_radius": 0.15, "time_limit_seconds": 300},
    }
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    mission = parse_missions(game_options(world)[1]["quest"])[656]
    assert mission.prerequisites == (655,)
    assert mission.copy_scene.scene_class == 19
    assert mission.copy_scene.allowed_professions == (0, 1)
    assert mission.copy_scene.time_limit_seconds == 300
    assert not mission.copy_scene.enter_on_accept
    (phase,) = mission.copy_scene.events
    assert phase.interaction.position == (1.25, 2.1, 0.25)
    assert phase.interaction.radius == 0.15
    assert mission.copy_scene.return_position == mission.npc.area.position


@pytest.mark.parametrize("problem", [None, "delivery", "target", "local", "automatic", "no_event", "zero"])
def test_departure_conversation_uses_only_the_giver(world, tmp_path, problem):
    """Require the local conversation before a later cross-map objective.

    Args:
        world: Synthetic mounted two-city profile.
        tmp_path: Temporary data root.
        problem: Optional conflict with the conversation-only interpretation.
    """
    from pwm.game.global_missions import parse_missions

    rules = setup_authored_copy_rules(world, tmp_path)
    for path in tmp_path.rglob("MisDictionary_JD.txt"):
        header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
        row = next(fields for fields in rows if fields[0] == "655")
        if problem != "delivery":
            for name in ("ComitNpcSceneID", "ComitNpcDataID", "ComitPosX", "ComitPosY", "ComitPosZ"):
                row[header.index(name)] = "-1"
        row[header.index("TarNpcSceneID0")] = {"local": "17", "zero": "0"}.get(problem, "19")
        row[header.index("TarNpcDataID0")] = "39" if problem == "target" else "-1"
        path.write_text("\n".join("\t".join(row) for row in (header, *rows)) + "\n")
    rules[0]["action"] = {"reach": {"point": "giver", "radius": 0.5, "requires_interaction": problem != "automatic"}}
    if problem == "no_event":
        del rules[0]["event_id"]
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, opts = game_options(world)
    quest = parse_missions(opts["quest"])[655]
    assert quest.npc == quest.turn_in_npc
    assert quest.scene_class == 17 and quest.requires_interaction
    assert quest.action.position == quest.npc.area.position and quest.action.radius == 0.5


@pytest.mark.parametrize(
    ("parent", "mission_id", "limit_id", "logic_id"),
    [(831, 7107, 901017, 902017), (854, 7108, 901018, 902018)],
)
@pytest.mark.parametrize("problem", [None, "destination", "script", "manual_commit", "public_map"])
def test_mounted_arrival_preserves_distinct_source_and_private_destination(
    world, tmp_path, parent, mission_id, limit_id, logic_id, problem
):
    """Bind the same authored travel type to different mounted sources.

    Args:
        world: Launch options for synthetic cities.
        tmp_path: Isolated catalog and rule documents.
        parent: Configured predecessor mission.
        mission_id: Arbitrary continuation identifier.
        limit_id: Matching authored limit.
        logic_id: Matching authored logic reference.
        problem: Optional deliberately incompatible route.
    """
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71, 72]
    add_synthetic_continuation(
        tmp_path, parent, mission_id, limit_id, logic_id, 7, 2.5, target_scene_id=910, target_npc_id=-1
    )
    for base in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in base.read_text().splitlines()]
        row = next(row for row in data if row[0] == str(mission_id))
        for field, value in (
            ("AutoComit", 0 if problem == "manual_commit" else 1),
            ("ScriptID", 701),
            ("IsCanAbandon", 0),
        ):
            row[header.index(field)] = str(value)
        base.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
        placements = base.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in placements.read_text().splitlines()]
        row = next(row for row in data if row[0] == str(mission_id))
        for field, value in (
            ("ComitNpcSceneID", 911 if problem == "destination" else 910),
            ("ComitNpcDataID", -1),
            *((f"ComitPos{axis}", -1) for axis in "XYZ"),
        ):
            row[header.index(field)] = str(value)
        placements.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
        base.with_name("SceneClass_JD.txt").write_text(
            "Id\tType\tSourceSceneClass\tCopySceneID\tIsOriginalWorldLoad\tBlockID\tEntry_x\tEntry_y\tEntry_z\n"
            "910\t2\t-1\t911\t1\t0\t0.25\t2.5\t0.25\n"
        )
    world.game_extra_scene.append(
        {
            "class_id": 910,
            "spawn": [0.25, 2.5, 0.25],
            "ground_poles": str(tmp_path / "map.poles"),
            "require_ground_contact": True,
            "exit_to": 17,
            "arrival_only": problem != "public_map",
        }
    )
    world.game_mission_rules = tmp_path / "arrival-rules.json"
    world.game_mission_rules.write_text(
        json.dumps(
            [
                {
                    "mission_id": mission_id,
                    "limit_id": limit_id,
                    "logic_id": logic_id,
                    "script_id": 702 if problem == "script" else 701,
                    "action": {"arrival_scene": 910},
                }
            ]
        )
    )
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, options = game_options(world)
    mission = parse_missions(options["quest"])[mission_id]
    assert mission.prerequisites == (parent,)
    assert mission.scene_class == (17 if parent == 831 else 18)
    assert mission.arrival_scene == 910 and mission.turn_in_npc is None
    assert not mission.complete_on_accept and not mission.turn_in_on_interaction


@pytest.mark.parametrize("endpoint", ["move_recipient", "report_at_area"])
def test_walking_job_requires_explicit_recipient_or_area(world, tmp_path, endpoint):
    """Distinguish a personal NPC move from a second local walking checkpoint.

    Args:
        world: Local test scene definitions.
        tmp_path: Writable mounted tables.
        endpoint: Reviewed form of the destination.
    """
    from pwm.game.global_missions import parse_missions

    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7105, 901015, 902015, 5, 2.5, target_npc_id=-1)
    for path in tmp_path.rglob("MisDictionary_JD.txt"):
        header, *data = [line.split("\t") for line in path.read_text().splitlines()]
        row = next(row for row in data if row[0] == "7105")
        row[header.index("ComitNpcDataID")] = (
            row[header.index("AceptNpcDataID")] if endpoint == "move_recipient" else "-1"
        )
        row[header.index("ComitPosX")] = "0.75" if float(row[header.index("AceptPosX")]) < 0.5 else "0.25"
        path.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
    rule = {
        "limit_id": 901015,
        "logic_id": 902015,
        "action": {"reach": {"point": "target", "radius": 0.5, "requires_interaction": False}},
    }
    world.game_mission_rules = tmp_path / "report.json"
    world.game_mission_rules.write_text(json.dumps([rule]))
    with pytest.raises(ValueError):
        game_options(world)
    rule[endpoint] = True
    world.game_mission_rules.write_text(json.dumps([rule]))
    _, options = game_options(world)
    quest = parse_missions(options["quest"])[7105]
    assert quest.npc.area.position != quest.turn_in_npc.area.position
    assert (quest.turn_in_npc.data_id is None) == (endpoint == "report_at_area")
    assert quest.move_recipient == (endpoint == "move_recipient")
    assert not quest.turn_in_on_interaction


@pytest.fixture
def arrival_walk_world(world, tmp_path):
    """Prepare a private walk between two layered cells with a single admitted parent.

    Args:
        world: Launch options for synthetic cities.
        tmp_path: Isolated catalog and profile files.

    Returns:
        The launch options with the travel and walk rows mounted.
    """
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7107, 901017, 902017, 7, 2.5, target_scene_id=910, target_npc_id=-1)
    add_synthetic_continuation(tmp_path, 7107, 7108, 901018, 902018, 5, 3.2, target_scene_id=910, target_npc_id=-1)
    for base in tmp_path.rglob("MisBase_JD.txt"):
        header, *data = [line.split("\t") for line in base.read_text().splitlines()]
        if "AutoAcceptTrigerType" not in header:
            header.append("AutoAcceptTrigerType")
            for row in data:
                row.append("1")
        for row in data:
            if row[0] in ("7107", "7108"):
                row[header.index("AutoComit")] = "1"
                row[header.index("ScriptID")] = "701"
                row[header.index("IsCanAbandon")] = "0"
            if row[0] == "7108":
                row[header.index("AutoAccept")] = "1"
        base.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
        placements = base.with_name("MisDictionary_JD.txt")
        header, *data = [line.split("\t") for line in placements.read_text().splitlines()]
        for row in data:
            if row[0] not in ("7107", "7108"):
                continue
            for field, value in (
                ("ComitNpcSceneID", 910),
                ("ComitNpcDataID", -1),
                *((f"ComitPos{axis}", -1) for axis in "XYZ"),
            ):
                row[header.index(field)] = str(value)
            if row[0] == "7108":
                for field, value in (
                    ("AceptNpcSceneID", 910),
                    ("AceptNpcDataID", -1),
                    *((f"AceptPos{axis}", -1) for axis in "XYZ"),
                ):
                    row[header.index(field)] = str(value)
        placements.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
        base.with_name("SceneClass_JD.txt").write_text(
            "Id\tType\tSourceSceneClass\tCopySceneID\tIsOriginalWorldLoad\tBlockID\tEntry_x\tEntry_y\tEntry_z\n"
            "910\t2\t-1\t911\t1\t0\t0.25\t2.5\t0.25\n"
        )
    floor = struct.pack("<IBBHHHH", 0, 2, 0, 250, 200, 500, 450)
    poles = tmp_path / "private.poles"
    poles.write_bytes(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10, 2, 1) + floor * 2)
    world.game_extra_scene.append(
        {
            "class_id": 910,
            "spawn": [0.25, 2.5, 0.25],
            "ground_poles": str(poles),
            "require_ground_contact": True,
            "exit_to": 17,
            "arrival_only": True,
        }
    )
    return world


@pytest.mark.parametrize("height", [None, 2.5, 3.2, 5.0])
def test_private_arrival_walk_requires_an_explicit_supported_height(arrival_walk_world, tmp_path, height):
    """Allow one authored layer while retaining the mounted horizontal target.

    Args:
        arrival_walk_world: Private arrival profile.
        tmp_path: Isolated catalog and profile files.
        height: Candidate authored surface height or absent correction.
    """
    from pwm.game.global_missions import parse_missions

    world = arrival_walk_world
    reach = {"point": "target", "radius": 0.2, "requires_interaction": False}
    if height is not None:
        reach["target_height"] = height
    world.game_mission_rules = tmp_path / "walk-rules.json"
    world.game_mission_rules.write_text(
        json.dumps(
            [
                {
                    "mission_id": 7107,
                    "limit_id": 901017,
                    "logic_id": 902017,
                    "script_id": 701,
                    "action": {"arrival_scene": 910},
                },
                {
                    "mission_id": 7108,
                    "limit_id": 901018,
                    "logic_id": 902018,
                    "script_id": 701,
                    "automatic_from": [{"mission_id": 7107, "column": "NextMisID0"}],
                    "turn_in_on_move": True,
                    "action": {"reach": reach},
                },
            ]
        )
    )
    if height != 2.5:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, options = game_options(world)
    missions = parse_missions(options["quest"])
    assert missions[7107].auto_accept_next == 7108
    assert missions[7108].action.position == (0.75, 2.5, 0.25)
    assert missions[7108].turn_in_on_move and missions[7108].turn_in_npc is None


@pytest.mark.parametrize("radius, valid", [(0.15, False), (0.2, True)])
def test_private_report_checks_full_target_distance(arrival_walk_world, tmp_path, radius, valid):
    """Require the delivery actor to be inside the authored three-dimensional radius.

    Args:
        arrival_walk_world: Private arrival profile.
        tmp_path: Isolated source table directory.
        radius: Assigned reach distance.
        valid: Whether the two offsets jointly fit inside the radius.
    """
    from pwm.game.global_missions import parse_missions

    world = arrival_walk_world
    for base in tmp_path.rglob("MisBase_JD.txt"):
        for path, updates in (
            (base, {"AutoComit": 0}),
            (
                base.with_name("MisDictionary_JD.txt"),
                {
                    "TarNpcDataID0": 39,
                    "TarPosX0": 0.625,
                    "TarPosY0": 2.5,
                    "TarPosZ0": 0.375,
                    "ComitNpcDataID": 39,
                    "ComitPosX": 0.75,
                    "ComitPosY": 2.5,
                    "ComitPosZ": 0.25,
                },
            ),
        ):
            header, *data = [line.split("\t") for line in path.read_text().splitlines()]
            row = next(row for row in data if row[0] == "7108")
            for key, value in updates.items():
                row[header.index(key)] = str(value)
            path.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")

    world.game_mission_rules = tmp_path / "report.toml"
    world.game_mission_rules.write_text(
        f"""[[rules]]
mission_id = 7107
limit_id = 901017
logic_id = 902017
script_id = 701
action = {{ arrival_scene = 910 }}

[[rules]]
mission_id = 7108
limit_id = 901018
logic_id = 902018
script_id = 701
automatic_from = [{{mission_id = 7107, column = "NextMisID0"}}]
arrival_report = true
action = {{reach = {{point = "delivery", radius = {radius}, requires_interaction = false}}}}
"""
    )
    if not valid:
        with pytest.raises(ValueError, match="Unsupported authored action"):
            game_options(world)
        return
    _, options = game_options(world)
    quest = parse_missions(options["quest"])[7108]
    assert quest.arrival_report and not quest.turn_in_on_move
    assert quest.turn_in_npc.data_id == 39
    assert quest.action.radius == radius


@pytest.mark.parametrize("problem", [None, "other_parent", "contact", "abandon", "target_actor"])
def test_plain_automatic_survey_requires_its_private_walking_parent(arrival_walk_world, tmp_path, problem):
    """Retain the previous walk and accept only its mounted automatic survey in the same scene."""
    from pwm.game.global_missions import parse_missions

    world = arrival_walk_world
    add_synthetic_continuation(tmp_path, 7108, 7109, 901019, 902019, 5, 2.5, target_scene_id=910, target_npc_id=-1)
    for base in tmp_path.rglob("MisBase_JD.txt"):
        locations = base.with_name("MisDictionary_JD.txt")
        for path, updates in (
            (
                base,
                {
                    "ScriptID": -1,
                    "EventTriggerID": -1,
                    "AutoAccept": 1,
                    "AutoComit": 1,
                    "IsCanAbandon": int(problem == "abandon"),
                },
            ),
            (
                locations,
                {
                    f"{prefix}{suffix}": -1
                    for prefix in ("Acept", "Comit")
                    for suffix in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ")
                }
                | {
                    "TarNpcDataID0": 39 if problem == "target_actor" else -1,
                    **({"ComitNpcSceneID": 910} if problem == "contact" else {}),
                },
            ),
        ):
            header, *data = [line.split("\t") for line in path.read_text().splitlines()]
            row = next(row for row in data if row[0] == "7109")
            for field, value in updates.items():
                row[header.index(field)] = str(value)
            path.write_text("\n".join("\t".join(row) for row in [header, *data]) + "\n")
    world.game_mission_rules = tmp_path / "survey-rules.json"
    world.game_mission_rules.write_text(
        json.dumps(
            [
                {
                    "mission_id": 7107,
                    "limit_id": 901017,
                    "logic_id": 902017,
                    "script_id": 701,
                    "action": {"arrival_scene": 910},
                },
                {
                    "mission_id": 7108,
                    "limit_id": 901018,
                    "logic_id": 902018,
                    "script_id": 701,
                    "automatic_from": [{"mission_id": 7107, "column": "NextMisID0"}],
                    "turn_in_on_move": True,
                    "action": {
                        "reach": {"point": "target", "radius": 0.2, "requires_interaction": False, "target_height": 2.5}
                    },
                },
                {
                    "mission_id": 7109,
                    "limit_id": 901019,
                    "logic_id": 902019,
                    "turn_in_on_move": True,
                    "automatic_from": [
                        {"mission_id": 7107 if problem == "other_parent" else 7108, "column": "NextMisID0"}
                    ],
                    "action": {"reach": {"point": "target", "radius": 0.2, "requires_interaction": False}},
                },
            ]
        )
    )
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    missions = parse_missions(game_options(world)[1]["quest"])
    assert missions[7108].auto_accept_next == 7109
    survey = missions[7109]
    assert survey.prerequisites == (7108,) and survey.scene_class == 910
    assert survey.turn_in_on_move and not survey.accept_in_arrival and survey.turn_in_npc is None
