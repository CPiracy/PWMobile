"""Exercise the reviewed dialogue family through the mounted batch compiler."""

import json
import sys

import pytest
from compile_quest_batches import main as compile_batches
from inspect_missing_missions import main as inspect
from test_mission_dialogues import extend_fields, set_field
from test_profession_starts import world as world
from test_quest_batch_world import batch_world as batch_world

from pwm.config.mission_rules import read_mission_rules


@pytest.mark.parametrize("wrong_speaker", [False, True])
@pytest.mark.parametrize("mission_type", [5, 12])
def test_reviewed_dialogue_is_emitted_only_with_matching_dialogue(
    batch_world, monkeypatch, capsys, wrong_speaker, mission_type
):
    """Compile and reload a reviewed continuation through the real world loader."""
    argv, output = batch_world
    for table in output.parent.rglob("MisBase_JD.txt"):
        set_field(table, 7130, "MisType", mission_type)
        set_field(table, 854, "NextMisID0", 7130)
        extend_fields(
            table,
            {
                "RealMisId": -1,
                "AddSpeedBuff": 0,
                "IsCanAskHelp": 0,
                "IsFriendMis": 0,
                "AutoSendMailWriterName": "",
                "AutoSendMailContent": "",
                **{f"MisStateNeedMove{index}": -1 for index in range(1, 5)},
            },
        )
        dictionary = table.with_name("MisDictionary_JD.txt")
        rows = [line.split("\t") for line in dictionary.read_text().splitlines()]
        header, *data = rows
        row = next(item for item in data if item[0] == "7130")
        for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
            row[header.index("Tar" + field + "0")] = row[header.index("Comit" + field)]
        npc = int(row[header.index("ComitNpcDataID")])
        dictionary.write_text("\n".join("\t".join(item) for item in rows) + "\n")
        extend_fields(
            dictionary,
            {
                **{f"TarNpc{field}{index}": -1 for field in ("DataID", "SceneID") for index in (1, 2)},
                **{f"TarPos{axis}{index}": -1 for axis in "XYZ" for index in (1, 2)},
                "TarPosIsFly1": 0,
                "TarPosIsFly2": 0,
                "UsableItemID": -1,
                "UnhideNpcDataID": -1,
                "IsAutoPickUp": 0,
                "PrepareAutoPickupTime": 0,
                "IsAutoSearch": 0,
                "AutoBattleAfterSearch": 0,
                "SkipAcceptUI": 0,
                "SkipComitUI": 0,
                "SearchMove": 1,
                "AceptDesc": -1,
                "ComitDesc": -1,
                "OptDesc": -1,
            },
        )
        for field, group in (("AceptDesc", 501), ("ComitDesc", 502), ("OptDesc", 503)):
            set_field(dictionary, 7130, field, group)
        actors = table.with_name("NpcAttr_JD.txt")
        extend_fields(
            actors,
            {
                "NpcType": 0,
                "CombatNPC": 0,
                "IsBoss": 0,
                "ScriptID": -1,
                "SkillstrategyIndex": -1,
                "MissionNpcFlag": 0,
                "DialogID": -1,
            },
        )
        set_field(actors, npc, "DialogID", 295)
        dialogs = table.with_name("NpcDialog_JD.txt")
        columns = ["Id", *(f"MisID{i}" for i in range(1, 101))]
        row = ["295", "7130", *("-1" for _ in range(99))]
        dialogs.write_text("\t".join(columns) + "\n" + "\t".join(row) + "\n")
        recipient = npc + 1 if wrong_speaker else npc
        table.with_name("MisDialog_JD.txt").write_text(
            "Id\tGroupID\tSpeakerType\tSpeakerID\n"
            f"1001\t501\t0\t{npc}\n1002\t502\t0\t{recipient}\n1003\t503\t0\t{npc}\n"
        )
    inspect([*argv[:3], str(output.parent / "base.toml"), "--references"])
    (output.parent / "baseline.json").write_text(capsys.readouterr().out)
    (output.parent / "roots.toml").write_text("reviewed_dialogues=[7130]\n")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    report = json.loads((output / "batch.json").read_text())
    if wrong_speaker:
        assert not report["added"]
        assert report["pending"]["7130"]["reason"] == "reviewed_dialogue_lines"
        assert report["pending"]["7131"]["reason"] == "pending_parent"
        return
    assert report["added"] == [7130, 7131], report["reasons"]
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    assert rules[7130].reviewed_dialogue and rules[7130].action.speak
    assert not rules[7130].open_at_npc and not rules[7130].open_at_delivery
    capsys.readouterr()
    profile = output / "world.toml"
    profile.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    inspect([*argv[:2], "--profile", str(profile), "--references"])
    assert [row["mission_id"] for row in json.loads(capsys.readouterr().out)["missions"]] == [7132, 7133]
