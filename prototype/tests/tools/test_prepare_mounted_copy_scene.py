"""Prepare repeatable copy profiles from mounted geometry and authored opponents."""

import json
import struct

import pytest

from pwm.game.global_game import parse_scene


@pytest.fixture
def copy_tables(tmp_path):
    """Provide independent agreeing localized rows and a short synthetic terrain grid."""
    root = tmp_path / "cdn"
    for language in ("EN", "ES"):
        table = root / "UpdateResPackage" / "ResData" / language / "Table"
        table.mkdir(parents=True)
        (table / "SceneClass_JD.txt").write_text(
            "Id\tType\tSourceSceneClass\tCopySceneID\tScenePolesInfo\tEntry_x\tEntry_y\tEntry_z\n"
            "19\t2\t17\t99\t./Scene/trial.poles\t0.25\t2.4\t0.25\n"
        )
        (table / "NpcAttr_JD.txt").write_text("Id\tLevel\tForceId\n761\t1\t3\n762\t2\t3\n")
    maps = root / "SubResPackage" / "Map"
    maps.mkdir(parents=True)
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    (maps / "trial.poles").write_bytes(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10, 2, 1) + floor * 2)
    return root


@pytest.mark.parametrize(
    "problem", [None, "wrong_source", "duplicate_actor", "duplicate_position", "unreachable", "missing_npc"]
)
def test_prepare_mounted_copy_profile(copy_tables, problem):
    """Resolve Entry and actors without requiring copied terrain coordinates in the authored layout."""
    from prepare_mounted_copy_scene import copy_scene_profile

    layout = {
        "class_id": 19,
        "source_scene": 17,
        "move_speed": 3.6,
        "actors": [
            {"server_id": 9000, "data_id": 761, "offset": [0, 0]},
            {"server_id": 9001, "data_id": 762, "offset": [0.5, 0]},
        ],
    }
    if problem == "wrong_source":
        layout["source_scene"] = 18
    elif problem == "duplicate_actor":
        layout["actors"][1]["server_id"] = 9000
    elif problem == "duplicate_position":
        layout["actors"][1]["offset"] = [0, 0]
    elif problem == "unreachable":
        layout["actors"][1]["offset"] = [5, 5]
    elif problem == "missing_npc":
        layout["actors"][1]["data_id"] = 9999
    if problem:
        with pytest.raises(ValueError):
            copy_scene_profile(copy_tables, layout)
        return
    profile = copy_scene_profile(copy_tables, layout)
    scene = parse_scene(profile)
    assert scene.spawn == (0.25, 2.5, 0.25) and scene.exit_to == 17
    assert scene.require_ground_contact
    assert [(npc.server_id, npc.data_id, npc.position, npc.level, npc.force) for npc in scene.npcs] == [
        (9000, 761, (0.25, 2.5, 0.25), 1, 3),
        (9001, 762, (0.75, 2.5, 0.25), 2, 3),
    ]


@pytest.mark.parametrize("swim", [False, True])
def test_prepared_copy_water_movement_respects_explicit_opt_in(copy_tables, swim):
    """Keep assignment on land while allowing optional movement within a water layer.

    Args:
        copy_tables: Synthetic copy with a registered dry entry.
        swim: Whether to enable movement in water in the generated profile.
    """
    from prepare_mounted_copy_scene import copy_scene_profile

    poles = copy_tables / "SubResPackage/Map/trial.poles"
    water = struct.pack("<IBBHH", 0, 0, 1, 250, 150)
    poles.write_bytes(poles.read_bytes()[: -len(water)] + water)
    layout = {"class_id": 19, "source_scene": 17, "move_speed": 3.6, "actors": []}
    if swim:
        layout["allow_pole_swim"] = True
    profile = copy_scene_profile(copy_tables, layout)
    scene = parse_scene(profile)
    assert scene.spawn == (0.25, 2.5, 0.25)
    surface = (0.75, 2.5, 0.25)
    assert scene.accepts_move(scene.spawn, surface) is swim
    assert scene.accepts_entry_position((0.75, 2.0, 0.25), scene.ground_profile) is swim
    assert not scene.accepts_entry_position((0.75, 1.0, 0.25), scene.ground_profile)
    assert not scene.accepts_entry_position((0.75, 3.0, 0.25), scene.ground_profile)


def test_prepare_copy_cli_preserves_its_authored_layout(copy_tables, capsys):
    """Export only the generated profile and reject overwriting the input layout."""
    from prepare_mounted_copy_scene import main

    layout = copy_tables.parent / "layout.json"
    layout.write_text(
        json.dumps(
            {
                "class_id": 19,
                "source_scene": 17,
                "move_speed": 3.6,
                "actors": [{"server_id": 9000, "data_id": 761, "offset": [0, 0]}],
            }
        )
    )
    original = layout.read_text()
    arguments = ["--cdn-root", str(copy_tables), "--layout", str(layout), "--output"]
    output = layout.parent / "generated.json"
    main([*arguments, str(output)])
    assert json.loads(output.read_text())["class_id"] == 19
    with pytest.raises(SystemExit) as failure:
        main([*arguments, str(layout)])
    assert failure.value.code == 2
    assert layout.read_text() == original
    previous = output.read_bytes()
    layout.write_text('{"allow_pole_swim":false,"allow_pole_swim":true,' + original[1:])
    with pytest.raises(SystemExit) as failure:
        main([*arguments, str(output)])
    assert failure.value.code == 2
    assert "Duplicate JSON field 'allow_pole_swim'" in capsys.readouterr().err
    assert output.read_bytes() == previous


@pytest.mark.parametrize("entry", [[0.75, 2.4, 0.25], [2, 2.5, 0.25], [0.75, 5, 0.25]])
def test_story_entry_uses_checked_coordinates_instead_of_the_generic_map_entry(copy_tables, entry):
    """Keep checked story entries available for recovery on shared terrain.

    Args:
        copy_tables: Synthetic private map and actor resources.
        entry: Candidate story entrance on or outside the checked floor.
    """
    from prepare_mounted_copy_scene import copy_scene_profile

    layout = {
        "class_id": 19,
        "source_scene": 17,
        "move_speed": 3.6,
        "actors": [{"server_id": 9000, "data_id": 761, "offset": [-0.5, 0]}],
        "story_entry": entry,
    }
    if entry != [0.75, 2.4, 0.25]:
        with pytest.raises(ValueError):
            copy_scene_profile(copy_tables, layout)
        return
    scene = parse_scene(copy_scene_profile(copy_tables, layout))
    assert scene.spawn == (0.75, 2.5, 0.25)
    assert scene.safe_point_fallback == scene.spawn
    assert scene.npcs[0].position == (0.25, 2.5, 0.25)
    with pytest.raises(ValueError):
        copy_scene_profile(copy_tables, layout | {"spawn_height_fallback": 2.5})


@pytest.mark.parametrize("fallback", [None, 2.0, 2.5])
def test_prepare_story_copy_requires_an_explicit_unique_floor_fallback(copy_tables, fallback):
    """Use a checked authored floor only when the mounted arrival height is unusable."""
    from prepare_mounted_copy_scene import copy_scene_profile

    for path in copy_tables.rglob("SceneClass_JD.txt"):
        path.write_text(path.read_text().replace("0.25\t2.4\t0.25", "0.25\t4.0\t0.25"))
    layout = {"class_id": 19, "source_scene": 17, "move_speed": 3.6, "actors": [], "environment_id": -1}
    if fallback is not None:
        layout["spawn_height_fallback"] = fallback
    if fallback != 2.5:
        with pytest.raises(ValueError):
            copy_scene_profile(copy_tables, layout)
        return
    profile = copy_scene_profile(copy_tables, layout)
    scene = parse_scene(profile)
    assert scene.spawn == (0.25, 2.5, 0.25)
    assert scene.environment_id == -1 and not scene.npcs


@pytest.mark.parametrize(
    "problem", [None, "other_scene", "missing_npc", "unknown_mission", "off_ground", "mixed_layout"]
)
def test_prepare_mounted_copy_actor_uses_the_mission_target(copy_tables, problem):
    """Resolve a source quest actor and its actual target position in the selected copy."""
    from prepare_mounted_copy_scene import copy_scene_profile

    for table in copy_tables.rglob("SceneClass_JD.txt"):
        table.with_name("MisDictionary_JD.txt").write_text(
            "Id\tTarNpcSceneID0\tTarNpcDataID0\tTarPosX0\tTarPosY0\tTarPosZ0\n"
            + f"42\t{18 if problem == 'other_scene' else 19}\t{999 if problem == 'missing_npc' else 762}\t0.75\t{4.0 if problem == 'off_ground' else 2.4}\t0.25\n"
        )
    actor = {"server_id": 9000, "target_mission_id": 99 if problem == "unknown_mission" else 42}
    if problem == "mixed_layout":
        actor.update(data_id=761, offset=[0, 0])
    layout = {"class_id": 19, "source_scene": 17, "move_speed": 3.6, "actors": [actor]}
    if problem:
        with pytest.raises(ValueError):
            copy_scene_profile(copy_tables, layout)
        return
    scene = parse_scene(copy_scene_profile(copy_tables, layout))
    (npc,) = scene.npcs
    assert (npc.server_id, npc.data_id, npc.position, npc.level, npc.force) == (9000, 762, (0.75, 2.5, 0.25), 2, 3)


def test_copy_cli_exports_an_appendable_toml_scene(copy_tables):
    """Build a copy from commented local choices without copying the mounted terrain.

    Args:
        copy_tables: Synthetic source and instance catalog.
    """
    import tomllib

    from prepare_mounted_copy_scene import main

    layout = copy_tables.parent / "layout.toml"
    layout.write_text(
        "# Local swim test\nclass_id = 19\nsource_scene = 17\nmove_speed = 4.0\nactors = []\nallow_pole_swim = true\n"
    )
    output = layout.parent / "copy.toml"
    main(["--cdn-root", str(copy_tables), "--layout", str(layout), "--output", str(output)])
    (scene,) = tomllib.loads(output.read_text())["scenario"]["profiles"]["extra_scene"]
    assert (scene["class_id"], scene["exit_to"], scene["allow_pole_swim"]) == (19, 17, True)
    assert scene["move_speed"] == 4.0


@pytest.mark.parametrize("valid", [False, True])
def test_prepare_shared_arrival_profile(copy_tables, valid):
    """Use the mounted entry only for an explicitly shared private arrival template.

    Args:
        copy_tables: Synthetic copy with a registered entry surface.
        valid: Whether the catalog declares the shared source sentinel.
    """
    from prepare_mounted_copy_scene import copy_scene_profile

    for path in copy_tables.rglob("SceneClass_JD.txt"):
        if valid:
            path.write_text(path.read_text().replace("19\t2\t17", "19\t2\t-1"))
    layout = {"class_id": 19, "exit_to": 17, "move_speed": 3.6, "arrival_only": True}
    if not valid:
        with pytest.raises(ValueError):
            copy_scene_profile(copy_tables, layout)
        return
    profile = copy_scene_profile(copy_tables, layout)
    scene = parse_scene(profile)
    assert scene.arrival_only and scene.exit_to == 17
    assert tuple(scene.spawn) == (0.25, 2.4, 0.25)
    assert scene.accepts_entry_position(scene.spawn, scene.ground_profile)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "script",
        "wrong_source",
        "wrong_actor",
        "missing_dialogue",
        "competing_successor",
        "manual_successor",
        "off_ground",
        "conflicting_layout",
        "off_ground_arrival",
        "hidden",
        "unhide",
        "skip_accept",
        "auto_search",
    ],
)
def test_prepare_bare_portal_arrival(copy_tables, problem):
    """Prepare only a confirmed private arrival and refuse unrelated portal evidence.

    Args:
        copy_tables: Synthetic catalog and supported entry terrain.
        problem: Optional conflicting mounted portal or layout field.
    """
    import csv

    from prepare_mounted_copy_scene import copy_scene_profile

    source_point = (0.25, 4 if problem == "off_ground" else 2.4, 0.25)
    base = dict(
        Id=42,
        MisType=3,
        LogicType=7,
        IsClientMis=0,
        LogicID1=-1,
        LogicID2=-1,
        ScriptID=7 if problem == "script" else -1,
        EventTriggerID=-1,
        AutoAccept=0,
        AutoAcceptTrigerType=1,
        AutoComit=1,
        NextMisID0=43,
        NextMisID1=-1,
    )
    if problem == "competing_successor":
        base["NextMisID1"] = 44
    child = dict(base, Id=43, LogicType=2, ScriptID=-1, AutoAccept=1, NextMisID0=-1, NextMisID1=-1)
    if problem == "manual_successor":
        child["AutoAccept"] = 0
    third = dict(child, Id=44)
    source = dict(
        Id=42,
        AceptNpcSceneID=17,
        AceptNpcDataID=761,
        AceptPosX=source_point[0],
        AceptPosY=source_point[1],
        AceptPosZ=source_point[2],
        AceptIsFly=0,
        ComitNpcSceneID=-1,
        ComitNpcDataID=-1,
        ComitPosX=-1,
        ComitPosY=-1,
        ComitPosZ=-1,
        ComitIsFly=-1,
        TarNpcSceneID0=17,
        TarNpcDataID0=762 if problem == "wrong_actor" else 761,
        TarPosX0=source_point[0],
        TarPosY0=source_point[1],
        TarPosZ0=source_point[2],
        TarPosIsFly0=0,
        UnhideNpcDataID=761 if problem == "unhide" else -1,
        UsableItemID=-1,
        IsAutoSearch=int(problem == "auto_search"),
        AutoBattleAfterSearch=0,
        IsAutoPickUp=0,
        PrepareAutoPickupTime=0,
        SkipAcceptUI=int(problem == "skip_accept"),
        InUnAceptList=int(problem != "hidden"),
    )
    destination = dict(
        source,
        Id=43,
        AceptNpcSceneID=-1,
        AceptNpcDataID=-1,
        AceptPosX=-1,
        AceptPosY=-1,
        AceptPosZ=-1,
        TarNpcSceneID0=19,
        TarNpcDataID0=-1,
        TarPosX0=0.25,
        TarPosY0=2.4,
        TarPosZ0=0.25,
    )
    for table in copy_tables.rglob("SceneClass_JD.txt"):
        entry_height = 4 if problem == "off_ground_arrival" else 2.4
        table.write_text(
            "Id\tType\tSourceSceneClass\tCopySceneID\tScenePolesInfo\tEntry_x\tEntry_y\tEntry_z"
            "\tNear_SceneID\tNear_x\tNear_y\tNear_z\n"
            "17\t1\t-1\t0\t./Scene/trial.poles\t0.25\t2.4\t0.25\t17\t0\t0\t0\n"
            f"19\t2\t-1\t99\t./Scene/trial.poles\t0.25\t{entry_height}\t0.25\t17\t{source_point[0]}\t{source_point[1]}\t{source_point[2]}\n"
        )
        for name, records in (
            ("MisBase", [base, child, third]),
            ("MisDictionary", [source, destination, dict(destination, Id=44)]),
        ):
            with table.with_name(f"{name}_JD.txt").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, records[0].keys(), delimiter="\t")
                writer.writeheader()
                writer.writerows(records)
        table.with_name("NpcAttr_JD.txt").write_text("Id\tLevel\tForceId\tDialogID\n761\t1\t1\t40\n")
        columns = ["Id", *(f"MisID{i}" for i in range(1, 101))]
        row = ["40", "-1" if problem == "missing_dialogue" else "42", *("-1" for _ in range(99))]
        table.with_name("NpcDialog_JD.txt").write_text("\t".join(columns) + "\n" + "\t".join(row) + "\n")
    layout = {
        "class_id": 19,
        "exit_to": 18 if problem == "wrong_source" else 17,
        "move_speed": 3.6,
        "arrival_only": True,
        "portal_entry_mission_id": 42,
    }
    if problem == "conflicting_layout":
        layout["entry_mission_id"] = 42
    if problem:
        with pytest.raises(ValueError):
            copy_scene_profile(copy_tables, layout)
        return
    profile = copy_scene_profile(copy_tables, layout)
    scene = parse_scene(profile)
    assert scene.arrival_only and scene.exit_to == 17 and tuple(scene.spawn) == (0.25, 2.4, 0.25)
    assert not scene.npcs and not scene.mission_portals


@pytest.mark.parametrize(
    ("height", "source", "expected"),
    [(2.4, 17, 2.4), (1.8, 17, 2.5), (1.4, 17, None), (1.8, -1, None), (1.8, 18, None)],
)
def test_private_arrival_corrects_only_small_verified_height_errors(copy_tables, height, source, expected):
    """Keep the original horizontal entry and allow only a unique nearby floor.

    Args:
        copy_tables: Synthetic copy with a registered entry surface.
        height: Mounted entry height.
        source: Mounted source scene.
        expected: Expected entry height or None if the profile is invalid.
    """
    from prepare_mounted_copy_scene import copy_scene_profile

    for path in copy_tables.rglob("SceneClass_JD.txt"):
        path.write_text(path.read_text().replace("19\t2\t17", f"19\t2\t{source}").replace("\t2.4\t", f"\t{height}\t"))
    layout = {
        "class_id": 19,
        "exit_to": 17,
        "move_speed": 3.6,
        "arrival_only": True,
        "return_to_source": True,
    }
    if expected is None:
        with pytest.raises(ValueError):
            copy_scene_profile(copy_tables, layout)
        return
    scene = parse_scene(copy_scene_profile(copy_tables, layout))
    assert scene.arrival_only and scene.exit_to == 17
    assert tuple(scene.spawn) == (0.25, expected, 0.25)
    assert scene.accepts_entry_position(scene.spawn, scene.ground_profile)


def test_private_arrival_refuses_ambiguous_ground_correction(copy_tables):
    """A height correction cannot choose between two mounted ground layers.

    Args:
        copy_tables: Synthetic catalog and an entry whose grid has two floors.
    """
    from prepare_mounted_copy_scene import copy_scene_profile

    for path in copy_tables.rglob("SceneClass_JD.txt"):
        path.write_text(path.read_text().replace("\t2.4\t", "\t1.8\t"))
    maps = copy_tables / "SubResPackage" / "Map"
    floor = struct.pack("<IBBHHHH", 0, 2, 0, 250, 200, 400, 350)
    (maps / "trial.poles").write_bytes(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10, 2, 1) + floor * 2)
    layout = {
        "class_id": 19,
        "exit_to": 17,
        "move_speed": 3.6,
        "arrival_only": True,
        "return_to_source": True,
    }
    with pytest.raises(ValueError):
        copy_scene_profile(copy_tables, layout)


def departure_catalog(root, *, problem=None):
    """Provide one manual pickup departure with a matching private target point.

    Args:
        root: Synthetic copy catalog.
        problem: Optional conflicting mounted field or layout.
    """
    import csv

    base = dict(
        Id=42,
        MisType=2,
        LogicType=7,
        IsClientMis=0,
        LogicID1=-1,
        LogicID2=-1,
        ScriptID=-1,
        AutoAccept=0,
        AutoAcceptTrigerType=1,
        AutoComit=1,
    )
    row = dict(
        Id=42,
        AceptNpcSceneID=17,
        AceptNpcDataID=-1,
        AceptPosX=0.75,
        AceptPosY=2.4 if problem != "off_ground" else 4.0,
        AceptPosZ=0.25,
        AceptIsFly=0,
        ComitNpcSceneID=-1,
        ComitNpcDataID=-1,
        ComitPosX=-1,
        ComitPosY=-1,
        ComitPosZ=-1,
        ComitIsFly=0,
        TarNpcSceneID0=19,
        TarNpcDataID0=-1,
        TarPosX0=0.75,
        TarPosY0=2.4 if problem != "off_ground" else 4.0,
        TarPosZ0=0.25,
        TarPosIsFly0=0,
    )
    conflicts = {
        "different_xyz": ("TarPosX0", 0.25),
        "different_source": ("AceptNpcSceneID", 18),
        "different_destination": ("TarNpcSceneID0", 18),
        "npc_target": ("TarNpcDataID0", 761),
        "flying": ("TarPosIsFly0", 1),
    }
    if problem in conflicts:
        field, value = conflicts[problem]
        row[field] = value
    if problem == "automatic":
        base["AutoAccept"] = 1
    elif problem == "scripted":
        base["ScriptID"] = 7
    elif problem == "wrong_type":
        base["LogicType"] = 5
    for table in root.rglob("SceneClass_JD.txt"):
        table.write_text(table.read_text().replace("\t2.4\t", "\t-100\t"))
        for name, record in (("MisBase", base), ("MisDictionary", row)):
            with table.with_name(f"{name}_JD.txt").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, record.keys(), delimiter="\t")
                writer.writeheader()
                writer.writerow(record)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "different_xyz",
        "different_source",
        "different_destination",
        "npc_target",
        "flying",
        "automatic",
        "scripted",
        "wrong_type",
        "off_ground",
        "shared_layout",
    ],
)
def test_prepare_entry_from_exact_mounted_survey(copy_tables, problem):
    """Allow an authored departure point without loosening the generic mounted entry.

    Args:
        copy_tables: Synthetic copy with grounded terrain.
        problem: Optional conflicting departure data.
    """
    from prepare_mounted_copy_scene import copy_scene_profile

    from pwm.config.mission_catalog import read_mission_contacts
    from pwm.config.mission_rules import validate_mounted_arrival

    departure_catalog(copy_tables, problem=problem)
    layout = {
        "class_id": 19,
        "exit_to": 17,
        "move_speed": 3.6,
        "arrival_only": True,
        "return_to_source": problem != "shared_layout",
        "entry_mission_id": 42,
    }
    if problem:
        with pytest.raises(ValueError):
            copy_scene_profile(copy_tables, layout)
        return
    with pytest.raises(ValueError):
        copy_scene_profile(copy_tables, {key: value for key, value in layout.items() if key != "entry_mission_id"})
    profile = copy_scene_profile(copy_tables, layout)
    scene = parse_scene(profile)
    assert tuple(scene.spawn) == (0.75, 2.4, 0.25)
    assert scene.safe_point_fallback == tuple(scene.spawn)
    placement = read_mission_contacts(copy_tables, {42})[42]
    validate_mounted_arrival(copy_tables, 42, placement, {19: scene}, 17, 19, pickup_departure=True)
    with pytest.raises(ValueError):
        validate_mounted_arrival(copy_tables, 42, placement, {19: scene}, 17, 19)
    wrong = parse_scene(profile | {"spawn": [0.25, 2.4, 0.25]})
    with pytest.raises(ValueError):
        validate_mounted_arrival(copy_tables, 42, placement, {19: wrong}, 17, 19, pickup_departure=True)

    for path in copy_tables.rglob("SceneClass_JD.txt"):
        path.write_text(path.read_text().replace("	0.25	-100	0.25", "	0.75	2.4	0.25"))
        path.with_name("MisBase_JD.txt").unlink()
    validate_mounted_arrival(copy_tables, 42, placement, {19: scene}, 17, 19, pickup_departure=True)
