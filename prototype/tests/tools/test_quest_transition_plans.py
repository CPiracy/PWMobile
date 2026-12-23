"""Synthetic checks for offline numeric destination bindings."""

import json

import pytest
import quest_transition_plans
from quest_transition_plans import compile_transition_plans, load_transition_plans
from test_quest_actions import write_table


def schema_for(classes):
    return "\n".join(
        f"public class Tab_{name} //\n{{\n"
        + "\n".join(f"[SerializeField] private {kind} m_{field};" for field, kind in fields.items())
        + "\n}"
        for name, fields in classes.items()
    )


def mount(
    root,
    monkeypatch,
    *,
    target=-1,
    offline_dest=200,
    flight=0,
    conflict=False,
    scene_conflict=False,
    copy_conflict=False,
):
    def mission(key, successor, logic, kind, client=0):
        return dict(
            Id=key,
            IsClientMis=client,
            MisType=3,
            LogicType=kind,
            NextMisID0=successor,
            LimitID=key,
            BonusID=key,
            LogicID0=logic,
            LogicID1=-1,
            LogicID2=-1,
            ScriptID=3302 if key == 2 else -1,
            EventTriggerID=-1,
            AutoAccept=int(key == 2),
            AutoAcceptTrigerType=1,
            AutoComit=int(key == 2),
            IsCanAbandon=0,
            MisStateNeedMove1=0,
            MisStateNeedMove2=0,
            MisStateNeedMove3=0,
            MisStateNeedMove4=0,
        )

    bases = [mission(1, 2, 10, 3), mission(2, 3, 20, 7), mission(3, -1, 30, 3)]
    scenes = [
        dict(
            Id=91,
            Type=1,
            CopySceneID=0,
            SourceSceneClass=91,
            SceneResource=10,
            SceneRuleID=1,
            Near_SceneID=91,
            Near_x=0,
            Near_y=0,
            Near_z=0,
            Entry_x=0,
            Entry_y=0,
            Entry_z=0,
        )
    ]
    for key in (200, 201):
        scenes.append(
            dict(
                Id=key,
                Type=2,
                CopySceneID=key + 100,
                SourceSceneClass=-1,
                SceneResource=20,
                SceneRuleID=2,
                Near_SceneID=91,
                Near_x=1,
                Near_y=2,
                Near_z=3,
                Entry_x=4,
                Entry_y=5,
                Entry_z=6,
            )
        )
    copies = [
        dict(Id=300, IsOpen=1, EnterMode=1, ScriptID=3302, UseDefaultSendResult=1, LastBossNpcID=-1),
        dict(Id=301, IsOpen=1, EnterMode=1, ScriptID=3302, UseDefaultSendResult=1, LastBossNpcID=-1),
    ]

    def dictionary(key, giver=(-1, -1, (-1, -1, -1)), report=(-1, -1, (-1, -1, -1)), tar=(-1, -1, (-1, -1, -1))):
        row = dict(Id=key)
        for pre, suffix, values in (("Acept", "", giver), ("Comit", "", report), ("Tar", "0", tar)):
            scene, npc, point = values
            row.update(
                {
                    f"{pre}NpcSceneID{suffix}": scene,
                    f"{pre}NpcDataID{suffix}": npc,
                    f"{pre}PosX{suffix}": point[0],
                    f"{pre}PosY{suffix}": point[1],
                    f"{pre}PosZ{suffix}": point[2],
                    f"{pre}{'PosIsFly' if pre == 'Tar' else 'IsFly'}{suffix}": 0,
                }
            )
        return row

    dictionaries = [
        dictionary(1, report=(91, 80, (1, 2, 3))),
        dictionary(2, tar=(91, 80, (1, 2, 3)) if target == 91 else (target, -1, (-1, -1, -1))),
        dictionary(3),
    ]
    for locale in ("CN", "EN"):
        folder = root / "UpdateResPackage" / "ResData" / locale / "Table"
        folder.mkdir(parents=True)
        write_table(folder, "MisBase", bases)
        write_table(folder, "MisDictionary", dictionaries)
        write_table(folder, "SceneClass", scenes)
        write_table(folder, "CopyScene", copies)
    base_fields = {
        f: "int"
        for f in (
            "Id",
            "IsClientMis",
            "MisType",
            "LogicType",
            "LimitID",
            "BonusID",
            "EventTriggerID",
            "AutoAccept",
            "AutoAcceptTrigerType",
            "AutoComit",
            "IsCanAbandon",
        )
    }
    base_fields.update(NextMisID="int[]", LogicID="int[]", MisStateNeedMove="int[]")
    copy_fields = dict(Id="int", IsOpen="int", EnterMode="int")
    scene_fields = {f: "int" for f in ("Id", "Type", "CopySceneID", "SourceSceneClass", "SceneResource", "SceneRuleID")}
    scene_fields.update(EntryX="float", EntryY="float", EntryZ="float")
    table_schema = schema_for(
        {"MisBase": base_fields, "MisCopyScene": {"Id": "int"}, "CopyScene": copy_fields, "SceneClass": scene_fields}
    )
    base = {f"m_{f}": bases[1][f] for f, kind in base_fields.items() if not kind.endswith("[]")}
    base.update(m_NextMisID=[3], m_LogicID=[20, -1, -1], m_MisStateNeedMove=[0, 0, 0, 0])
    scene = {f"m_{f}": scenes[offline_dest - 199][f] for f, kind in scene_fields.items() if kind == "int"}
    scene.update(m_EntryX=4.0, m_EntryY=5.0, m_EntryZ=6.0)
    source = {
        "MisBase": {2: base},
        "MisCopyScene": {
            20: dict(
                m_Id=20,
                m_SceneID=offline_dest,
                m_EnterSceneID=91,
                m_EnterNpcDataID=80,
                m_EnterNpcIsFly=flight,
                m_EnterPosX=1.0,
                m_EnterPosY=2.0,
                m_EnterPosZ=3.0,
            )
        },
        "SceneClass": {offline_dest: scene},
        "CopyScene": {offline_dest + 100: {"m_Id": offline_dest + 100, "m_IsOpen": 1, "m_EnterMode": 1}},
    }
    if conflict:
        source["MisBase"][2]["m_BonusID"] = 22
    if scene_conflict:
        source["SceneClass"][offline_dest]["m_CopySceneID"] = 999
    if copy_conflict:
        source["CopyScene"][offline_dest + 100]["m_EnterMode"] = 2
    monkeypatch.setattr(
        quest_transition_plans, "load_tables", lambda apk, schema, tables: {k: (v, None) for k, v in source.items()}
    )
    return table_schema


def test_missing_destination_is_recovered_without_entry_permission(tmp_path, monkeypatch):
    schema = mount(tmp_path, monkeypatch)
    artifact = compile_transition_plans(tmp_path, None, schema, {2})
    plan = artifact.plans[0]
    assert plan.destination.scene_class == 200
    assert plan.destination.copy_scene_id == 300
    assert plan.mounted_reason == "missing_target"
    assert plan.mounted_destination is None
    assert plan.mounted_successor_contacts == []
    assert plan.source_kind == "offline_recovered"
    assert "script_callback_unverified" in plan.blockers
    assert "entry_contact_unverified" in plan.blockers
    assert plan.entry.npc_id == 80
    file = tmp_path / "plan.json"
    file.write_text(artifact.model_dump_json(), encoding="utf-8")
    assert load_transition_plans(tmp_path, None, schema, file, expected_ids={2}) == artifact
    data = json.loads(file.read_text())
    data["plans"][0]["destination"]["copy_scene_id"] = 301
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="mounted"):
        load_transition_plans(tmp_path, None, schema, file)


def test_ambiguous_mounted_portal_and_explicit_flight_conflict(tmp_path, monkeypatch):
    schema = mount(tmp_path, monkeypatch, target=91, offline_dest=201, flight=1)
    plan = compile_transition_plans(tmp_path, None, schema, {2}).plans[0]
    assert plan.destination.scene_class == 201
    assert plan.mounted_candidates == [200, 201]
    assert plan.source_kind == "offline_recovered"
    assert "entry_flight_conflict" in plan.blockers
    assert "flight_required" in plan.blockers
    assert plan.matched_contacts == ["Tar"]


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({"target": 200, "offline_dest": 201}, "mounted_destination_conflict"),
        ({"conflict": True}, "base_version_conflict"),
        ({"scene_conflict": True}, "scene_version_conflict"),
        ({"copy_conflict": True}, "copy_version_conflict"),
    ],
)
def test_inconsistent_numeric_sources_are_rejected(tmp_path, monkeypatch, kwargs, reason):
    schema = mount(tmp_path, monkeypatch, **kwargs)
    artifact = compile_transition_plans(tmp_path, None, schema, {2})
    assert not artifact.plans
    assert reason in artifact.rejected[0].reasons
