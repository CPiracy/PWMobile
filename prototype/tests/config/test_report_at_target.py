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
