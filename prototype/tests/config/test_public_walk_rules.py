"""Check mounted public movement rules before admission to the playable graph."""

import json

import pytest
from compile_quest_balance import Goal, offer_action
from compile_quest_batches import infer_offer
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.world import game_options
from pwm.game.global_missions import parse_missions


@pytest.mark.parametrize(
    "problem",
    [None, "implicit", "recipient", "partial", "object", "event", "script", "abroad", "fly", "trigger", "empty"],
)
def test_public_walk_requires_manual_mounted_contact(world, tmp_path, problem):
    """Bind the same exact movement shape in the generator and runtime loader.

    Args:
        world: Synthetic mounted two-city world.
        tmp_path: Isolated catalog and profile.
        problem: Optional disagreement with the supported contact shape.
    """
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    world.game_scene["require_ground_contact"] = True
    add_synthetic_continuation(tmp_path, 831, 7900, 980111, 980112, 5, 2.5, target_npc_id=-1)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
        header.append("AutoAcceptTrigerType")
        for row in rows:
            row.append("1")
        child = next(row for row in rows if row[0] == "7900")
        for field, value in (("MisType", "2"), ("AutoComit", "1")):
            child[header.index(field)] = value
        if problem == "trigger":
            child[header.index("AutoAcceptTrigerType")] = "7"
        if problem in {"event", "script"}:
            child[header.index("EventTriggerID" if problem == "event" else "ScriptID")] = "432"
        fields = dict(zip(header, child))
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
        fields.update(zip(header, child))
        location.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
    goal = Goal(ids=[7900], kind="reach", pay="local", radius=0.4)
    if problem and problem != "implicit":
        with pytest.raises(ValueError):
            infer_offer(goal, (2, 5), fields, independent=False)
    else:
        offer = infer_offer(goal, (2, 5), fields, independent=False)
        assert offer.turn_in_on_public_move
        assert offer_action(goal, offer) == {"reach": {"point": "target", "radius": 0.4, "requires_interaction": False}}
        with pytest.raises(ValueError):
            infer_offer(goal, (2, 5), fields, independent=True)
    rule = dict(
        mission_id=7900,
        limit_id=980111,
        logic_id=980112,
        turn_in_on_public_move=problem != "implicit",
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
    assert quest.turn_in_npc is None
    assert quest.action.radius == 0.4
    assert quest.action.position[0] == 0.75
    assert quest.turn_in_on_public_move
    assert not quest.turn_in_on_move and not quest.complete_on_accept
