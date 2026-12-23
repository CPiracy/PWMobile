"""Verify script-group evidence and boundaries from mounted numeric tables."""

import csv

import pytest
from quest_script_groups import review_script_groups


def write_table(directory, table, rows):
    with (directory / f"{table}_JD.txt").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def mount(root, conflict=False):
    def mission(key, script, child=-1, *, client=0, logic=3, event=-1, branch=-1):
        return dict(
            Id=key,
            IsClientMis=client,
            MisType=3,
            LogicType=logic,
            NextMisID0=child,
            NextMisID1=branch,
            ScriptID=script,
            LimitID=key,
            BonusID=key,
            AutoAccept=1,
            AutoComit=0,
            AutoAcceptTrigerType=1,
            EventTriggerID=event,
            IsCanAbandon=0,
            LogicID0=key * 10,
            LogicID1=-1,
            LogicID2=-1,
        )

    missions = [
        mission(1, -1, 2),
        mission(2, 3302, 3),
        mission(3, 3302, 4, client=1, logic=14, event=3, branch=5),
        mission(4, 3302, 6),
        mission(5, 47, 6),
        mission(6, -1),
        mission(20, 3302, 99),
    ]
    for locale in ("CN", "EN"):
        directory = root / "UpdateResPackage" / "ResData" / locale / "Table"
        directory.mkdir(parents=True)
        changed = [dict(row) for row in missions]
        if conflict and locale == "EN":
            changed[2]["ScriptID"] = 47
        write_table(directory, "MisBase", changed)
        write_table(
            directory,
            "MisDictionary",
            [
                dict(
                    Id=row["Id"],
                    AceptNpcSceneID=-1,
                    ComitNpcSceneID=200 if row["Id"] == 4 else -1,
                    TarNpcSceneID0=201 if row["Id"] == 2 else -1,
                    TarNpcSceneID1=-1,
                    TarNpcSceneID2=-1,
                )
                for row in missions
            ],
        )
        write_table(
            directory, "SceneClass", [dict(Id=200, Type=2, CopySceneID=100), dict(Id=201, Type=2, CopySceneID=101)]
        )
        write_table(
            directory,
            "CopyScene",
            [dict(Id=100, ScriptID=3302), dict(Id=101, ScriptID=47), dict(Id=102, ScriptID=3302)],
        )


def test_connected_components_and_boundaries(tmp_path):
    mount(tmp_path)
    result = review_script_groups(
        tmp_path, pending={2: {"reason": "script_or_secondary_action"}, 4: {"reason": "trigger"}}
    )
    groups = [g for g in result["groups"] if g["script_id"] == 3302]
    assert [g["mission_ids"] for g in groups] == [[2, 3, 4], [20]]
    group = groups[0]
    assert group["entries"] == [
        {"source": 1, "target": 2, "branch": "NextMisID0", "source_client": False, "target_client": False}
    ]
    assert [(e["source"], e["target"]) for e in group["exits"]] == [(3, 5), (4, 6)]
    assert group["steps"]["3"]["client"] is True
    assert group["steps"]["2"]["roles"] == ["entry"]
    assert group["steps"]["3"]["roles"] == ["exit"]
    assert group["boundary_missions"]["1"]["script_id"] == -1
    assert group["boundary_missions"]["5"]["script_id"] == 47
    assert result["summary"]["copy_referenced_missions"] == 2
    assert group["steps"]["3"]["event_trigger_id"] == 3
    assert group["steps"]["4"]["copy_references"][0]["same_script"] is True
    assert group["steps"]["2"]["copy_references"][0]["same_script"] is False
    assert 102 in result["copies_by_script"]["3302"]
    assert 102 not in [c["copy_id"] for s in group["steps"].values() for c in s["copy_references"]]
    assert group["pending_reasons"] == {"script_or_secondary_action": 1, "trigger": 1}
    assert groups[1]["exits"][0]["target_client"] is None
    assert result["summary"]["scripted_missions"] == 5


def test_locale_disagreement_blocks_report(tmp_path):
    mount(tmp_path, conflict=True)
    with pytest.raises(ValueError):
        review_script_groups(tmp_path)
