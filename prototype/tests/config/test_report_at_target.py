"""Only admit an explicit manual ground report when the side job has no mounted recipient."""

import json

import pytest
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.world import game_options
from pwm.game.global_missions import parse_missions


@pytest.mark.parametrize(
    "problem",
    [None, "implicit", "recipient", "partial", "object", "event", "script", "abroad", "fly", "trigger", "empty"],
)
def test_side_report_uses_the_checked_target_area(world, tmp_path, problem):
    """Keep unknown routing fields out of the self-report policy.

    Args:
        world: Synthetic mounted two-city world.
        tmp_path: Isolated catalog and profile.
        problem: Optional conflicting contact, trigger or target.
    """
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7900, 980111, 980112, 5, 2.5, target_npc_id=-1)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
        child = next(row for row in rows if row[0] == "7900")
        child[header.index("MisType")] = "4"
        header.append("AutoAcceptTrigerType")
        for row in rows:
            row.append("1")
        if problem == "trigger":
            child[header.index("AutoAcceptTrigerType")] = "7"
        if problem in {"event", "script"}:
            child[header.index("EventTriggerID" if problem == "event" else "ScriptID")] = "432"
        path.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
        location = path.with_name("MisDictionary_JD.txt")
        header, *rows = [line.split("\t") for line in location.read_text().splitlines()]
        child = next(row for row in rows if row[0] == "7900")
        if problem != "recipient":
            for field in ("ComitNpcSceneID", "ComitNpcDataID", "ComitPosX", "ComitPosY", "ComitPosZ"):
                child[header.index(field)] = "-1"
        if problem == "empty":
            for axis in "XYZ":
                child[header.index(f"TarPos{axis}0")] = "-1"
        for conflict, field, value in (
            ("partial", "ComitPosX", "0.5"),
            ("object", "TarNpcDataID0", "39"),
            ("abroad", "TarNpcSceneID0", "18"),
            ("fly", "TarPosIsFly0", "1"),
        ):
            if problem == conflict:
                child[header.index(field)] = value
        location.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
    rule = dict(
        mission_id=7900,
        limit_id=980111,
        logic_id=980112,
        report_at_area=problem != "implicit",
        action={"reach": {"point": "target", "radius": 0.4, "requires_interaction": False}},
    )
    if problem in ("event", "script"):
        rule[f"{problem}_id"] = 432
    world.game_mission_rules = tmp_path / "report.json"
    world.game_mission_rules.write_text(json.dumps([rule]))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, settings = game_options(world)
    quest = parse_missions(settings["quest"])[7900]
    assert quest.npc.data_id == 39
    assert quest.turn_in_npc.data_id is None
    assert quest.action == quest.turn_in_npc.area
    assert quest.action.radius == 0.4
    assert quest.action.position[0] == 0.75
    assert not quest.turn_in_on_move and not quest.complete_on_accept


@pytest.mark.parametrize("problem", [None, "partial_giver", "wrong_target", "wrong_location", "different_hand_in"])
def test_inspection_requires_an_area_report_and_one_mounted_interaction(world, tmp_path, problem):
    """Keep automatic assignment separate from completing the inspection.

    Args:
        world: Two-city profile with synthetic navigable ground.
        tmp_path: Isolated catalog and rules.
        problem: Optional disagreement about the giver, search area or contact.
    """
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7900, 980111, 980112, 5, 2.5, target_npc_id=-1)
    add_synthetic_continuation(tmp_path, 7900, 7901, 980113, 980114, 3, 2.5, target_npc_id=39)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
        header.append("AutoAcceptTrigerType")
        for row in rows:
            row.append("1")
            if row[0] in ("7900", "7901"):
                row[header.index("MisType")] = "4"
            if row[0] == "7901":
                row[header.index("AutoAccept")] = "1"
        path.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
        location = path.with_name("MisDictionary_JD.txt")
        header, *rows = [line.split("\t") for line in location.read_text().splitlines()]
        search = next(row for row in rows if row[0] == "7900")
        inspection = next(row for row in rows if row[0] == "7901")
        giver = next(row for row in rows if row[0] == "831")
        for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"):
            search[header.index(f"Comit{field}")] = "-1"
            inspection[header.index(f"Acept{field}")] = "-1"
            inspection[header.index(f"Comit{field}")] = giver[header.index(f"Comit{field}")]
            inspection[header.index(f"Tar{field}0")] = inspection[header.index(f"Comit{field}")]
        if problem == "partial_giver":
            inspection[header.index("AceptPosY")] = "2.5"
        if problem == "wrong_target":
            inspection[header.index("TarNpcDataID0")] = "-1"
        if problem == "wrong_location":
            inspection[header.index("TarPosY0")] = "2.6"
        location.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
    rules = [
        dict(
            mission_id=7900,
            limit_id=980111,
            logic_id=980112,
            report_at_area=True,
            action={"reach": {"point": "target", "radius": 0.4, "requires_interaction": False}},
        ),
        dict(
            mission_id=7901,
            limit_id=980113,
            logic_id=980114,
            action={"speak": True},
            automatic_from=[{"mission_id": 7900, "column": "NextMisID0"}],
        ),
    ]
    if problem == "different_hand_in":
        rules[1]["automatic_from"][0]["mission_id"] = 831
    world.game_mission_rules = tmp_path / "follow.json"
    world.game_mission_rules.write_text(json.dumps(rules))
    if problem:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, settings = game_options(world)
    missions = parse_missions(settings["quest"])
    assert missions[7900].auto_accept_next == 7901
    inspection = missions[7901]
    assert inspection.npc is None and inspection.turn_in_npc.data_id == 39
    assert inspection.speak and not inspection.complete_on_accept and inspection.prerequisites == (7900,)
