"""Verify personal milestone admission and the mounted numeric level conversion."""

import csv
from types import SimpleNamespace

import pytest
from compile_authored_mission_rules import bind_rule
from compile_quest_balance import Goal, Offer, offer_action
from compile_quest_batches import infer_offer
from quest_batch_routes import Admissions, resolve_routes

from pwm.config.mission_levels import personal_level_shape, raw_level, read_level_offsets, read_personal_level_sources
from pwm.config.mission_rules import AutomaticLink, MissionTables, Rule, load_continuations


def write_rows(path, rows):
    """Write strictly localized synthetic numeric fixtures."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def row():
    """An automatic level objective has no world contact or secondary action."""
    values = {
        "AutoAccept": "1",
        "AutoAcceptTrigerType": "1",
        "AutoComit": "0",
        "ScriptID": "-1",
        "EventTriggerID": "-1",
        "LogicID1": "-1",
        "LogicID2": "-1",
        "LogicID0": "70",
        "LimitID": "38",
        "BonusID": "99",
        "IsCanAbandon": "1",
    }
    for prefix, suffix in (("Acept", ""), ("Comit", ""), ("Tar", "0")):
        values.update(
            {f"{prefix}{field}{suffix}": "-1" for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")}
        )
        values[f"{prefix}PosIsFly{suffix}" if suffix else f"{prefix}IsFly"] = "0"
    return values


@pytest.mark.parametrize("stage,level,stored", [(0, 80, 80), (1, 60, 180), (2, 10, 270), (3, 120, 540), (4, 199, 799)])
def test_only_approved_personal_report_converts_ascended_levels(stage, level, stored):
    """Keep the old NPC objective semantics and convert only the new personal family."""
    goal = Goal(ids=[8], kind="reach_level", pay="milestone", stage=stage, level=level)
    conditions = {"automatic_from": [{"mission_id": 7, "column": "NextMisID0"}], "personal_level_report": True}
    offer = infer_offer(goal, (2, 8), row(), independent=False, conditions=conditions)
    assert offer_action(goal, offer) == {"reach_level": stored}
    assert raw_level(stage, level) == stored
    assert bind_rule({"action": {"reach_level": stored}, **conditions}, 1, 1)["personal_level_report"] is True
    if stage:
        with pytest.raises(ValueError):
            offer_action(goal, Offer())


def test_personal_level_offer_refuses_a_competing_contact_parameter():
    """The level-only offer must not silently discard a separately authored contact."""
    goal = Goal(ids=[8], kind="reach_level", pay="milestone", stage=1, level=60)
    offer = Offer(
        personal_level_report=True, automatic_from=[{"mission_id": 7, "column": "NextMisID0"}], reach_point="giver"
    )
    with pytest.raises(ValueError):
        offer_action(goal, offer)


@pytest.mark.parametrize(
    "field,value",
    [
        ("AutoAccept", "0"),
        ("AutoAcceptTrigerType", "3"),
        ("AutoComit", "1"),
        ("ScriptID", "80"),
        ("EventTriggerID", "7"),
        ("LogicID1", "5"),
        ("ComitNpcSceneID", "51"),
        ("TarPosX0", "1"),
        ("AceptIsFly", "-1"),
    ],
)
def test_personal_level_rejects_another_mounted_action(field, value):
    """Discard every physical contact or additional condition before generating a rule."""
    assert not personal_level_shape((2, 8), row() | {field: value})


@pytest.mark.parametrize(
    "problem", [None, "wrong_parent", "missing_evidence", "wrong_threshold", "private", "occupied"]
)
def test_level_loader_requires_exact_catalogue_parent_and_raw_level(problem):
    """Bind no NPC or delivery area while keeping the actual automatic predecessor."""
    catalog = {7: (False, {"NextMisID0": 8}, (4, 3)), 8: (False, {}, (2, 8))}
    rows = {8: row()}
    route = resolve_routes(catalog, rows, Admissions(personal_level_reports=True), {7}, personal_levels={8})[8]
    assert route.fields == {
        "automatic_from": [{"mission_id": 7, "column": "NextMisID0"}],
        "personal_level_report": True,
    }
    rule = Rule(
        mission_id=8,
        limit_id=38,
        logic_id=70,
        action={"reach_level": 180 if problem != "wrong_threshold" else 179},
        **route.fields,
    )
    parent = {"mission_id": 7, "scene_class": 51, "action": {"speak": True}}
    if problem == "wrong_parent":
        rule = rule.model_copy(update={"automatic_from": [AutomaticLink(mission_id=6, column="NextMisID0")]})
    if problem == "occupied":
        parent["auto_accept_next"] = 9
    scenes = {
        51: SimpleNamespace(
            supports_public_return=problem != "private", require_ground_contact=True, arrival_only=False
        )
    }
    tables = MissionTables(catalog, rows, rows, {}, personal_levels={} if problem == "missing_evidence" else {8: 180})
    arguments = (None, {8: rule}, {"99": {"experience": 0, "silver": 3}}, [parent], scenes)
    if problem:
        before = parent.copy()
        with pytest.raises(ValueError):
            load_continuations(*arguments, tables=tables)
        assert parent == before
    else:
        [mission] = load_continuations(*arguments, tables=tables)
        assert mission["npc"] is None and "turn_in_npc" not in mission
        assert mission["action"] == {"reach_level": 180} and mission["personal_level_report"] is True
        assert parent["auto_accept_next"] == 8 and mission["prerequisite_any_of"] == [7]


@pytest.fixture
def mounted_levels(tmp_path):
    """Mount two sequential level reports sharing one presentation alias."""
    base = {
        "Id": 8,
        "IsClientMis": 0,
        "MisType": 2,
        "LogicType": 8,
        "NextMisID0": 9,
        "SubMisType": -1,
        "ChapterID": -1,
        "IsCanAskHelp": 0,
        "IsFriendMis": 0,
        "AddSpeedBuff": 0,
        "MisGuideId": -1,
        "MissionTrackType": -1,
        "StatisticsID": 0,
        "AutoSendMailWriterName": "",
        "AutoSendMailContent": "",
        "RealMisId": 50,
        **{f"MisStateNeedMove{index}": -1 for index in range(1, 5)},
        **{
            name: value
            for name, value in row().items()
            if name
            in (
                "AutoAccept",
                "AutoAcceptTrigerType",
                "AutoComit",
                "ScriptID",
                "EventTriggerID",
                "LogicID1",
                "LogicID2",
                "LogicID0",
                "LimitID",
                "BonusID",
                "IsCanAbandon",
            )
        },
    }
    dictionary = {
        "Id": 8,
        "MainUIDec": "Level milestone",
        "TraceText1": "",
        "TraceText2": "",
        "ProgressText0": "0/1",
        "ProgressText1": "",
        "ProgressText2": "",
        "UsableItemID": -1,
        "TipsId": -1,
        "UnhideNpcDataID": -1,
        "IsAutoSearch": 0,
        "SearchMove": 0,
        "AutoBattleAfterSearch": 1,
        "IsAutoPickUp": 0,
        "PrepareAutoPickupTime": 0,
        "ShowPermanentEffect": 0,
        "SkipAcceptUI": 1,
        "SkipComitUI": 0,
        **{field: -1 for field in ("AceptSoundID", "ComitSoundID", "OptSoundID")},
    }
    for prefix, suffix in (("Acept", ""), ("Comit", ""), ("Tar", "0"), ("Tar", "1"), ("Tar", "2")):
        dictionary.update(
            {f"{prefix}{field}{suffix}": -1 for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")}
        )
        dictionary[f"{prefix}PosIsFly{suffix}" if suffix else f"{prefix}IsFly"] = 0
    for locale in ("CN", "EN"):
        table = tmp_path / "UpdateResPackage/ResData" / locale / "Table"
        table.mkdir(parents=True)
        write_rows(
            table / "MisBase_JD.txt",
            [
                base | {"Id": 7, "LogicType": 3, "RealMisId": -1, "NextMisID0": 8},
                base,
                base | {"Id": 9, "NextMisID0": -1, "BonusID": 100},
            ],
        )
        write_rows(
            table / "MisDictionary_JD.txt",
            [
                dictionary
                | {
                    "Id": key,
                    "TraceText0": (f"角色等级达到1转{level}级" if locale == "CN" else f"Reach A1 Lv.{level}"),
                    "AceptDesc": key * 10 + 1,
                    "ComitDesc": key * 10 + 2,
                    "OptDesc": key * 10 + 3,
                }
                for key, level in ((8, 60), (9, 80))
            ],
        )
        write_rows(
            table / "MisDialog_JD.txt",
            [
                dict(
                    Id=key * 100 + group,
                    GroupID=key * 10 + group,
                    CameraType=0,
                    SpeakerType=1,
                    SpeakerID=-1,
                    Content="Level report",
                    LifeTime=1,
                    SoundID=-1,
                    EffectID=-1,
                    AnimID=-1,
                    IsBlank=0,
                )
                for key in (8, 9)
                for group in (1, 2, 3)
            ],
        )
        write_rows(
            table / "GrowWay_JD.txt",
            [
                dict(
                    Id=index,
                    GrowLogicType=29,
                    GrowWayTaskType=2,
                    ShowLevel=level + 119,
                    Param1=level + 120,
                    Param2=-1,
                    Param3=-1,
                    Param4=-1,
                    Param5=-1,
                    Name=(
                        f"等级达到[086b3b]转生{level}[-]级" if locale == "CN" else f"Reach [086b3b]A1 Lv.{level}[-]."
                    ),
                )
                for index, level in ((1, 60), (2, 80))
            ],
        )
    return tmp_path


def test_exact_level_offsets_and_shared_alias(mounted_levels):
    """Use explicit numeric GrowWay thresholds and a distinct increasing alias chain."""
    assert read_level_offsets(mounted_levels) == {1: 120}
    result = read_personal_level_sources(mounted_levels, {8})
    assert result[8]["reason"] is None and result[8]["raw_level"] == 180
    assert read_personal_level_sources(mounted_levels, {9})[9]["raw_level"] == 200


def test_loader_rechecks_mounted_level_without_preloaded_match(mounted_levels):
    """The ordinary runtime loader obtains its own level and alias evidence from the source."""
    rule = Rule(
        mission_id=8,
        limit_id=38,
        logic_id=70,
        action={"reach_level": 180},
        personal_level_report=True,
        automatic_from=[{"mission_id": 7, "column": "NextMisID0"}],
    )
    parent = {"mission_id": 7, "scene_class": 51, "action": {"speak": True}}
    scenes = {51: SimpleNamespace(supports_public_return=True, require_ground_contact=True, arrival_only=False)}
    [mission] = load_continuations(mounted_levels, {8: rule}, {"99": {"experience": 0, "silver": 3}}, [parent], scenes)
    assert mission["action"] == {"reach_level": 180} and parent["auto_accept_next"] == 8


@pytest.mark.parametrize(
    "table,field,value,key",
    [
        ("GrowWay", "Param1", 181, 1),
        ("MisDictionary", "TarNpcDataID2", 99, 8),
        ("MisDictionary", "TraceText0", "Reach A2 Lv.60", 8),
        ("MisDialog", "SpeakerID", 44, 801),
        ("MisBase", "BonusID", 99, 9),
        ("MisBase", "NextMisID0", -1, 8),
    ],
)
def test_level_source_denies_conflicts_and_alias_replays(mounted_levels, table, field, value, key):
    """Reject both direct evidence changes and a broken related presentation alias."""
    for path in mounted_levels.glob(f"UpdateResPackage/ResData/*/Table/{table}_JD.txt"):
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        next(row for row in rows if int(row["Id"]) == key)[field] = value
        write_rows(path, rows)
    assert read_personal_level_sources(mounted_levels, {8})[8]["reason"] is not None
