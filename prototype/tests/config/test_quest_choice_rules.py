"""Verify the explicitly approved stationary branch group in the batch compiler."""

import json
import sys

import pytest
from compile_quest_batches import main as compile_batches
from inspect_missing_missions import main as inspect
from test_profession_starts import world as world
from test_quest_batch_world import batch_world as batch_world

from pwm.config.mission_rules import read_mission_rules

CHOICE, LEFT, RIGHT = 7131, 7132, 7133
ATTRS = [f"{side}QiYuAttr{index}" for side in ("Left", "Right") for index in range(6)]


def fixture_choice(batch_world, capsys, *, problem=None):
    """Provide one local menu with two independent automatic NPC dialogues."""
    argv, output = batch_world
    data = output.parent
    profile = data / "world.toml"
    profile.write_text(profile.read_text() + "\nrequire_ground_contact=true\n")
    for table in data.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in table.read_text().splitlines()]
        header.append("NextMisID1")
        for row in rows:
            key = int(row[0])
            row.append(str(RIGHT) if key == CHOICE else "-1")
            if key == CHOICE:
                row[header.index("LogicType")] = "20"
                row[header.index("AutoComit")] = "1"
                row[header.index("AutoAcceptTrigerType")] = "2" if problem == "trigger" else "0"
            if key in (LEFT, RIGHT):
                row[header.index("AutoAccept")] = "1"
                row[header.index("NextMisID0")] = "-1"
                row[header.index("EventTriggerID")] = "-1"
                row[header.index("IsCanAbandon")] = "0"
                if problem == "child" and key == RIGHT:
                    row[header.index("AutoAccept")] = "0"
        table.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")

        menu_columns = [
            "Id",
            "OptLeftDec",
            "OptRightDec",
            *ATTRS,
            "LeftNoticeStrDisticonaryId",
            "RightNoticeStrDictionaryId",
        ]
        menu = [
            str(CHOICE),
            "first option",
            "second option",
            *("1" if problem == "attr" else "0" for _ in ATTRS),
            "-1",
            "-1",
        ]
        if problem != "missing":
            table.with_name("MisChoose_JD.txt").write_text("\t".join(menu_columns) + "\n" + "\t".join(menu) + "\n")
        table = table.with_name("MisDictionary_JD.txt")
        header, *rows = [line.split("\t") for line in table.read_text().splitlines()]
        parent = next(row for row in rows if int(row[0]) == CHOICE)
        for row in rows:
            key = int(row[0])
            if key not in (CHOICE, LEFT, RIGHT):
                continue
            for name in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
                value = parent[header.index("Comit" + name)]
                row[header.index("Comit" + name)] = value
                row[header.index("Tar" + name + "0")] = value
                row[header.index("Acept" + name)] = value if key == CHOICE else "-1"
            if problem == "contact" and key == RIGHT:
                row[header.index("ComitPosX")] = "6.25"
        table.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
    inspect([*argv[:2], "--profile", str(data / "base.toml"), "--references"])
    (data / "baseline.json").write_text(capsys.readouterr().out)
    (data / "balance.toml").write_text("""
goals = [
    {kind="speak", pay="local", ids=[7100,7130,7132,7133]},
    {kind="choose_branch", pay="local", ids=[7131]},
]
[payouts.local]
experience=2
silver=5
[offers]
7100={}
""")
    (data / "roots.toml").write_text(f"independent=[7130]\nchoices=[{CHOICE}]\n")
    return argv, output


@pytest.mark.parametrize("problem", [None, "trigger", "attr", "missing", "child", "contact", "unapproved"])
def test_choice_is_an_all_or_nothing_opt_in_group(batch_world, monkeypatch, capsys, problem):
    """Publish both alternatives together, or hold the entire menu pending."""
    argv, output = fixture_choice(batch_world, capsys, problem=problem)
    if problem == "unapproved":
        (output.parent / "roots.toml").write_text("independent=[7130]\n")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    result = json.loads((output / "batch.json").read_text())
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    if problem:
        assert result["added"] == [7130]
        assert not {CHOICE, LEFT, RIGHT}.intersection(rules)
        return
    assert result["added"] == [7130, CHOICE, LEFT, RIGHT]
    assert rules[CHOICE].action.choose_branch.left_mission_id == LEFT
    assert rules[CHOICE].action.choose_branch.right_mission_id == RIGHT
    assert rules[LEFT].choice_prerequisite == rules[RIGHT].choice_prerequisite == CHOICE
    assert rules[LEFT].automatic_from is None and rules[RIGHT].automatic_from is None
