"""Verify role-specific dialogue plans and their independent execution requirements."""

import json

import pytest
import quest_speech_plans
from audit_mission_targets import COMMON_ACTOR, COMMON_SCENE
from quest_speech_plans import compile_speech_plans, load_speech_plans
from test_quest_dialogue_contacts import write_rows

from pwm.config import mission_dialogues as dialogues


def mount(root, monkeypatch, problem=None):
    missions = []
    dictionaries = []
    lines = []
    for key in (9, 10):
        event = key if key == 10 and problem == "event" else -1
        missions.append(
            dict(
                Id=key,
                IsClientMis=0,
                MisType=4 if key == 10 and problem == "hidden" else 3,
                LogicType=3,
                NextMisID0=10 if key == 9 and problem != "conditional" else -1,
                NextMisID1=10 if key == 9 and problem == "conditional" else -1,
                LimitID=key,
                BonusID=key,
                LogicID0=key * 10,
                LogicID1=-1,
                LogicID2=-1,
                ScriptID=3302 if key == 10 and problem == "script" else -1,
                EventTriggerID=event,
                AutoAccept=0,
                AutoComit=0,
                AutoAcceptTrigerType=1,
                IsCanAbandon=0,
                RealMisId=-1,
                AutoSendMailWriterName="",
                AutoSendMailContent="",
                **dict.fromkeys(dialogues._CONVERSATION_BASE_FLAGS, 0),
            )
        )
        row = dict(
            Id=key,
            AceptDesc=key * 10 + 1,
            ComitDesc=key * 10 + 2,
            OptDesc=key * 10 + 3,
            **dict.fromkeys(dialogues._CONVERSATION_DICTIONARY_FLAGS, 0),
            **dict.fromkeys(dialogues._SECONDARY_POSITIONS, -1),
            SkipAcceptUI=0,
            AutoBattleAfterSearch=0,
            SearchMove=0,
        )
        for prefix, suffix, values in (
            ("Acept", "", (6, 39, 2, 3, 4)),
            ("Comit", "", (6, 40, 5, 3, 4)),
            ("Tar", "0", (6, 40, 5, 3, 4)),
        ):
            if key == 10 and prefix == "Tar" and problem == "report_only":
                values = (-1, -1, -1, -1, -1)
            if key == 10 and prefix == "Tar" and problem == "mismatch":
                values = (6, 40, 6, 3, 4)
            for field, value in zip(("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"), values, strict=True):
                row[prefix + field + suffix] = value
            row[prefix + ("PosIsFly" if prefix == "Tar" else "IsFly") + suffix] = 0
        dictionaries.append(row)
        for i, npc in enumerate((39, 40, 39), 1):
            lines.append(dict(Id=key * 10 + i, GroupID=key * 10 + i, SpeakerType=0, SpeakerID=npc))
    actors = []
    for actor in (39, 40):
        actors.append(dict(Id=actor, DialogID=actor + 100, **dict.fromkeys(COMMON_ACTOR, 0)))
        actors[-1].update(
            ForceId=1, Level=1, DialogRadius=2.0, ScriptID=-1, IsBoss=0, SkillstrategyIndex=-1, MissionNpcFlag=0
        )
    dialog = [dict(Id=actor + 100, **dict.fromkeys(dialogues._DIALOGUE_COLUMNS, -1)) for actor in (39, 40)]
    for row in dialog:
        row.update(MisID1=9, MisID2=10)
    scene = dict(Id=6, **dict.fromkeys(COMMON_SCENE, 0), IsBanDamage=0)
    scene.update(Type=1, IsOriginalWorldLoad=1, SceneResource=6, SceneRuleID=6, Length=512, Width=512)
    client = dict(
        Id=700,
        DataID=41 if problem in ("static_only", "hidden", "conditional") else 40,
        FlyDataID=40,
        SceneID=6,
        PosX=5,
        PosY=3,
        PosZ=4,
        FlyStat=0,
        CreateMisId=9,
        CreateMisState=1,
        RemoveMisId=10,
        RemoveMisState=4,
        FellowDistance=-1,
        FellowDir=-1,
        QiYuTargetID=-1,
        CreatType=0,
        NoCutOut=0,
        ForbidSceneType0=-1,
        ForbidSceneType1=-1,
        ForbidSceneType2=-1,
        MinCreateDate="20240229-04:00:00" if problem == "client_window" else -1,
        MaxCreateDate="20240313-03:59:59" if problem == "client_window" else -1,
    )
    for locale in ("CN", "EN"):
        folder = root / "UpdateResPackage" / "ResData" / locale / "Table"
        folder.mkdir(parents=True)
        write_rows(folder, "MisBase", missions)
        write_rows(folder, "MisDictionary", dictionaries)
        write_rows(folder, "NpcAttr", actors)
        write_rows(folder, "NpcDialog", dialog)
        write_rows(folder, "MisDialog", lines)
        write_rows(folder, "SceneClass", [scene])
        write_rows(folder, "ClientNpc", [client])
    static = {111: dict(m_Id=111, m_DataID=39, m_SceneID=6, m_PosX=2.0, m_PosY=3.0, m_PosZ=4.0)}
    if problem != "scoped":
        static[112] = dict(m_Id=112, m_DataID=40, m_SceneID=6, m_PosX=5.0, m_PosY=3.0, m_PosZ=4.0)
    offline = {
        "MisBase": {10: dict(m_Id=10, m_LimitID=10)},
        "MisLimit": {
            10: dict(m_Id=10, m_LowLevel=12, m_PreMisIDOr=[9], m_ServerStartTime=3 if problem == "time" else -1)
        },
        "NpcAttr": {a["Id"]: {"m_" + k: v for k, v in a.items()} for a in actors},
        "SceneNpc": static,
        "SceneClass": {6: {"m_" + k: v for k, v in scene.items()}},
        "MisEventTrigger": {10: dict(m_Id=10, m_EventType=[1, -1], m_BehaviorID=[100, -1])}
        if problem == "event"
        else {},
        "MisBehavior": {100: dict(m_Id=100, m_Type=6, m_Param=[1, 2, -1])} if problem == "event" else {},
    }
    monkeypatch.setattr(
        quest_speech_plans, "load_tables", lambda apk, schema, tables: {k: (v, None) for k, v in offline.items()}
    )
    monkeypatch.setattr(
        quest_speech_plans,
        "build_records",
        lambda apk, schema, root, ids, policy: {
            10: {
                "limit_id": 10,
                "relation": "same_parents",
                "local": [],
                "duplicates": [],
                "blocked": ["ServerStartTime"] if problem == "time" else [],
                "access": {"min_level": 12, "any_of": [9]} if problem != "time" else None,
            }
        },
    )


def test_exact_dialogue_and_scoped_actor_roundtrip(tmp_path, monkeypatch):
    mount(tmp_path, monkeypatch, "scoped")
    artifact = compile_speech_plans(tmp_path, None, "schema", {10})
    plan = artifact.plans[0]
    assert plan.recipient_kind == "exact_target"
    assert plan.giver.actor_id == 39 and plan.giver.membership
    assert plan.giver.placements[0].source == "scene_npc"
    assert plan.delivery.actor_id == 40 and plan.primary.actor_id == 40
    assert plan.delivery.placements[0].source == "client_npc"
    assert plan.delivery.placements[0].lifecycle.create_mission_id == 9
    assert plan.delivery.placements[0].lifecycle_order.create_path == [9, 10]
    assert plan.delivery.placements[0].lifecycle_order.remove_path == [10]
    assert plan.delivery.placements[0].lifecycle_order.confirmed
    assert "client_actor_lifecycle" in plan.blockers
    assert plan.admission.translated.min_level == 12
    assert plan.groups.report.lone_addressed_actor
    assert not plan.ready_to_bind
    file = tmp_path / "artifact.json"
    file.write_text(artifact.model_dump_json(), encoding="utf-8")
    assert load_speech_plans(tmp_path, None, "schema", file, expected_ids={10}) == artifact
    data = json.loads(file.read_text())
    data["plans"][0]["delivery"]["placements"][0]["lifecycle"]["remove_mission_id"] = 99
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="mounted"):
        load_speech_plans(tmp_path, None, "schema", file)


@pytest.mark.parametrize(
    "problem,kind,blocker",
    [
        ("report_only", "report_only", "client_actor_lifecycle"),
        ("mismatch", "unverified", "target_delivery_mismatch"),
        ("script", "exact_target", "script_unconfirmed"),
        ("time", "exact_target", "admission_ServerStartTime"),
        ("event", "exact_target", "event_program_unreviewed"),
        ("client_window", "exact_target", "client_actor_time_window"),
    ],
)
def test_partial_plans_keep_independent_conditions(tmp_path, monkeypatch, problem, kind, blocker):
    mount(tmp_path, monkeypatch, problem)
    plan = compile_speech_plans(tmp_path, None, "schema", {10}).plans[0]
    assert plan.recipient_kind == kind
    assert blocker in plan.blockers
    assert not plan.ready_to_bind
    if problem == "report_only":
        assert plan.primary is None
    if problem == "event":
        assert plan.event.local_dialogue_contract
        assert plan.event.program[0].behavior_type == 6
        assert plan.event.program[0].parameters == [1, 2, -1]
    if problem == "time":
        assert plan.admission.numeric_conditions["ServerStartTime"] == 3
    if problem == "client_window":
        life = next(place.lifecycle for place in plan.delivery.placements if place.lifecycle)
        assert life.min_create_date.day == 29 and life.max_create_date.hour == 3


@pytest.mark.parametrize(
    "problem, blocker",
    [
        ("static_only", None),
        ("hidden", "special_mission_family"),
        ("conditional", "conditional_predecessor_unverified"),
    ],
)
def test_binding_readiness_respects_special_and_conditional_families(tmp_path, monkeypatch, problem, blocker):
    mount(tmp_path, monkeypatch, problem)
    plan = compile_speech_plans(tmp_path, None, "schema", {10}).plans[0]
    if blocker is None:
        assert plan.ready_to_bind
    else:
        assert blocker in plan.blockers
        assert not plan.ready_to_bind
