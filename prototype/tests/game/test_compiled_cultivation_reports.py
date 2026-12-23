"""Exercise source-verified synthetic rank report releases over the game listener."""

import csv
import json
import struct
from functools import partial
from pathlib import Path

import test_global_game as fixture
from compile_quest_balance import BalancePlan
from loopback_client import integer
from quest_progression_routes import progression_report
from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result

from pwm.config import mission_dialogues as dialogues
from pwm.config.base import read_profile_document
from pwm.config.mission_cultivation import _LIMIT_FIELDS
from pwm.config.mission_rank_routes import RankRoutePolicy
from pwm.config.world import read_quest_profile
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid

TRIAL = 100
REPORTS = (201, 202)
PARENTS = (101, 102)
POINT = (0.25, 2.5, 0.25)
NPC = 39


def rank_catalog(root):
    """Write two complete agreeing synthetic localized snapshots for the released rank routes."""
    bases, dictionaries = [], []
    for key, limit, successor, pair, logic in (
        (TRIAL, 1000, -1, (2, 3), 10),
        (PARENTS[0], 1001, REPORTS[0], (2, 3), 10),
        (PARENTS[1], 1002, REPORTS[1], (2, 3), 10),
        (REPORTS[0], 2001, -1, (1, 13), 999),
        (REPORTS[1], 2002, -1, (1, 13), 999),
    ):
        bases.append(
            {
                "Id": key,
                "IsClientMis": 0,
                "MisType": pair[0],
                "LogicType": pair[1],
                "NextMisID0": successor,
                "NextMisID1": -1,
                "LimitID": limit,
                "BonusID": key + 1000,
                "LogicID0": logic,
                "LogicID1": -1,
                "LogicID2": -1,
                "ScriptID": -1,
                "EventTriggerID": -1,
                "AutoAccept": 0,
                "AutoComit": 0,
                "AutoAcceptTrigerType": 1,
                "IsCanAbandon": 0,
                "RealMisId": -1,
                "AutoSendMailWriterName": "",
                "AutoSendMailContent": "",
                **dict.fromkeys(dialogues._CONVERSATION_BASE_FLAGS, 0),
            }
        )
        if key not in REPORTS:
            continue
        record = {
            "Id": key,
            "AceptDesc": key,
            "ComitDesc": key,
            "OptDesc": key,
            "ProgressText0": "0/1",
            "ProgressText1": "",
            "ProgressText2": "",
            **dict.fromkeys(dialogues._CONVERSATION_DICTIONARY_FLAGS, 0),
            **dict.fromkeys(dialogues._SECONDARY_POSITIONS, -1),
            "SkipAcceptUI": 0,
            "AutoBattleAfterSearch": 0,
            "SearchMove": 0,
        }
        for prefix, suffix in (("Acept", ""), ("Tar", "0"), ("Comit", "")):
            for field, value in zip(("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"), (6, NPC, *POINT), strict=True):
                record[prefix + field + suffix] = value
            record[prefix + ("PosIsFly" if prefix == "Tar" else "IsFly") + suffix] = 0
        for index in (1, 2):
            record[f"TarNpcDataID{index}"] = record[f"TarNpcSceneID{index}"] = -1
        dictionaries.append(record)
    tables = {
        "MisBase": bases,
        "MisDictionary": dictionaries,
        "NpcAttr": [{"Id": NPC, "DialogID": 44, **dict.fromkeys(dialogues._PEACEFUL_NPC_FIELDS, 0), "ForceId": 1}],
        "NpcDialog": [
            {"Id": 44, **dict.fromkeys(dialogues._DIALOGUE_COLUMNS, -1), "MisID1": REPORTS[0], "MisID2": REPORTS[1]}
        ],
        "MisDialog": [
            {
                "Id": key,
                "GroupID": key,
                "SpeakerType": 0,
                "SpeakerID": NPC,
                "Content": "Synthetic report",
                "CameraType": 0,
                "LifeTime": 0,
                "SoundID": -1,
                "EffectID": -1,
                "AnimID": -1,
                "IsBlank": 0,
            }
            for key in REPORTS
        ],
        "XiuZhenLevel": [
            {
                "Id": 0,
                "Camp": -1,
                "OppositionXiuZhenLevel": -1,
                "NextXiuZhenLevel0": 1,
                "NextXiuZhenLevel1": -1,
                "OpenLevel": 1,
                **dict.fromkeys(_LIMIT_FIELDS, -1),
            },
            {
                "Id": 1,
                "Camp": -1,
                "OppositionXiuZhenLevel": -1,
                "NextXiuZhenLevel0": -1,
                "NextXiuZhenLevel1": -1,
                "OpenLevel": 1,
                **dict.fromkeys(_LIMIT_FIELDS, -1),
                "DefaultMisLimit": 1000,
                "YaoShouMisLimit": 1001,
                "YaoJingMisLimit": 1002,
            },
        ],
        "XiuZhenLevelUp": [
            {"Id": 1, "XianXiuZhenID": 0, "MoXiuZhenID": 0},
            {"Id": 2, "XianXiuZhenID": 1, "MoXiuZhenID": 1},
        ],
    }
    for locale in ("en", "cn"):
        directory = root / "UpdateResPackage" / "ResData" / locale / "Table"
        directory.mkdir(parents=True)
        for name, rows in tables.items():
            with (directory / f"{name}_JD.txt").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t")
                writer.writeheader()
                writer.writerows(rows)


def game_profiles():
    """Prepare the independent parents and one real scripted advancement copy."""
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10.0, 2, 1) + cell * 2)
    origin = Scene(6, POINT, ground=ground, require_ground_contact=True, npcs=(SceneNpc(1, NPC, POINT, 1, 0),))
    copy = Scene(7, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=6, environment_id=-1)
    base = {"scene_class": 6, "npc": {"data_id": NPC, "position": list(POINT), "radius": 1}, "prerequisite_id": None}
    quests = [
        dict(
            base,
            mission_id=TRIAL,
            action={
                "copy_scene": {
                    "scene_class": 7,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                    "return_position": list(POINT),
                    "events": [{"trigger": [1, 763]}],
                }
            },
        ),
        *(dict(base, mission_id=key, action={"complete_on_accept": True}) for key in PARENTS),
    ]
    return origin, copy, quests


def test_generated_rank_reports_use_real_earned_trial_and_pay_once(tmp_path):
    """Compile two neutral source-backed reports and claim each once after the actual common trial."""
    rank_catalog(tmp_path)
    origin, copy, quests = game_profiles()
    directory = Path(__file__).with_name("fixtures")
    plan = BalancePlan.model_validate(read_profile_document(directory / "compiled_rank_balance.toml"))
    policy = RankRoutePolicy.model_validate(read_profile_document(directory / "compiled_rank_policy.toml"))
    cultivation = {"target_level": 2, "mission_id": TRIAL}
    config = dict(
        quest=quests, extra_scenes=(copy,), cultivation=cultivation, starting_stats=fixture.LAB_STARTING_STATS
    )
    admissions = {
        key: {"verified": True, "blocked": [], "min_level": 1, "any_of": [parent], "all_of": [], "excluded": []}
        for key, parent in zip(REPORTS, PARENTS, strict=True)
    }
    report = progression_report(tmp_path, plan, origin, config, policy, admissions)
    assert report["summary"]["rank_runtime_ready"] == 2, report["rank_routes"]
    blocked_admissions = admissions | {202: dict(admissions[202], min_level=3)}
    partial_result = progression_report(tmp_path, plan, origin, config, policy, blocked_admissions)
    assert [entry["mission_id"] for entry in partial_result["compiled_rank_missions"]] == [201]
    assert "level_unreachable" in partial_result["rank_routes"][202]["blocked"]
    assert not partial_result["rank_routes"][202]["runtime_ready"]
    compiled = report["compiled_rank_missions"]
    assert [entry["mission_id"] for entry in compiled] == list(REPORTS)
    assert all(entry["action"] == {"reach_cultivation": 2, "cultivation_trial_id": TRIAL} for entry in compiled)
    # Use the normal profile-list loader on the generated JSON fragment.
    base_file, rank_file = tmp_path / "base.json", tmp_path / "ranks.json"
    base_file.write_text(json.dumps(quests), encoding="utf-8")
    rank_file.write_text(json.dumps(compiled), encoding="utf-8")
    loaded = read_quest_profile([base_file, rank_file])
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "rank.db"
    with case.serve(
        origin,
        extra_scenes=(copy,),
        quest=loaded,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, cultivation=cultivation),
    ) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "CompiledRanks")
            case.read_scene(client, role, class_id=origin.class_id)
            acknowledge(client)
            for key, parent in zip(REPORTS, PARENTS, strict=True):
                assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT) == {2: 0}
                assert request_result(client, MISSION_ACCEPT, parent, MISSION_ACCEPT_RESULT)[2] == 1
                assert request_result(client, MISSION_COMMIT, parent, MISSION_COMMIT_RESULT)[2] == 1
                assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT)[2] == 1
                assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
            with web.transaction() as database:
                assert all(mission_stage(database, role, key) == ACCEPTED for key in REPORTS)
            assert request_result(client, MISSION_ACCEPT, TRIAL, MISSION_ACCEPT_RESULT)[2] == 1
            client.send(12692, integer(1, 2))
            case.read_scene(client, role, class_id=copy.class_id, include_config=False)
            acknowledge(client)
            client.send(11637, integer(1, 1) + integer(2, 763))
            case.take(client, 11827)
            case.take(client, 10167)
            case.read_scene(client, role, class_id=origin.class_id, include_config=False)
            acknowledge(client)
            assert game.earned_cultivation_level(role) == 2
            with web.transaction() as database:
                assert all(mission_stage(database, role, key) == COMPLETED for key in REPORTS)
            for key in REPORTS:
                assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 1
                assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
            packets_through_heartbeat(client)
            with web.transaction() as database:
                assert all(mission_stage(database, role, key) == TURNED_IN for key in REPORTS)
                assert wallet_balance(database, role, SILVER_COIN, 0) == 34
