"""Require verified report-only speaker groups before ordinary automatic dialogue admission."""

import csv
import json
import struct
import sys

import pytest
from compile_quest_batches import main as compile_batches
from inspect_missing_missions import main as inspect
from test_mission_dialogues import extend_fields, set_field
from test_mission_letters import change_field
from test_mission_letters import letters as letters
from test_mission_walk_reports import grounded_letters as grounded_letters
from test_mission_walk_reports import write_rows
from test_profession_starts import world as world
from test_quest_batch_world import batch_world as batch_world

from pwm.config.mission_rules import Rule, load_continuations, read_mission_rules
from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid

MISSION, PARENT = 7130, 854


def report_sources(batch_world, *, problem=None):
    """Prepare a giverless, targetless client dialogue with an actual peaceful reporter.

    Args:
        batch_world: Isolated mounted fixture and authoring paths.
        problem: Optional conflicting catalog fact.
    """
    _, output = batch_world
    text = output.parent / "world.toml"
    text.write_text(
        text.read_text().replace(
            'ground_poles = "map.poles"', 'ground_poles = "map.poles"\nrequire_ground_contact = true'
        )
    )
    for table in output.parent.rglob("MisBase_JD.txt"):
        set_field(table, MISSION, "MisType", 12)
        set_field(table, MISSION, "AutoAccept", 1)
        set_field(table, PARENT, "NextMisID0", MISSION)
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
        row = next(item for item in data if item[0] == str(MISSION))
        for prefix, suffix in (("Acept", ""), ("Tar", "0")):
            for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
                row[header.index(prefix + field + suffix)] = "-1"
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
                "ShowPermanentEffect": 0,
                "InUnAceptList": 1,
                "AceptDesc": -1,
                "ComitDesc": -1,
                "OptDesc": -1,
            },
        )
        for field, group in (("AceptDesc", 501), ("ComitDesc", 502), ("OptDesc", 503)):
            set_field(dictionary, MISSION, field, group)
        if problem == "target":
            set_field(dictionary, MISSION, "TarNpcSceneID0", 18)
        if problem == "battle" or (problem == "condition_locale" and table.parent.parent.name == "fr"):
            set_field(dictionary, MISSION, "AutoBattleAfterSearch", 1)
        if problem == "flight":
            set_field(dictionary, MISSION, "ComitIsFly", 1)
        if problem == "bad_height":
            set_field(dictionary, MISSION, "ComitPosY", 9)
        if problem == "wrong_scene":
            set_field(dictionary, MISSION, "ComitNpcSceneID", 17)
        if problem == "script":
            set_field(table, MISSION, "ScriptID", 3302)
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
        if problem == "actor":
            set_field(actors, npc, "CombatNPC", 1)
        dialogs = table.with_name("NpcDialog_JD.txt")
        columns = ["Id", *(f"MisID{i}" for i in range(1, 101))]
        row = ["295", "-1" if problem == "membership" else str(MISSION), *("-1" for _ in range(99))]
        dialogs.write_text("\t".join(columns) + "\n" + "\t".join(row) + "\n")
        recipient = (
            npc + 1 if problem == "wrong_speaker" or (problem == "locale" and table.parent.parent.name == "fr") else npc
        )
        dialogue = "Id\tGroupID\tSpeakerType\tSpeakerID\n"
        dialogue += f"1001\t501\t1\t-1\n1002\t502\t0\t{recipient}\n1003\t503\t1\t-1\n"
        if problem == "extra_speaker":
            dialogue += f"1004\t502\t0\t{npc + 2}\n"
        if problem == "accept_speaker":
            dialogue += f"1005\t501\t0\t{npc}\n"
        table.with_name("MisDialog_JD.txt").write_text(dialogue)
        scene_type, copy_id = (2, 1) if problem == "non_public" else (1, 0)
        table.with_name("SceneClass_JD.txt").write_text(
            f"Id\tType\tCopySceneID\n17\t1\t0\n18\t{scene_type}\t{copy_id}\n"
        )


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "not_approved",
        "wrong_speaker",
        "extra_speaker",
        "accept_speaker",
        "target",
        "battle",
        "flight",
        "script",
        "actor",
        "membership",
        "bad_height",
        "wrong_scene",
        "non_public",
        "locale",
        "condition_locale",
    ],
)
def test_report_only_family_compiles_verified_speech_only(batch_world, monkeypatch, capsys, problem):
    """An explicit family approval preserves graph, dialogue and physical route checks."""
    argv, output = batch_world
    report_sources(batch_world, problem=problem)
    inspect([*argv[:3], str(output.parent / "base.toml"), "--references"])
    (output.parent / "baseline.json").write_text(capsys.readouterr().out)
    (output.parent / "roots.toml").write_text("report_only_dialogues=true\n" if problem != "not_approved" else "")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    result = json.loads((output / "batch.json").read_text())
    if problem:
        assert MISSION not in result["added"]
        pending = result["pending"][str(MISSION)]
        if problem == "bad_height":
            assert pending["offer"]["report_only_dialogue"] and "ground support" in pending["reason"]
        else:
            assert pending["offer"] is None
        return
    assert MISSION in result["added"], result["pending"].get(str(MISSION))
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    rule = rules[MISSION]
    assert rule.report_only_dialogue and rule.action.speak
    assert [edge.mission_id for edge in rule.automatic_from] == [PARENT]
    assert not rule.open_at_npc and not rule.open_at_delivery
    capsys.readouterr()
    profile = output / "world.toml"
    profile.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    inspect([*argv[:2], "--profile", str(profile), "--references"])
    assert MISSION not in {row["mission_id"] for row in json.loads(capsys.readouterr().out)["missions"]}
    for table in output.parent.rglob("MisDialog_JD.txt"):
        with table.open("a") as stream:
            stream.write("1009\t502\t0\t999999\n")
    with pytest.raises(SystemExit):
        inspect([*argv[:2], "--profile", str(profile), "--references"])


@pytest.mark.parametrize(
    "change",
    [
        {"script_id": 3302},
        {"event_id": 2},
        {"client_steps": [3]},
        {"automatic_from": [{"mission_id": 1, "column": "NextMisID1"}]},
        {"action": {"complete_on_accept": True}},
        {"open_at_delivery": True},
    ],
)
def test_report_only_rule_rejects_competing_conditions(change):
    """A report-only approval cannot attach another admission or objective mechanic."""
    values = dict(
        mission_id=2,
        limit_id=12,
        logic_id=22,
        report_only_dialogue=True,
        action={"speak": True},
        automatic_from=[{"mission_id": 1, "column": "NextMisID0"}],
    )
    with pytest.raises(ValueError):
        Rule.model_validate(values | change)


def test_report_only_batch_reuses_existing_reader_parent_endpoint(batch_world):
    """Reach the next NPC from the real report preceding a location-free reading mission."""
    from pathlib import Path

    from compile_quest_balance import Goal
    from compile_quest_batches import bind_chains
    from quest_batch_routes import Route

    from pwm.config.documents import ConfigFiles
    from pwm.config.scenario import resolve_scenario
    from pwm.config.world import game_options, parse_options
    from pwm.game.global_missions import parse_missions

    argv, output = batch_world
    report_sources(batch_world)
    files = ConfigFiles.load([Path(argv[1]), Path(argv[3])])
    _, options = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    primary, settings = game_options(options)
    scenes = {scene.class_id: scene for scene in [primary, *settings["extra_scenes"]]}
    previous = next(row for row in settings["quest"] if row["mission_id"] == PARENT)
    report = {
        "mission_id": PARENT - 1,
        "scene_class": previous["scene_class"],
        "npc": previous["npc"],
        "prerequisite_id": None,
        "action": {"complete_on_accept": True},
        "auto_accept_next": PARENT,
    }
    reader = {
        "mission_id": PARENT,
        "scene_class": previous["scene_class"],
        "npc": None,
        "prerequisite_id": PARENT - 1,
        "action": {"read_message": True},
        "can_abandon": False,
    }
    quests = [report, reader]
    fields = {"automatic_from": [{"mission_id": PARENT, "column": "NextMisID0"}], "report_only_dialogue": True}
    rule = dict(
        mission_id=MISSION,
        limit_id=MISSION + 100,
        logic_id=MISSION + 200,
        bonus_id=MISSION + 300,
        action={"speak": True},
        correct_contact_height="delivery",
        **fields,
    )
    draft = {"rules": [rule], "fixed_rewards": {str(MISSION + 300): {"experience": 2, "silver": 5}}}
    added, held = bind_chains(
        output.parent,
        {MISSION: Route("automatic", (PARENT,), fields)},
        {MISSION: Goal(kind="speak", pay="local", ids=[MISSION])},
        {MISSION: fields},
        draft,
        scenes,
        quests,
        None,
    )
    assert added == [MISSION] and not held
    parsed = parse_missions(quests)
    assert parsed[PARENT].read_message and parsed[PARENT].auto_accept_next == MISSION
    assert parsed[MISSION].speak and parsed[MISSION].npc is None and parsed[MISSION].turn_in_npc.data_id == 52


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "self_created",
        "combat",
        "effect",
        "wrong_scene",
        "wrong_parent",
        "early_removal",
        "follows",
        "duplicate",
        "missing_recipient",
    ],
)
def test_letter_report_may_include_a_verified_passive_guest(grounded_letters, problem):
    """Keep the real report actor as the only gameplay contact, even in a group conversation."""
    change_field(grounded_letters, "MisBase", "LogicType", 3, key=502)
    for key in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"):
        change_field(grounded_letters, "MisDictionary", key, 0, key=502)
    for key in ("TarNpcSceneID0", "TarNpcDataID0", "TarPosX0", "TarPosY0", "TarPosZ0"):
        change_field(grounded_letters, "MisDictionary", key, -1, key=502)
    change_field(grounded_letters, "NpcAttr", "CombatNPC", 0, key=52)
    for table in grounded_letters.rglob("NpcAttr_JD.txt"):
        with table.open(encoding="utf-8", newline="") as stream:
            actors = list(csv.DictReader(stream, delimiter="\t"))
        write_rows(table, actors + [actors[0] | {"Id": 53, "CombatNPC": int(problem == "combat")}])
        path = table.with_name("ClientNpc_JD.txt")
        with path.open(encoding="utf-8", newline="") as stream:
            placements = list(csv.DictReader(stream, delimiter="\t"))
        guest = placements[0] | {
            "Id": 703,
            "DataID": 53,
            "FlyDataID": -1,
            "CreateMisId": 601 if problem == "wrong_parent" else 502 if problem == "self_created" else 501,
            "CreateMisState": 2 if problem == "self_created" else 1,
            "RemoveMisId": 502 if problem == "early_removal" else 503,
            "RemoveMisState": 2,
            "SceneID": 7 if problem == "wrong_scene" else 6,
            "FellowDistance": 1 if problem == "follows" else -1,
        }
        write_rows(path, placements + [guest] + ([guest | {"Id": 704}] if problem == "duplicate" else []))
        path = table.with_name("MisDialog_JD.txt")
        with path.open(encoding="utf-8", newline="") as stream:
            lines = list(csv.DictReader(stream, delimiter="\t"))
        if problem == "missing_recipient":
            lines = [line for line in lines if line["Id"] != "50220"]
        write_rows(
            path,
            lines
            + [
                lines[0]
                | {
                    "Id": 50221,
                    "GroupID": 5022,
                    "SpeakerType": 0,
                    "SpeakerID": 53,
                    "EffectID": 12 if problem == "effect" else -1,
                },
                lines[0] | {"Id": 50230, "GroupID": 5023},
            ],
        )
        table.with_name("SceneClass_JD.txt").write_text("Id\tType\tCopySceneID\n6\t1\t0\n")
    floor = struct.pack("<IBBHH", 0, 1, 0, 1000, 600)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 30.0, 30.0, 0.0, 60, 60) + floor * 3600)
    parent = {"mission_id": 501, "scene_class": 6, "npc": None, "action": {"read_message": True}}
    scene = Scene(6, (10, 10, 10), ground=ground, require_ground_contact=True)
    rule = Rule(
        mission_id=502,
        limit_id=502,
        logic_id=5020,
        automatic_from=[{"mission_id": 501, "column": "NextMisID0"}],
        report_only_dialogue=True,
        action={"speak": True},
    )
    args = (grounded_letters, {502: rule}, {"501": {"experience": 1, "silver": 1}}, [parent], {6: scene})
    if problem not in (None, "self_created"):
        with pytest.raises(ValueError):
            load_continuations(*args)
        return
    [mission] = load_continuations(*args)
    assert parent["auto_accept_next"] == 502 and mission["prerequisite_any_of"] == [501]
    assert mission["npc"] is None and mission["turn_in_npc"]["data_id"] == 52
    assert mission["action"] == {"speak": True}
