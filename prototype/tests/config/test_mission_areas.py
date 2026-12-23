"""Validate numeric client area prerequisites without admitting their missions."""

import csv

import pytest

from pwm.config.mission_areas import load_area_prerequisites


def write_rows(directory, table, records):
    """Write a complete localized synthetic table.

    Args:
        directory: Locale table directory.
        table: Mounted JD table name.
        records: Rows with the same fields.
    """
    with (directory / f"{table}_JD.txt").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=records[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(records)


def area_catalog(root, count, problem):
    """Supply one server-to-client-to-server route with explicit area slots.

    Args:
        root: Synthetic mounted resource directory.
        count: Number of contiguous client objectives.
        problem: Optional conflicting catalog condition.
    """
    parent = dict(
        Id=1,
        IsClientMis=0,
        MisType=3,
        LogicType=3,
        NextMisID0=2,
        NextMisID1=-1,
        ScriptID=-1,
        EventTriggerID=-1,
        LogicID0=10,
        LogicID1=-1,
        LogicID2=-1,
        AutoAccept=0,
        AutoAcceptTrigerType=1,
        AutoComit=0,
    )
    step = dict(
        parent,
        Id=2,
        IsClientMis=1,
        LogicType=14,
        NextMisID0=3,
        LogicID0=20,
        LogicID1=21 if count >= 2 else -1,
        LogicID2=22 if count == 3 else -1,
        AutoAccept=1,
    )
    child = dict(parent, Id=3, LogicType=7, NextMisID0=-1, AutoComit=1)
    other = dict(parent, Id=4, NextMisID0=-1)
    if problem == "branch":
        parent["NextMisID1"] = 4
    elif problem == "alternative":
        other["NextMisID0"] = 3
    elif problem == "script":
        step["ScriptID"] = 3302
    elif problem == "event":
        step["EventTriggerID"] = 2
    elif problem == "automatic_child":
        child["AutoAccept"] = 1
    elif problem == "gap":
        step["LogicID1"] = -1
        step["LogicID2"] = 22
    elif problem == "manual_step":
        step["AutoAccept"] = 0

    def placement(key, giver, delivery, targets):
        """Construct the full three-slot mounted dictionary row."""
        missing = (-1, -1, -1, -1, -1)
        row = dict(
            Id=key,
            UsableItemID=-1,
            UnhideNpcDataID=-1,
            IsAutoSearch=0,
            AutoBattleAfterSearch=0,
            IsAutoPickUp=0,
            PrepareAutoPickupTime=0,
        )
        contacts = [("Acept", "", giver), ("Comit", "", delivery)]
        contacts.extend(
            ("Tar", str(index), target) for index, target in enumerate([*targets, *[missing] * (3 - len(targets))])
        )
        for prefix, suffix, contact in contacts:
            for field, value in zip(("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"), contact, strict=True):
                row[prefix + field + suffix] = value
            row[prefix + ("PosIsFly" if prefix == "Tar" else "IsFly") + suffix] = 0
        for index in range(3):
            row[f"ProgressText{index}"] = "0/1" if index < len(targets) else ""
        return row

    missing = (-1, -1, -1, -1, -1)
    first = (92, 100, 1, 2, 3)
    last = (92, 200, 8, 2, 3)
    first_row = placement(1, (38, 100, 4, 2, 3), first, [first])
    targets = [(92, -1, 3 + index, 2, 3) for index in range(count)]
    if problem == "duplicate":
        targets[-1] = targets[0]
    step_row = placement(2, first if problem == "manual_step" else missing, last, targets)
    child_row = placement(3, last, missing, [last])
    if problem == "flight":
        step_row["TarPosIsFly0"] = 1
    elif problem == "count":
        step_row["ProgressText0"] = "0/2"
    elif problem == "wrong_scene":
        step_row["TarNpcSceneID0"] = 38
    elif problem == "npc_target":
        step_row["TarNpcDataID0"] = 100
    elif problem == "wrong_child":
        child_row["AceptNpcDataID"] = 201
    elif problem == "item":
        step_row["UsableItemID"] = 500
    actions = [
        dict(
            Id=20 + index,
            ItemDataID=-1,
            ItemCount=0,
            IsDelAbandon=0,
            TarSceneID=92,
            TarIndex=-1,
            TarPosX=3 + index,
            TarPosY=2,
            TarPosZ=3,
            TarPosRadius=1 + index / 2,
            FlyState=0,
            ActionIdPlayer=142,
            ActionIdNpc=142,
            EffectIdPlayer=-1,
            EffectIdNpc=-1,
            ActionTime=2 + index,
            PaoPlayer="",
            PaoNpc="",
            SoundIndex=-1,
            PaoNpcLastTime=0,
            CameraRockId=-1,
            WorldDarkId=-1,
            ActionId=-1,
            EffectId=-1,
            EffectYPos=0,
            SoundId=-1,
        )
        for index in range(count)
    ]
    if problem == "wrong_logic_id":
        step["LogicID0"] = 990
    if problem == "missing_action":
        actions.pop()
    action_conflicts = {
        "action_position": ("TarPosY", 4),
        "action_scene": ("TarSceneID", 93),
        "action_radius": ("TarPosRadius", 0),
        "action_radius_nan": ("TarPosRadius", "nan"),
        "action_delay": ("ActionTime", -1),
        "empty_delay": ("ActionTime", ""),
        "fractional_delay": ("ActionTime", 1.5),
        "action_actor": ("TarIndex", 2),
        "action_animation": ("ActionIdPlayer", 143),
        "action_npc_animation": ("ActionIdNpc", 143),
        "action_effect": ("EffectIdPlayer", 14),
        "action_script": ("ActionId", 14),
        "action_sound": ("SoundId", 4),
        "action_item": ("ItemDataID", 7),
        "action_abandon": ("IsDelAbandon", 1),
        "action_flight": ("FlyState", 1),
        "action_pao": ("PaoNpc", "extra"),
        "action_camera": ("CameraRockId", 4),
    }
    if problem in action_conflicts:
        field, value = action_conflicts[problem]
        actions[0][field] = value
    if problem == "zero_duration":
        actions[0]["ActionTime"] = 0
    for locale in ("CN", "EN"):
        table = root / "UpdateResPackage" / "ResData" / locale / "Table"
        table.mkdir(parents=True)
        write_rows(table, "MisBase", [parent, step, child, other])
        if not (problem == "missing_action_table" or (problem == "missing_action_locale" and locale == "EN")):
            if problem == "action_locale" and locale == "EN":
                actions[0]["ActionTime"] += 1
            records = actions[:-1] if problem == "missing_action_row_locale" and locale == "EN" else actions
            write_rows(table, "MisAction", records)
        write_rows(table, "MisDictionary", [first_row, step_row, child_row, dict(child_row, Id=4)])
        write_rows(table, "SceneClass", [dict(Id=92, Type=2 if problem == "private" else 1, CopySceneID=0)])
        write_rows(table, "NpcAttr", [dict(Id=100, DialogID=101), dict(Id=200, DialogID=102)])
        common = dict.fromkeys((f"MisID{index}" for index in range(1, 101)), -1)
        write_rows(
            table,
            "NpcDialog",
            [
                dict(Id=101, **(common | {"MisID1": 1, "MisID2": 2})),
                dict(Id=102, **(common | {"MisID1": 2, "MisID2": -1 if problem == "membership" else 3})),
            ],
        )


@pytest.mark.parametrize("count", [1, 2, 3])
@pytest.mark.parametrize("problem", [None, "manual_step", "missing_action_locale", "zero_duration"])
def test_load_area_prerequisites_resolves_contiguous_objectives(tmp_path, count, problem):
    """Keep each mounted action radius, duration and objective in its original order."""
    area_catalog(tmp_path, count, problem)
    assert load_area_prerequisites(tmp_path, {3: (1, 2)}) == {
        3: {
            "area_mission_id": 2,
            "scene_class": 92,
            "areas": [
                {
                    "position": [3.0 + index, 2.0, 3.0],
                    "radius": 1 + index / 2,
                    "seconds": 0 if problem == "zero_duration" and not index else 2 + index,
                }
                for index in range(count)
            ],
        }
    }


@pytest.mark.parametrize(
    "problem",
    [
        "branch",
        "alternative",
        "script",
        "event",
        "automatic_child",
        "gap",
        "duplicate",
        "flight",
        "count",
        "wrong_scene",
        "npc_target",
        "wrong_child",
        "item",
        "private",
        "membership",
        "wrong_logic_id",
        "missing_action",
        "action_position",
        "action_scene",
        "action_radius",
        "action_radius_nan",
        "action_delay",
        "empty_delay",
        "fractional_delay",
        "action_actor",
        "action_animation",
        "action_npc_animation",
        "action_effect",
        "action_script",
        "action_sound",
        "action_item",
        "action_abandon",
        "action_flight",
        "action_pao",
        "action_camera",
        "missing_action_table",
        "missing_action_row_locale",
        "action_locale",
    ],
)
def test_load_area_prerequisites_rejects_unverified_route(tmp_path, problem):
    """Keep competing links, missing contacts and extra actions out of the evidence."""
    area_catalog(tmp_path, 3, problem)
    with pytest.raises(ValueError):
        load_area_prerequisites(tmp_path, {3: (1, 2)})


def test_empty_area_prerequisites_do_not_require_catalog(tmp_path):
    """An empty selection should not read missing resources."""
    assert load_area_prerequisites(tmp_path, {}) == {}
