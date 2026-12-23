"""Audit numeric action references without admitting their missions."""

import csv
import json
from copy import deepcopy

import pytest
import quest_actions
from quest_actions import review_actions, summarize_actions


def write_table(directory, name, rows):
    """Write localized fixture rows with the same column names.

    Args:
        directory: Fixture locale directory.
        name: Mounted numeric table name.
        rows: Records to write in table order.
    """
    with (directory / f"{name}_JD.txt").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def action_catalog(root, *, problem=None):
    """Mount client areas, an NPC target and incidental server LogicID matches.

    Args:
        root: Synthetic mounted directory.
        problem: Optional disagreement or additional action condition.
    """

    def mission(key, *, client=0, kind=3, logic=3, refs=(-1, -1, -1), successor=-1):
        """Build a mission with independent numeric admission references."""
        return {
            "Id": key,
            "IsClientMis": client,
            "MisType": kind,
            "LogicType": logic,
            "NextMisID0": successor,
            "NextMisID1": -1,
            "LimitID": key,
            "BonusID": key,
            "LogicID0": refs[0],
            "LogicID1": refs[1],
            "LogicID2": refs[2],
            "ScriptID": -1,
            "EventTriggerID": -1,
            "AutoAccept": client,
            "AutoAcceptTrigerType": 1,
            "AutoComit": 0,
            "IsCanAbandon": 1,
        }

    def contact(row, prefix, suffix, scene=-1, npc=-1, point=(-1, -1, -1), flight=0):
        """Write a complete numeric mission contact slot."""
        for field, value in zip(("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"), (scene, npc, *point), strict=True):
            row[f"{prefix}{field}{suffix}"] = value
        row[f"{prefix}{'PosIsFly' if prefix == 'Tar' else 'IsFly'}{suffix}"] = flight

    def dictionary(key, targets=()):
        """Build a dictionary with numeric target hints and progress counters."""
        row = dict(
            Id=key,
            UsableItemID=-1,
            UnhideNpcDataID=-1,
            IsAutoSearch=0,
            AutoBattleAfterSearch=0,
            IsAutoPickUp=0,
            PrepareAutoPickupTime=0,
            SkipAcceptUI=0,
            SkipComitUI=0,
            InUnAceptList=1,
            SearchMove=1,
            ShowPermanentEffect=0,
            Name="private test text",
        )
        contact(row, "Acept", "", 92, 12, (1, 2, 3))
        contact(row, "Comit", "", 92, 14, (8, 2, 3))
        for index in range(3):
            if index < len(targets):
                scene, npc, point = targets[index]
                contact(row, "Tar", str(index), scene, npc, point)
            else:
                contact(row, "Tar", str(index))
            row[f"ProgressText{index}"] = "0/1" if index < len(targets) else ""
        return row

    def action(key, point, *, radius, seconds):
        """Build an action independent from the localized mission dictionary."""
        return dict(
            Id=key,
            ItemDataID=-1,
            ItemCount=0,
            IsDelAbandon=0,
            TarSceneID=92,
            TarIndex=-1,
            TarPosX=point[0],
            TarPosY=point[1],
            TarPosZ=point[2],
            TarPosRadius=radius,
            FlyState=0,
            ActionIdPlayer=142,
            ActionIdNpc=142,
            EffectIdPlayer=-1,
            EffectIdNpc=-1,
            ActionTime=seconds,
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
            ActionName="different title",
        )

    rows = [
        mission(1, successor=2),
        mission(2, client=1, logic=14, refs=(810, 811, -1), successor=3),
        mission(3, logic=7, refs=(810, -1, -1)),
        mission(4, client=1, logic=14, refs=(812, -1, -1)),
        mission(5, refs=(999, -1, -1)),
    ]
    locations = [(92, -1, (4, 2, 3)), (92, -1, (6, 2, 3))]
    dictionaries = [
        dictionary(1),
        dictionary(2, locations),
        dictionary(3, locations[:1]),
        dictionary(4, [(92, 20, (5, 2, 4))]),
        dictionary(5),
    ]
    actions = [
        action(810, (4, 2, 3), radius=2, seconds=2),
        action(811, (6, 2, 3), radius=3, seconds=0),
        action(812, (5, 2, 4), radius=1.5, seconds=3),
    ]
    if problem == "gap":
        rows[1]["LogicID1"], rows[1]["LogicID2"] = -1, 811
    if problem == "duplicate_logic":
        rows[1]["LogicID1"] = 810
    if problem == "script_event_item":
        rows[1].update(ScriptID=3302, EventTriggerID=2)
        dictionaries[1].update(UsableItemID=500, AutoBattleAfterSearch=1)
        actions[0].update(ItemDataID=500, ItemCount=2)
    if problem == "effect":
        actions[0].update(
            CameraRockId=8000, WorldDarkId=21, EffectId=42, ActionId=20, PaoNpc="do not include localized presentation"
        )
    if problem == "target_conflict":
        actions[0]["TarPosX"] = 5
    if problem == "missing_dictionary_target":
        contact(dictionaries[1], "Tar", "0")
    if problem == "missing_dictionary_flight":
        dictionaries[1]["TarPosIsFly0"] = -1
    if problem == "fractional_duration":
        actions[0]["ActionTime"] = 1.5
    if problem == "alternate_npc_sentinel":
        dictionaries[1]["TarNpcDataID0"] = 0
    if problem == "flight":
        dictionaries[1]["TarPosIsFly0"] = dictionaries[1]["TarPosIsFly1"] = 1
        actions[0]["FlyState"] = actions[1]["FlyState"] = 1
    if problem == "count":
        dictionaries[1]["ProgressText0"] = "0/2"
    if problem == "animation":
        actions[0]["ActionIdPlayer"] = 151
        actions[0]["ActionIdNpc"] = 151
    if problem == "zero_radius":
        actions[0]["TarPosRadius"] = 0
    if problem == "invalid_time":
        actions[0]["ActionTime"] = -1
    if problem == "missing_action":
        actions.pop(0)

    for locale in ("CN", "EN"):
        directory = root / "UpdateResPackage" / "ResData" / locale / "Table"
        directory.mkdir(parents=True)
        localized_actions = deepcopy(actions)
        localized_dicts = deepcopy(dictionaries)
        for row in localized_dicts:
            row["Name"] = f"{locale}: private test text"
        for row in localized_actions:
            row["ActionName"] = f"{locale}: different title"
        if locale == "EN":
            if problem == "action_locale_conflict":
                localized_actions[0]["TarPosRadius"] = 9
            if problem == "missing_locale_row":
                localized_actions.pop(0)
            if problem == "duplicate_action":
                localized_actions.append(localized_actions[0].copy())
            if problem == "dictionary_conflict":
                localized_dicts[1]["TarNpcDataID0"] = 30
            if problem == "semantic_numeric_locale":
                localized_actions[0]["TarPosRadius"] = "2.0"
        write_table(directory, "MisBase", rows)
        write_table(directory, "MisDictionary", localized_dicts)
        if not (problem == "missing_action_table" or (problem == "unavailable_locale" and locale == "EN")):
            write_table(directory, "MisAction", localized_actions)
        write_table(directory, "NpcAttr", [dict(Id=20, NpcType=4, ScriptID=-1, CombatNPC=0, DialogRadius=2)])
        write_table(directory, "SceneClass", [dict(Id=92, Type=1, CopySceneID=0)])


@pytest.mark.parametrize("details", [True, False])
def test_report_keeps_raw_references_optional(tmp_path, capsys, details):
    """Keep accidental numeric matches visible and out of the verified count."""
    action_catalog(tmp_path)
    quest_actions.main(["--catalog-root", str(tmp_path)] + (["--details"] if details else []))
    result = json.loads(capsys.readouterr().out)
    assert result["summary"]["type14"]["missions"] == 2
    assert result["summary"]["reference_only"]["missions"] == 1
    assert ("records" in result) == details
    if details:
        assert result["records"]["3"]["status"] == "reference_only"


def test_audit_type14_and_other_numeric_references(tmp_path):
    """Confirm both area actions while protecting incidental LogicID matches."""
    action_catalog(tmp_path)
    result = review_actions(tmp_path)
    assert set(result) == {2, 3, 4}
    areas, reference, npc = (result[key] for key in (2, 3, 4))
    assert areas["status"] == "confirmed" and areas["client"] and areas["form"] == "ground_area"
    assert areas["logic_ids"] == [810, 811] and areas["slot_count"] == 2 and areas["counts"] == [1, 1]
    assert areas["plain_action"] and areas["known_area_action"] and areas["reasons"] == []
    assert areas["direct_bridge"] == {"parent": 1, "child": 3}
    assert [(slot["radius"], slot["seconds"]) for slot in areas["slots"]] == [(2, 2), (3, 0)]
    assert areas["slots"][0]["target"]["position"] == [4.0, 2.0, 3.0]
    assert reference["status"] == "reference_only" and not reference["plain_action"]
    assert reference["slots"][0]["status"] == "reference_only"
    assert npc["status"] == "confirmed" and npc["form"] == "ground_npc"
    assert npc["slots"][0]["target"]["npc"] == 20 and npc["slots"][0]["npc_attributes"]["NpcType"] == 4
    assert "private test text" not in json.dumps(result) and "different title" not in json.dumps(result)
    summary = summarize_actions(result)
    assert summary["missions"] == 3 and summary["statuses"] == {"confirmed": 2, "reference_only": 1}
    assert summary["type14"]["known_area_actions"] == 1
    assert summary["type14"]["slot_counts"] == {"1": 1, "2": 1}
    assert summary["reference_only"]["matched_slots"] == 1
    assert any(
        group["type"] == [3, 14] and group["slot_count"] == 2 and group["known_area_actions"] == 1
        for group in summary["groups"]
    )


@pytest.mark.parametrize("problem", ["unavailable_locale", "semantic_numeric_locale"])
def test_audit_all_available_numeric_locales(tmp_path, problem):
    """Compare numeric values and tolerate an unavailable translation table."""
    action_catalog(tmp_path, problem=problem)
    assert review_actions(tmp_path, {2})[2]["status"] == "confirmed"


def test_explicit_ids_include_missing_and_unknown(tmp_path):
    """Return every requested ID, even when it has no action or no mission."""
    action_catalog(tmp_path)
    result = review_actions(tmp_path, {2, 5, 9999})
    assert set(result) == {2, 5, 9999}
    assert result[5]["status"] == "no_reference" and result[9999]["status"] == "unknown"
    assert review_actions(tmp_path / "absent", set()) == {}


@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        ("missing_action", "action_missing_row"),
        ("missing_action_table", "action_missing_table"),
        ("missing_locale_row", "action_locale_missing"),
        ("action_locale_conflict", "action_locale_conflict"),
        ("duplicate_action", "action_duplicate_row"),
        ("dictionary_conflict", "dictionary_locale_conflict"),
        ("target_conflict", "action_position_mismatch"),
        ("zero_radius", "action_invalid_radius"),
        ("invalid_time", "action_invalid_duration"),
        ("gap", "logic_gap"),
        ("duplicate_logic", "duplicate_logic"),
    ],
)
def test_audit_blocks_unverified_binding_but_preserves_other_missions(tmp_path, problem, reason):
    """Preserve the independent reason and other valid action records."""
    action_catalog(tmp_path, problem=problem)
    evidence = review_actions(tmp_path, {2, 4})
    assert evidence[2]["status"] == "blocked" and reason in evidence[2]["reasons"]
    assert not evidence[2]["known_area_action"]
    if problem != "missing_action_table":
        assert evidence[4]["status"] == "confirmed"


@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        ("script_event_item", "script_required"),
        ("effect", "action_effect"),
        ("flight", "flight_target"),
        ("count", "progress_unverified"),
        ("animation", "animation_unreviewed"),
    ],
)
def test_audit_keeps_execution_requirements_separate_from_binding(tmp_path, problem, reason):
    """An exact numeric action is not automatically an implemented mechanic."""
    action_catalog(tmp_path, problem=problem)
    record = review_actions(tmp_path, {2})[2]
    assert record["status"] == "confirmed" and reason in record["reasons"]
    assert not record["known_area_action"]
    if problem == "script_event_item":
        assert (record["script_id"], record["event_id"], record["used_item_id"]) == (3302, 2, 500)
        assert record["slots"][0]["action"]["ItemDataID"] == 500
        assert record["slots"][0]["action"]["ItemCount"] == 2
        assert {"event_required", "item_required", "auto_battle"} <= set(record["reasons"])
    if problem == "effect":
        assert record["slots"][0]["action"]["PaoNpc"] is True
        assert "do not include localized presentation" not in json.dumps(record)
    if problem == "flight":
        assert record["form"] == "flight_area"


@pytest.mark.parametrize(
    ("problem", "reason", "source"),
    [
        ("missing_dictionary_target", "missing_target", "action_only"),
        ("missing_dictionary_flight", "target_flight_unverified", "dictionary_position"),
    ],
)
def test_audit_separates_partial_action_target_evidence(tmp_path, problem, reason, source):
    """Preserve numeric location evidence without supplying unverified fields."""
    action_catalog(tmp_path, problem=problem)
    record = review_actions(tmp_path, {2})[2]
    slot = record["slots"][0]
    assert record["status"] == "blocked" and reason in slot["reasons"]
    assert slot["target_source"] == source and slot["action"]["TarSceneID"] == 92
    assert not record["known_area_action"]
    if problem == "missing_dictionary_flight":
        assert slot["same_position"] is True and slot["same_scene"] is True and slot["same_flight"] is False


@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        ("fractional_duration", "action_fractional_duration"),
        ("alternate_npc_sentinel", "target_npc_sentinel"),
    ],
)
def test_audit_retains_numeric_facts_outside_known_area_shape(tmp_path, problem, reason):
    """Preserve a matched action while excluding unsupported objective shapes."""
    action_catalog(tmp_path, problem=problem)
    record = review_actions(tmp_path, {2})[2]
    assert record["status"] == "confirmed" and reason in record["reasons"]
    assert not record["known_area_action"]
    if problem == "fractional_duration":
        assert record["slots"][0]["seconds"] == 1.5
