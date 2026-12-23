"""Verify grounded walk objectives with an explicit NPC report."""

import csv
import json
import struct

import pytest
from compile_quest_balance import Goal
from compile_quest_batches import infer_offer, review_letter_walks
from quest_batch_routes import Admissions, Route
from test_mission_letters import change_field
from test_mission_letters import letters as letters
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.mission_catalog import read_mission_links
from pwm.config.mission_dialogues import additional_conversation_checks
from pwm.config.mission_rules import Rule, load_continuations
from pwm.config.mission_walk_reports import public_report_walk_npcs, verify_public_walk_reports
from pwm.config.world import game_options
from pwm.game.global_game import Scene
from pwm.game.global_missions import parse_missions
from pwm.game.navigation import PoleGrid


def fields(automatic=False):
    """Represent a mounted area followed by a stationary reporting actor."""
    row = {
        "AutoAccept": str(int(automatic)),
        "AutoComit": "0",
        "AutoAcceptTrigerType": "1",
        "ScriptID": "-1",
        "EventTriggerID": "-1",
        "LogicID1": "-1",
        "LogicID2": "-1",
        "AceptIsFly": "0",
        "TarPosIsFly0": "0",
        "ComitIsFly": "0",
        "AceptNpcSceneID": "6",
        "AceptNpcDataID": "51",
        "AceptPosX": "10",
        "AceptPosY": "10",
        "AceptPosZ": "10",
        "TarNpcSceneID0": "6",
        "TarNpcDataID0": "-1",
        "TarPosX0": "20",
        "TarPosY0": "10",
        "TarPosZ0": "20",
        "ComitNpcSceneID": "6",
        "ComitNpcDataID": "52",
        "ComitPosX": "25",
        "ComitPosY": "10",
        "ComitPosZ": "20",
    }
    if automatic:
        row.update(
            {name: "-1" for name in ("AceptNpcSceneID", "AceptNpcDataID", "AceptPosX", "AceptPosY", "AceptPosZ")}
        )
    return row


@pytest.mark.parametrize("pair", [(3, 5), (5, 5), (12, 5)])
def test_linked_manual_or_automatic_walk_report_shape(pair):
    """Permit an exact target and ordinary separate report through the generator."""
    goal = Goal(ids=[123], kind="reach", pay="local", radius=0.5)
    assert public_report_walk_npcs(pair, fields()) == (51, 52)
    assert infer_offer(goal, pair, fields(), independent=False).reach_point == "target"
    assert public_report_walk_npcs(pair, fields(True)) == (52,)
    assert (
        infer_offer(
            goal,
            pair,
            fields(True),
            independent=False,
            conditions={"automatic_from": [{"mission_id": 122, "column": "NextMisID0"}]},
        ).reach_point
        == "target"
    )
    with pytest.raises(ValueError):
        infer_offer(goal, pair, fields(), independent=True)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("AutoComit", "1"),
        ("ScriptID", "100"),
        ("EventTriggerID", "123"),
        ("LogicID1", "7"),
        ("TarPosIsFly0", "1"),
        ("TarNpcSceneID0", "11"),
        ("ComitNpcSceneID", "11"),
        ("ComitNpcDataID", "51"),
        ("TarNpcDataID0", "53"),
        ("TarPosX0", "-1"),
    ],
)
def test_walk_report_does_not_skip_other_conditions(field, value):
    """Reject moving actors, a different target, flight and other actions."""
    assert public_report_walk_npcs((3, 5), fields() | {field: value}) is None


def unspecified_fields():
    """Represent the absent movement hint without supplying a new coordinate."""
    return fields(True) | {name: "-1" for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0")}


def test_unspecified_movement_requires_an_explicit_automatic_local_approval():
    """All three original hints must be absent and the handoff must be explicit."""
    row = unspecified_fields()
    goal = Goal(ids=[123], kind="reach", pay="local", radius=0.5)
    edge = {"automatic_from": [{"mission_id": 122, "column": "NextMisID0"}]}
    assert public_report_walk_npcs((12, 5), row) is None
    assert public_report_walk_npcs((12, 5), row, grounded_if_unspecified=True) == (52,)
    with pytest.raises(ValueError):
        infer_offer(goal, (12, 5), row, independent=False, conditions=edge)
    offer = infer_offer(goal, (12, 5), row, independent=False, conditions=edge | {"grounded_if_unspecified": True})
    assert offer.grounded_if_unspecified and offer.reach_point == "target"
    assert offer.correct_contact_height is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("AceptIsFly", "0"),
        ("TarPosIsFly0", "1"),
        ("ComitIsFly", "0"),
        ("AutoAccept", "0"),
        ("TarNpcDataID0", "52"),
        ("EventTriggerID", "123"),
    ],
)
def test_unspecified_approval_does_not_hide_other_numeric_shapes(field, value):
    """The author switch cannot authorize flight, mismatched NPC targets, or events."""
    assert public_report_walk_npcs((12, 5), unspecified_fields() | {field: value}, grounded_if_unspecified=True) is None


@pytest.fixture
def grounded_letters(letters):
    """Two letter successors share an actor but only one has the unspecified hint."""
    for path in letters.glob("UpdateResPackage/ResData/*/Table/MisBase_JD.txt"):
        with path.open(encoding="utf-8", newline="") as stream:
            parent = next(csv.DictReader(stream, delimiter="\t"))
        parent["IsCanAbandon"] = 0
        first = parent | {
            "Id": 502,
            "MisType": 12,
            "LogicType": 5,
            "LogicID0": 5020,
            "LimitID": 502,
            "AutoAcceptTrigerType": 1,
            "NextMisID0": 503,
        }
        later = first | {"Id": 503, "NextMisID0": -1}
        other_parent = parent | {"Id": 601, "NextMisID0": 602, "LimitID": 601, "LogicID0": 6010}
        other = first | {"Id": 602, "NextMisID0": 603, "LimitID": 602, "LogicID0": 6020}
        write_rows(path, [parent, first, later, other_parent, other, later | {"Id": 603}])
        with path.with_name("MisDictionary_JD.txt").open(encoding="utf-8", newline="") as stream:
            dictionary = next(csv.DictReader(stream, delimiter="\t"))
        write_rows(
            path.with_name("MisDictionary_JD.txt"),
            [
                dictionary,
                dictionary
                | {k: v for k, v in unspecified_fields().items() if k in dictionary}
                | {"Id": 502, "AceptDesc": 5021, "ComitDesc": 5022, "OptDesc": 5023},
                dictionary | {"Id": 601, "AceptDesc": 6011, "ComitDesc": 6012, "OptDesc": 6013},
                dictionary
                | {k: v for k, v in fields(True).items() if k in dictionary}
                | {"Id": 602, "AceptDesc": 6021, "ComitDesc": 6022, "OptDesc": 6023},
            ],
        )
        with path.with_name("MisDialog_JD.txt").open(encoding="utf-8", newline="") as stream:
            dialogue = list(csv.DictReader(stream, delimiter="\t"))
        prompt = dialogue[0]
        dialogue.extend([prompt | {"Id": 60110, "GroupID": 6011}, prompt | {"Id": 60120, "GroupID": 6012}])
        for key in (502, 602):
            dialogue.extend(
                [
                    prompt | {"Id": key * 100 + 10, "GroupID": key * 10 + 1},
                    prompt | {"Id": key * 100 + 20, "GroupID": key * 10 + 2, "SpeakerType": 0, "SpeakerID": 52},
                ]
            )
        dialogue.append(prompt | {"Id": 60230, "GroupID": 6023})
        write_rows(path.with_name("MisDialog_JD.txt"), dialogue)
        write_rows(
            path.with_name("NpcAttr_JD.txt"),
            [
                {
                    "Id": 52,
                    "Level": 1,
                    "ForceId": 1,
                    "DialogRadius": 2,
                    "DialogID": 500,
                    "NpcType": 0,
                    "CombatNPC": 1,
                    "IsBoss": 0,
                    "ScriptID": -1,
                    "SkillstrategyIndex": -1,
                    "MissionNpcFlag": 0,
                    "DefaultSkillQueue": -1,
                }
            ],
        )
        write_rows(
            path.with_name("NpcDialog_JD.txt"),
            [{"Id": 500, **{f"MisID{index}": (502, 602)[index - 1] if index <= 2 else -1 for index in range(1, 101)}}],
        )
        placement = {
            "Id": 700,
            "DataID": 52,
            "FlyDataID": 52,
            "SceneID": 6,
            "PosX": 25,
            "PosY": 10,
            "PosZ": 20,
            "FlyStat": 0,
            "CreateMisId": 501,
            "CreateMisState": 1,
            "RemoveMisId": 503,
            "RemoveMisState": 4,
            "QiYuTargetID": -1,
            "CreatType": 0,
            "NoCutOut": 0,
            "FellowDistance": -1,
            "FellowDir": -1,
            "ForbidSceneType0": -1,
            "ForbidSceneType1": -1,
            "ForbidSceneType2": -1,
            "MinCreateDate": -1,
            "MaxCreateDate": -1,
        }
        write_rows(
            path.with_name("ClientNpc_JD.txt"),
            [placement, placement | {"Id": 701, "CreateMisId": 601, "RemoveMisId": 603}],
        )
    return letters


@pytest.mark.parametrize(
    "problem", [None, "disabled", "not_primary", "wrong_parent", "scheduled", "other_goal", "blocked"]
)
def test_family_approval_selects_only_verified_ground_successors(grounded_letters, problem):
    """Keep unknown flight hints blocked unless the whole stationary letter route is proved."""
    catalog = read_mission_links(grounded_letters)
    if problem == "scheduled":
        for path in grounded_letters.rglob("ClientNpc_JD.txt"):
            with path.open(encoding="utf-8", newline="") as stream:
                data = list(csv.DictReader(stream, delimiter="\t"))
            data[0]["MaxCreateDate"] = "20240229-04:00:00"
            write_rows(path, data)
    column = "NextMisID1" if problem == "not_primary" else "NextMisID0"
    parent = 601 if problem == "wrong_parent" else 501
    fields = {"automatic_from": [{"mission_id": parent, "column": column}]}
    routes = {502: Route("automatic", (parent,), fields, "trigger" if problem == "blocked" else None)}
    goal = Goal(ids=[502], kind="speak" if problem == "other_goal" else "reach", pay="local")
    approved = review_letter_walks(
        grounded_letters,
        catalog,
        {502: unspecified_fields()},
        {502: goal},
        routes,
        Admissions(ground_stationary_letters=problem != "disabled"),
    )
    assert approved == (set() if problem else {502})


def test_grounded_letter_approval_does_not_waive_the_shared_combat_actor(grounded_letters):
    """Allow only the reviewed walk, even with another mission at the same actor."""
    catalog = read_mission_links(grounded_letters)
    rows = {502: unspecified_fields(), 602: fields(True)}
    assert verify_public_walk_reports(grounded_letters, catalog, rows) == set()
    assert verify_public_walk_reports(grounded_letters, catalog, rows, grounded_if_unspecified={502}) == {502}
    denied = additional_conversation_checks(
        grounded_letters, catalog, {502: (52,), 602: (52,)}, automatic=True, stationary_walks={502}
    )
    assert denied == {602: "dialogue_actor_condition"}


@pytest.mark.parametrize("problem", ["ambiguous_placement", "inconsistent_optional_dialogue"])
def test_grounded_letter_rejects_ambiguous_evidence(grounded_letters, problem):
    """An optional group or actor reference must agree in all mounted languages."""
    if problem == "ambiguous_placement":
        for path in grounded_letters.glob("UpdateResPackage/ResData/*/Table/ClientNpc_JD.txt"):
            with path.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream, delimiter="\t"))
            write_rows(path, rows + [rows[0] | {"Id": 702}])
    else:
        path = grounded_letters / "UpdateResPackage/ResData/EN/Table/MisDialog_JD.txt"
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        write_rows(path, rows + [rows[0] | {"Id": 50230, "GroupID": 5023}])
    assert not verify_public_walk_reports(
        grounded_letters,
        read_mission_links(grounded_letters),
        {502: unspecified_fields()},
        grounded_if_unspecified={502},
    )


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "wrong_parent_action",
        "unapproved",
        "off_surface",
        "actor_target",
        "narrator",
        "combat_narrator",
        "unknown_narrator",
        "narrator_effect",
        "different_target",
    ],
)
def test_loader_keeps_grounded_letter_walk_and_exact_report(grounded_letters, problem):
    """Auto-accept from the actual letter and preserve the original target and actor."""
    if problem in ("actor_target", "different_target"):
        for field, value in (("TarNpcDataID0", 52 if problem == "actor_target" else 53), ("TarPosX0", 25)):
            change_field(grounded_letters, "MisDictionary", field, value, key=502)
    if problem in ("narrator", "combat_narrator", "unknown_narrator", "narrator_effect"):
        change_field(grounded_letters, "MisDialog", "SpeakerType", 0, key=50210)
        change_field(grounded_letters, "MisDialog", "SpeakerID", 53, key=50210)
        if problem != "unknown_narrator":
            for path in grounded_letters.rglob("NpcAttr_JD.txt"):
                with path.open(encoding="utf-8", newline="") as stream:
                    rows = list(csv.DictReader(stream, delimiter="\t"))
                write_rows(path, rows + [rows[0] | {"Id": 53, "CombatNPC": int(problem == "combat_narrator")}])
        if problem == "narrator_effect":
            change_field(grounded_letters, "MisDialog", "EffectID", 123, key=50210)
    floor = struct.pack("<IBBHH", 0, 1, 0, 1100 if problem == "off_surface" else 1000, 600)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 30.0, 30.0, 0.0, 60, 60) + floor * 3600)
    scene = Scene(6, (10, 11 if problem == "off_surface" else 10, 10), ground=ground, require_ground_contact=True)
    parent = {
        "mission_id": 501,
        "scene_class": 6,
        "npc": None,
        "action": {"read_message": True} if problem != "wrong_parent_action" else {"complete_on_accept": True},
    }
    rule = Rule(
        mission_id=502,
        limit_id=502,
        logic_id=5020,
        automatic_from=[{"mission_id": 501, "column": "NextMisID0"}],
        grounded_if_unspecified=problem != "unapproved",
        action={"reach": {"point": "target", "radius": 1, "requires_interaction": False}},
    )
    arguments = (grounded_letters, {502: rule}, {"501": {"experience": 1, "silver": 1}}, [parent], {6: scene})
    if problem not in (None, "actor_target", "narrator"):
        with pytest.raises(ValueError):
            load_continuations(*arguments)
        return
    [mission] = load_continuations(*arguments)
    assert parent["auto_accept_next"] == 502 and mission["prerequisite_any_of"] == [501]
    assert mission["npc"] is None and mission["turn_in_npc"]["data_id"] == 52
    assert mission["turn_in_npc"]["position"] == [25, 10, 20]
    assert mission["action"]["position"] == [25 if problem == "actor_target" else 20, 10, 20]
    assert not mission.get("turn_in_on_public_move")


@pytest.mark.parametrize(
    ("table", "column", "value", "key"),
    [
        ("ClientNpc", "CreateMisId", 601, 700),
        ("ClientNpc", "CreateMisState", 2, 700),
        ("ClientNpc", "RemoveMisId", 502, 700),
        ("ClientNpc", "RemoveMisState", 1, 700),
        ("ClientNpc", "PosY", 10.1, 700),
        ("ClientNpc", "FlyStat", 1, 700),
        ("ClientNpc", "FellowDistance", 1, 700),
        ("NpcAttr", "DefaultSkillQueue", 73, 52),
        ("NpcAttr", "ScriptID", 100, 52),
        ("MisDictionary", "AutoBattleAfterSearch", 1, 502),
        ("MisBase", "AutoSendMailContent", "A mailed item", 501),
    ],
)
def test_grounded_letter_requires_exact_stationary_source(grounded_letters, table, column, value, key):
    """Reject other lifetimes, movement, battle behavior and nonletter parents."""
    change_field(grounded_letters, table, column, value, key=key)
    assert (
        verify_public_walk_reports(
            grounded_letters,
            read_mission_links(grounded_letters),
            {502: unspecified_fields()},
            grounded_if_unspecified={502},
        )
        == set()
    )


def write_rows(path, rows):
    """Write localized fixture rows while retaining their header order."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def extend_rows(path, defaults, key, values):
    """Add mounted columns and replace one row's values."""
    with path.open(encoding="utf-8", newline="") as stream:
        rows = [row | defaults for row in csv.DictReader(stream, delimiter="\t")]
    next(row for row in rows if row["Id"] == str(key)).update(values)
    write_rows(path, rows)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "other_speaker",
        "sound",
        "blank",
        "combat_actor",
        "second_target",
        "unchecked_ground",
        "flight",
        "wrong_trigger",
        "unsupported_target",
    ],
)
@pytest.mark.parametrize("automatic", [False, True])
def test_extended_walk_report_uses_mounted_evidence_in_loader(world, tmp_path, problem, automatic):
    """Keep the explicit reach and NPC report while refusing other dialogue actions."""
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    world.game_scene["require_ground_contact"] = problem != "unchecked_ground"
    mission_id = 7900
    if automatic:
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        (tmp_path / "map.poles").write_bytes(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2, 0.5, 10, 4, 1) + floor * 4)
    add_synthetic_continuation(tmp_path, 831, mission_id, 980111, 980112, 5, 2.5, target_npc_id=-1)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        base = {
            "AutoAcceptTrigerType": 1,
            "IsCanAskHelp": 0,
            "IsFriendMis": 0,
            "AddSpeedBuff": 0,
            "RealMisId": -1,
            "AutoSendMailWriterName": "",
            "AutoSendMailContent": "",
            **{f"MisStateNeedMove{index}": -1 for index in range(1, 5)},
        }
        extend_rows(
            path,
            base,
            mission_id,
            {
                "MisType": 3,
                "AutoAccept": int(automatic),
                "AutoAcceptTrigerType": 2 if problem == "wrong_trigger" else 1,
            },
        )
        dictionary = {
            "UsableItemID": -1,
            "UnhideNpcDataID": -1,
            "IsAutoPickUp": 0,
            "PrepareAutoPickupTime": 0,
            "IsAutoSearch": 0,
            "SkipAcceptUI": 0,
            "SkipComitUI": 0,
            "AutoBattleAfterSearch": 0,
            "SearchMove": 1,
            "AceptSoundID": -1,
            "ComitSoundID": -1,
            "OptSoundID": -1,
            "ShowPermanentEffect": 0,
            "AceptDesc": -1,
            "ComitDesc": -1,
            "OptDesc": -1,
            "ProgressText0": "0/1",
            "ProgressText1": "",
            "ProgressText2": "",
            **{f"TarNpc{field}{index}": -1 for field in ("DataID", "SceneID") for index in (1, 2)},
            **{f"TarPos{axis}{index}": -1 for axis in "XYZ" for index in (1, 2)},
            **{f"TarPosIsFly{index}": 0 for index in (1, 2)},
        }
        extend_rows(
            path.with_name("MisDictionary_JD.txt"),
            dictionary,
            mission_id,
            {
                "ComitNpcDataID": 76,
                "ComitPosX": 0.75,
                **(
                    {
                        "AceptNpcSceneID": -1,
                        "AceptNpcDataID": -1,
                        "AceptPosX": -1,
                        "AceptPosY": -1,
                        "AceptPosZ": -1,
                        "TarPosX0": 1.25,
                    }
                    if automatic
                    else {}
                ),
                **({"TarPosX0": 100} if problem == "unsupported_target" else {}),
                "TarPosIsFly0": int(problem == "flight"),
                "AceptDesc": 79001,
                "ComitDesc": 79002,
                "OptDesc": 79003,
                "TarNpcSceneID2": 17 if problem == "second_target" else -1,
            },
        )
        actors = []
        for npc, dialogue in ((39, 200), (76, 201), (52, 202)):
            actors.append(
                {
                    "Id": npc,
                    "Level": 1,
                    "ForceId": 1,
                    "DialogRadius": 0.25,
                    "DialogID": dialogue,
                    "NpcType": 0,
                    "CombatNPC": int(problem == "combat_actor" and npc == 76),
                    "IsBoss": 0,
                    "ScriptID": -1,
                    "SkillstrategyIndex": -1,
                    "MissionNpcFlag": 0,
                }
            )
        write_rows(path.with_name("NpcAttr_JD.txt"), actors)
        write_rows(
            path.with_name("NpcDialog_JD.txt"),
            [
                {
                    "Id": group,
                    **{f"MisID{index}": mission_id if group != 202 and index == 1 else -1 for index in range(1, 101)},
                }
                for group in (200, 201, 202)
            ],
        )
        dialogue = []
        for group, speaker in ((79001, 39), (79002, 76), (79003, 39)):
            report = group == 79002
            dialogue.append(
                {
                    "Id": group * 10,
                    "GroupID": group,
                    "SpeakerType": 1 if automatic and not report else 0,
                    "SpeakerID": -1
                    if automatic and not report
                    else (39 if report and problem == "other_speaker" else speaker),
                    "CameraType": 0,
                    "LifeTime": 1,
                    "SoundID": 500 if report and problem == "sound" else -1,
                    "EffectID": -1,
                    "AnimID": -1,
                    "IsBlank": 0,
                    "Content": "" if report and problem == "blank" else "Quest dialogue",
                }
            )
        write_rows(path.with_name("MisDialog_JD.txt"), dialogue)
    rule = dict(
        mission_id=mission_id,
        limit_id=980111,
        logic_id=980112,
        action={"reach": {"point": "target", "radius": 0.4, "requires_interaction": False}},
    )
    if automatic:
        rule["automatic_from"] = [{"mission_id": 831, "column": "NextMisID0"}]
    world.game_mission_rules = tmp_path / "walk-report.json"
    world.game_mission_rules.write_text(json.dumps([rule]))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, settings = game_options(world)
    missions = parse_missions(settings["quest"])
    mission = missions[mission_id]
    assert mission.prerequisites == (831,)
    if automatic:
        assert missions[831].auto_accept_next == mission_id and mission.npc is None
    else:
        assert mission.npc.data_id == 39
    assert mission.turn_in_npc.data_id == 76
    assert mission.action.position == (1.25 if automatic else 0.75, 2.5, 0.25)
    assert not mission.complete_on_accept and not mission.turn_in_on_public_move
