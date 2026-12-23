"""Validate complete mounted escort evidence without admitting any mission."""

import csv
from copy import deepcopy

import pytest

from pwm.config.mission_escorts import load_escort_prerequisites

PREVIOUS, PARENT, STEP, CHILD, OTHER = 51, 52, 53, 54, 55
PRIVATE, PUBLIC, COPY, SCRIPT, EVENT = 111, 12, 31, 82, 83
CARRY_LOGIC, END_LOGIC = 730, 741
ACTOR_ID, ACTOR_DATA = 801, 901
END_ID, END_DATA, DELIVERY_NPC = 802, 902, 903
PREVIOUS_POINT, PARENT_POINT = (2, 4, 3), (3, 4, 3)
ACTION_POINT, END_POINT, DELIVERY_POINT = (4, 4, 3), (8, 4, 3), (10, 4, 3)
SOURCE_ENTRY = (1, 4, 3)


def write_rows(directory, table, rows):
    """Write a complete numeric synthetic JD table.

    Args:
        directory: Locale's catalog directory.
        table: Mounted table name.
        rows: Consistent synthetic table rows.
    """
    with (directory / f"{table}_JD.txt").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def escort_catalog(root, *, actor=True, change=None):
    """Build a synthetic survey, local carry, exit and ordinary report chain.

    Args:
        root: Mounted resource root.
        actor: Whether the action has a matching mounted rescue actor.
        change: Optional function mutating rows for one invalid or ambiguous case.
    """
    previous = dict(
        Id=PREVIOUS,
        MisType=2,
        LogicType=5,
        IsClientMis=0,
        NextMisID0=PARENT,
        NextMisID1=CHILD,
        AutoAccept=0,
        AutoAcceptTrigerType=1,
        AutoComit=1,
        LogicID0=700,
        LogicID1=-1,
        LogicID2=-1,
        ScriptID=-1,
        EventTriggerID=-1,
        RealMisId=450,
        AddSpeedBuff=1,
        IsCanAbandon=1,
        IsCanAskHelp=0,
        IsFriendMis=0,
        **{f"MisStateNeedMove{index}": -1 for index in range(1, 5)},
    )
    parent = dict(
        previous, Id=PARENT, NextMisID0=STEP, AutoAccept=1, LogicID0=711, RealMisId=451, AddSpeedBuff=0, IsCanAbandon=0
    )
    step = dict(
        parent,
        Id=STEP,
        LogicType=14,
        IsClientMis=1,
        NextMisID0=CHILD,
        NextMisID1=-1,
        AutoAccept=0,
        LogicID0=CARRY_LOGIC,
        RealMisId=452,
    )
    child = dict(
        parent,
        Id=CHILD,
        NextMisID0=OTHER,
        NextMisID1=-1,
        AutoComit=0,
        LogicID0=END_LOGIC,
        ScriptID=SCRIPT,
        EventTriggerID=EVENT,
        RealMisId=453,
        AddSpeedBuff=1,
    )
    other = dict(parent, Id=OTHER, NextMisID0=-1, NextMisID1=-1, RealMisId=454)

    def placement(key, target, target_npc=-1, report=False):
        """Build a ground objective with an optional public reporting NPC.

        Args:
            key: Mission ID for the dictionary row.
            target: Private objective position.
            target_npc: Optional mounted dictionary actor ID.
            report: Include the final public reporting contact.

        Returns:
            Complete numeric placement and counter fields.
        """
        row = dict(Id=key, UsableItemID=-1, UnhideNpcDataID=-1, IsAutoPickUp=0, PrepareAutoPickupTime=0)
        missing = (-1, -1, -1, -1, -1)
        contacts = [
            ("Acept", "", missing),
            ("Comit", "", (PUBLIC, DELIVERY_NPC, *DELIVERY_POINT) if report else missing),
            ("Tar", "0", (PRIVATE, target_npc, *target)),
            ("Tar", "1", missing),
            ("Tar", "2", missing),
        ]
        for prefix, suffix, values in contacts:
            for field, value in zip(("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"), values, strict=True):
                row[prefix + field + suffix] = value
            row[prefix + ("PosIsFly" if prefix == "Tar" else "IsFly") + suffix] = 0
        for index in range(3):
            row[f"ProgressText{index}"] = "0/1" if index == 0 else ""
        return row

    action = dict(
        Id=CARRY_LOGIC,
        TarSceneID=PRIVATE,
        TarPosX=ACTION_POINT[0],
        TarPosY=ACTION_POINT[1],
        TarPosZ=ACTION_POINT[2],
        TarPosRadius=1.25,
        ActionTime=2,
        ActionId=20,
        FlyState=0,
        TarIndex=-1,
        ItemDataID=-1,
        ItemCount=0,
        IsDelAbandon=0,
        ActionIdPlayer=-1,
        ActionIdNpc=-1,
        EffectIdPlayer=-1,
        EffectIdNpc=-1,
        PaoPlayer="",
        PaoNpc="",
        SoundIndex=-1,
        PaoNpcLastTime=0,
        CameraRockId=-1,
        WorldDarkId=-1,
        EffectId=-1,
        EffectYPos=0,
        SoundId=-1,
    )

    def npc(identifier, data, position, created, removed, state):
        """Construct an ordinary client NPC tied to exact mission lifecycle states.

        Args:
            identifier: Client NPC record ID.
            data: NPC data ID used by the actor.
            position: Exact authored location.
            created: Mission whose state creates this actor.
            removed: Mission whose state removes this actor.
            state: Required removal state.

        Returns:
            Numeric lifecycle row without unrelated conditions.
        """
        return dict(
            Id=identifier,
            DataID=data,
            FlyDataID=data,
            SceneID=PRIVATE,
            PosX=position[0],
            PosY=position[1],
            PosZ=position[2],
            FlyStat=0,
            CreateMisId=created,
            CreateMisState=2,
            RemoveMisId=removed,
            RemoveMisState=state,
            QiYuTargetID=-1,
            CreatType=0,
            NoCutOut=0,
            FellowDistance=-1,
            FellowDir=-1,
            ForbidSceneType0=-1,
            ForbidSceneType1=-1,
            ForbidSceneType2=-1,
            MinCreateDate=-1,
            MaxCreateDate=-1,
        )

    marker = npc(END_ID, END_DATA, END_POINT, STEP, CHILD, 2)
    actors = [npc(ACTOR_ID, ACTOR_DATA, ACTION_POINT, PREVIOUS, CHILD, 4), marker] if actor else [marker]
    tables = {
        "MisBase": [previous, parent, step, child, other],
        "MisDictionary": [
            placement(PREVIOUS, PREVIOUS_POINT),
            placement(PARENT, PARENT_POINT),
            placement(STEP, ACTION_POINT, target_npc=END_DATA if actor else -1),
            placement(CHILD, END_POINT, report=True),
            placement(OTHER, END_POINT),
        ],
        "MisAction": [action],
        "ClientNpc": actors,
        "SceneClass": [
            dict(
                Id=PRIVATE,
                Type=2,
                CopySceneID=COPY,
                Near_SceneID=PUBLIC,
                SourceSceneClass=PUBLIC,
                Near_x=SOURCE_ENTRY[0],
                Near_y=SOURCE_ENTRY[1],
                Near_z=SOURCE_ENTRY[2],
                SupportReconnect=1,
            ),
            dict(
                Id=PUBLIC,
                Type=1,
                CopySceneID=0,
                Near_SceneID=PUBLIC,
                SourceSceneClass=PUBLIC,
                Near_x=1,
                Near_y=4,
                Near_z=3,
                SupportReconnect=1,
            ),
        ],
        "CopyScene": [dict(Id=COPY, IsOpen=1, ScriptID=SCRIPT, EnterMode=1)],
        "NpcAttr": [
            dict(Id=DELIVERY_NPC, DialogID=45, NpcType=0),
            dict(Id=ACTOR_DATA, DialogID=-1, NpcType=0),
            dict(Id=END_DATA, DialogID=-1, NpcType=0),
        ],
        "NpcDialog": [dict(Id=45, **(dict.fromkeys((f"MisID{i}" for i in range(1, 101)), -1) | {"MisID1": CHILD}))],
    }
    for locale in ("CN", "EN"):
        directory = root / "UpdateResPackage" / "ResData" / locale / "Table"
        directory.mkdir(parents=True)
        rows = deepcopy(tables)
        if change is not None:
            change(rows, locale)
        for table, records in rows.items():
            write_rows(directory, table, records)


@pytest.mark.parametrize("actor", [False, True])
def test_escort_carries_exact_contact_and_public_delivery(tmp_path, actor):
    """Retain mounted timing, ordered state bindings and the known return scene.

    Args:
        tmp_path: Isolated mounted catalog.
        actor: Whether an independently mounted rescue actor is present.
    """
    escort_catalog(tmp_path, actor=actor)
    found = load_escort_prerequisites(tmp_path, {CHILD: (PARENT, STEP)})
    assert tuple(found) == (CHILD,)
    evidence = found[CHILD]
    assert (evidence["previous_id"], evidence["parent_id"], evidence["client_mission_id"]) == (PREVIOUS, PARENT, STEP)
    assert evidence["previous_position"] == list(PREVIOUS_POINT)
    assert evidence["parent_position"] == list(PARENT_POINT)
    assert (evidence["scene_class"], evidence["copy_scene_id"], evidence["script_id"], evidence["event_id"]) == (
        PRIVATE,
        COPY,
        SCRIPT,
        EVENT,
    )
    action = evidence["action"]
    assert (action["logic_id"], action["action_id"], action["seconds"], action["radius"], action["position"]) == (
        CARRY_LOGIC,
        20,
        2,
        1.25,
        list(ACTION_POINT),
    )
    assert action["dictionary_npc_id"] == (END_DATA if actor else None)
    assert action["actor"] == (
        dict(
            client_npc_id=ACTOR_ID,
            npc_data_id=ACTOR_DATA,
            create_mission_id=PREVIOUS,
            create_state=2,
            remove_mission_id=CHILD,
            remove_state=4,
        )
        if actor
        else None
    )
    assert evidence["endpoint"] == dict(
        logic_id=END_LOGIC,
        position=list(END_POINT),
        client_npc_id=END_ID,
        npc_data_id=END_DATA,
        create_mission_id=STEP,
        create_state=2,
        remove_mission_id=CHILD,
        remove_state=2,
    )
    assert evidence["delivery"] == dict(scene_class=PUBLIC, npc_data_id=DELIVERY_NPC, position=list(DELIVERY_POINT))
    assert (evidence["public_scene_class"], evidence["source_entry"]) == (PUBLIC, list(SOURCE_ENTRY))


@pytest.mark.parametrize(
    "table,index,field,value,reason",
    [
        ("MisBase", 0, "NextMisID1", OTHER, "route"),
        ("MisBase", 1, "NextMisID1", -1, "route"),
        ("MisBase", 4, "NextMisID0", CHILD, "route"),
        ("MisBase", 2, "AutoAccept", 1, "mission shape"),
        ("MisBase", 2, "LogicID1", 999, "mission shape"),
        ("MisBase", 2, "ScriptID", SCRIPT, "mission shape"),
        ("MisBase", 3, "AutoComit", 1, "mission shape"),
        ("MisBase", 3, "RealMisId", 900, "mission shape"),
        ("MisDictionary", 1, "TarNpcSceneID0", PUBLIC, "private contacts"),
        ("MisDictionary", 2, "TarPosIsFly0", 1, "private contacts"),
        ("MisDictionary", 2, "ProgressText0", "0/2", "objective count"),
        ("MisDictionary", 2, "TarNpcDataID0", 999, "rescue actor"),
        ("MisDictionary", 3, "ComitNpcSceneID", PRIVATE, "delivery"),
        ("MisAction", 0, "TarPosX", 99, "carry action"),
        ("MisAction", 0, "ActionTime", 0, "carry action"),
        ("MisAction", 0, "TarPosRadius", "nan", "carry action"),
        ("MisAction", 0, "ActionId", 142, "carry action"),
        ("MisAction", 0, "ItemDataID", 100, "carry action"),
        ("ClientNpc", 0, "CreateMisState", 1, "rescue actor"),
        ("ClientNpc", 1, "CreateMisId", PARENT, "endpoint"),
        ("ClientNpc", 1, "RemoveMisState", 4, "endpoint"),
        ("ClientNpc", 1, "QiYuTargetID", 10, "endpoint"),
        ("SceneClass", 0, "SourceSceneClass", PRIVATE, "return scene"),
        ("SceneClass", 0, "Type", 1, "return scene"),
        ("CopyScene", 0, "ScriptID", 999, "copy script"),
        ("NpcDialog", 0, "MisID1", OTHER, "delivery dialogue"),
    ],
)
def test_escort_rejects_incompatible_numeric_evidence(tmp_path, table, index, field, value, reason):
    """Refuse incomplete, unrelated or ambiguous source evidence before giving a runtime offer.

    Args:
        tmp_path: Isolated mounted catalog.
        table: Table owning the conflicting numeric field.
        index: Synthetic row to modify.
        field: Conflicting field name.
        value: Invalid value.
        reason: Expected refusal reason.
    """

    def change(rows, locale):
        """Apply the same conflict in every locale."""
        rows[table][index][field] = value

    escort_catalog(tmp_path, change=change)
    with pytest.raises(ValueError, match=reason):
        load_escort_prerequisites(tmp_path, {CHILD: (PARENT, STEP)})


@pytest.mark.parametrize("problem", ["duplicate_endpoint", "missing_actor", "locale_mismatch", "unexpected_action"])
def test_escort_rejects_ambiguous_or_incomplete_sources(tmp_path, problem):
    """Check cross-locale agreement and fail closed for absent or duplicate mounted actors.

    Args:
        tmp_path: Isolated mounted catalog.
        problem: Type of missing or inconsistent source evidence.
    """

    def change(rows, locale):
        """Construct the selected catalog inconsistency."""
        if problem == "duplicate_endpoint":
            rows["ClientNpc"].append(dict(rows["ClientNpc"][-1], Id=999))
        elif problem == "missing_actor":
            rows["ClientNpc"].pop(0)
        elif problem == "locale_mismatch" and locale == "EN":
            rows["MisAction"][0]["ActionTime"] = 3
        elif problem == "unexpected_action":
            rows["MisAction"][0]["PaoNpc"] = "extra"

    escort_catalog(tmp_path, change=change)
    with pytest.raises(ValueError):
        load_escort_prerequisites(tmp_path, {CHILD: (PARENT, STEP)})
