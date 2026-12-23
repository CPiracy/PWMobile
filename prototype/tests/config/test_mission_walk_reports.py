"""Verify grounded walk objectives with an explicit NPC report."""

import csv
import json

import pytest
from compile_quest_balance import Goal
from compile_quest_batches import infer_offer
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.mission_walk_reports import public_report_walk_npcs
from pwm.config.world import game_options
from pwm.game.global_missions import parse_missions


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
    "problem", [None, "other_speaker", "sound", "blank", "combat_actor", "second_target", "unchecked_ground"]
)
def test_extended_walk_report_uses_mounted_evidence_in_loader(world, tmp_path, problem):
    """Keep the explicit reach and NPC report while refusing other dialogue actions."""
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    world.game_scene["require_ground_contact"] = problem != "unchecked_ground"
    mission_id = 7900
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
        extend_rows(path, base, mission_id, {"MisType": 3})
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
                    "SpeakerType": 0,
                    "SpeakerID": 39 if report and problem == "other_speaker" else speaker,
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
    world.game_mission_rules = tmp_path / "walk-report.json"
    world.game_mission_rules.write_text(json.dumps([rule]))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, settings = game_options(world)
    mission = parse_missions(settings["quest"])[mission_id]
    assert mission.prerequisites == (831,)
    assert mission.npc.data_id == 39 and mission.turn_in_npc.data_id == 76
    assert mission.action.position == (0.75, 2.5, 0.25)
    assert not mission.complete_on_accept and not mission.turn_in_on_public_move
