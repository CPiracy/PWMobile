"""Compile manually accepted report-only dialogue with existing receipt semantics."""

import json
import sys

import pytest
import tomlkit
from compile_quest_batches import main as compile_batches
from inspect_missing_missions import main as inspect
from test_mission_dialogues import set_field
from test_profession_starts import world as world
from test_quest_batch_world import batch_world as batch_world
from test_report_only_dialogue_batch import MISSION, PARENT, report_sources

from pwm.config.mission_rules import read_mission_rules


def manual_sources(batch_world, *, problem=None, min_level=1):
    report_sources(batch_world)
    _, output = batch_world
    for table in output.parent.rglob("MisBase_JD.txt"):
        set_field(table, MISSION, "AutoAccept", 0)
        if problem == "scheduled_supported_type":
            set_field(table, MISSION, "MisType", 2)
        dictionary = table.with_name("MisDictionary_JD.txt")
        rows = [line.split("\t") for line in dictionary.read_text().splitlines()]
        header, *data = rows
        row = next(item for item in data if item[0] == str(MISSION))
        for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
            row[header.index("Acept" + field)] = row[header.index("Comit" + field)]
        npc = int(row[header.index("AceptNpcDataID")])
        if problem == "giver_missing":
            row[header.index("AceptNpcDataID")] = "-1"
        dictionary.write_text("\n".join("\t".join(item) for item in rows) + "\n")
        dialogue = (
            f"Id\tGroupID\tSpeakerType\tSpeakerID\n1001\t501\t0\t{npc}\n1002\t502\t0\t{npc}\n1003\t503\t0\t{npc}\n"
        )
        if problem == "giver_group":
            dialogue += "1004\t501\t0\t999999\n"
        table.with_name("MisDialog_JD.txt").write_text(dialogue)
        client = {
            "Id": 799,
            "DataID": npc,
            "FlyDataID": npc,
            "SceneID": row[header.index("AceptNpcSceneID")],
            **{f"Pos{axis}": row[header.index(f"AceptPos{axis}")] for axis in "XYZ"},
            "FlyStat": 0,
            "CreateMisId": -1,
            "CreateMisState": -1,
            "RemoveMisId": -1,
            "RemoveMisState": -1,
            "FellowDistance": -1,
            "FellowDir": -1,
            "QiYuTargetID": -1,
            "CreatType": 0,
            "NoCutOut": 0,
            "ForbidSceneType0": -1,
            "ForbidSceneType1": -1,
            "ForbidSceneType2": -1,
            "MinCreateDate": "20240229-04:00:00" if problem in ("scheduled", "scheduled_supported_type") else -1,
            "MaxCreateDate": -1,
        }
        table.with_name("ClientNpc_JD.txt").write_text(
            "\t".join(client) + "\n" + "\t".join(map(str, client.values())) + "\n"
        )
    if problem != "missing_access":
        balance = output.parent / "balance.toml"
        with balance.open("a") as stream:
            stream.write(f"\n[access.{MISSION}]\nmin_level={min_level}\nany_of=[{PARENT}]\n")


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "not_approved",
        "different_family",
        "missing_access",
        "giver_missing",
        "giver_group",
        "scheduled",
        "scheduled_supported_type",
        "high_level",
    ],
)
def test_manually_accepted_report_only_requires_verified_contact_and_access(batch_world, monkeypatch, capsys, problem):
    argv, output = batch_world
    manual_sources(batch_world, problem=problem, min_level=59 if problem == "high_level" else 1)
    inspect([*argv[:3], str(output.parent / "base.toml"), "--references"])
    (output.parent / "baseline.json").write_text(capsys.readouterr().out)
    (output.parent / "roots.toml").write_text(
        "report_only_dialogues=true\n"
        if problem == "not_approved"
        else "manual_report_types=[2]\n"
        if problem == "different_family"
        else "manual_report_types=[2, 12]\n"
    )
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    result = json.loads((output / "batch.json").read_text())
    if problem:
        assert MISSION not in result["added"]
        pending = result["pending"][str(MISSION)]
        if problem == "high_level":
            assert pending["offer"]["report_only_dialogue"]
            assert pending["reason"] in ("unverified_progression", "unreachable_access_level")
        else:
            assert pending["offer"] is None
        return
    assert MISSION in result["added"], result["pending"].get(str(MISSION))
    rule = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}[MISSION]
    assert rule.report_only_dialogue and rule.action.speak
    assert not rule.automatic_from and rule.access == {"min_level": 1, "any_of": [PARENT]}
    profile = output / "world.toml"
    profile.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    capsys.readouterr()
    inspect([*argv[:2], "--profile", str(profile), "--references"])
    assert MISSION not in {row["mission_id"] for row in json.loads(capsys.readouterr().out)["missions"]}
    rules_path = output / "rules.toml"
    original_rules = rules_path.read_text()
    document = tomlkit.parse(original_rules)
    del next(rule for rule in document["rules"] if rule["mission_id"] == MISSION)["access"]
    rules_path.write_text(tomlkit.dumps(document))
    with pytest.raises(SystemExit):
        inspect([*argv[:2], "--profile", str(profile), "--references"])
    rules_path.write_text(original_rules)
    for table in output.parent.rglob("ClientNpc_JD.txt"):
        set_field(table, 799, "MinCreateDate", "20240229-04:00:00")
    with pytest.raises(SystemExit):
        inspect([*argv[:2], "--profile", str(profile), "--references"])
    for table in output.parent.rglob("ClientNpc_JD.txt"):
        set_field(table, 799, "MinCreateDate", "-1")
    for table in output.parent.rglob("MisDialog_JD.txt"):
        with table.open("a") as stream:
            stream.write("1009\t501\t0\t999999\n")
    with pytest.raises(SystemExit):
        inspect([*argv[:2], "--profile", str(profile), "--references"])
