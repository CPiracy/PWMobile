"""Check the binding between a workshop grant, the mounted actor and a real upgrade."""

from types import SimpleNamespace

import pytest
from compile_quest_balance import Goal, offer_action
from compile_quest_batches import infer_offer, workshop_offer
from quest_batch_routes import Route

from pwm.config.mission_rules import Rule
from pwm.config.mission_workshop import workshop_contact


@pytest.fixture
def lesson():
    """Create one mounted workshop transition with two profession rewards."""
    row = {
        "AutoAccept": "0",
        "AutoComit": "0",
        "AutoAcceptTrigerType": "0",
        "ScriptID": "45",
        "EventTriggerID": "20",
        "LogicID1": "-1",
        "LogicID2": "-1",
        "AceptIsFly": "0",
        "ComitIsFly": "0",
        "TarPosIsFly0": "0",
        "AceptNpcDataID": "-1",
        "ComitNpcDataID": "-1",
        "TarNpcDataID0": "-1",
        "TarNpcSceneID0": "-1",
    }
    for prefix in ("Acept", "Comit"):
        row[prefix + "NpcSceneID"] = "27"
        row.update({prefix + "Pos" + axis: v for axis, v in zip("XYZ", ("5", "6", "7"), strict=True)})
    row.update({f"TarPos{axis}0": "-1" for axis in "XYZ"})
    step = row | {
        "ScriptID": "-1",
        "EventTriggerID": "-1",
        "TarNpcDataID0": "45",
        "TarNpcSceneID0": "27",
        "TarPosX0": "5",
        "TarPosY0": "6",
        "TarPosZ0": "7",
    }
    route = Route("client_steps", (18,), {"client_steps": [19]})
    goal = Goal(kind="refine_gear", pay="local", ids=[20])
    previous = SimpleNamespace(profession_items={"0": 77, "2": 78}, items=((81, 1),))
    workshop = SimpleNamespace(
        material_id=81, eligible_item_ids=(77, 78), npc_data_id=45, material_quantity=1, ladder=()
    )
    return goal, route, previous, workshop, {19: step, 20: row}


def test_bind_workshop_to_the_unique_npc_and_reward(lesson):
    """Compile the real rank objective and use the same mounted trainer for both contacts.

    Args:
        lesson: Numeric sample linked to the preceding equipment reward.
    """
    goal, route, previous, workshop, rows = lesson
    fields = workshop_offer(20, goal, route, rows[20], {18: previous}, workshop)
    offer = infer_offer(goal, (2, 12), rows[20], independent=False, conditions=fields)
    action = offer_action(goal, offer)
    assert action == {"refine_gear": {"level": 1, "item_ids": [77, 78]}}
    rule = Rule.model_validate(
        {
            "mission_id": 20,
            "limit_id": 20,
            "logic_id": 20,
            "action": action,
            **offer.model_dump(exclude_defaults=True, exclude={"refine_gear"}),
        }
    )
    catalog = {19: (True, {"NextMisID0": 20}, (2, 13)), 20: (False, {}, (2, 12))}
    mapped = workshop_contact(20, rule, catalog, rows, rows, rows)
    assert mapped["AceptNpcDataID"] == mapped["ComitNpcDataID"] == "45"
    assert rows[20]["AceptNpcDataID"] == "-1"
    for field, value in (
        ("EventTriggerID", "44"),
        ("TarPosZ0", "9"),
        ("TarNpcDataID0", "-1"),
        ("AutoComit", "1"),
        ("TarPosIsFly0", "1"),
        ("LogicID1", "8"),
    ):
        bad = rows | {19: rows[19] | {field: value}}
        with pytest.raises(ValueError, match="workshop"):
            workshop_contact(20, rule, catalog, bad, bad, bad)


@pytest.mark.parametrize(
    "conflict", ["event", "missing_weapon", "wrong_material", "unavailable_rank", "missing_parent", "missing_shop"]
)
def test_require_supported_equipment_before_approval(lesson, conflict):
    """Reject an offer whose required equipment or upgrade cannot be earned.

    Args:
        lesson: Working local workshop and mounted offer.
        conflict: One incompatible term of the lesson.
    """
    goal, route, previous, workshop, rows = lesson
    missions = {18: previous}
    if conflict == "missing_weapon":
        previous.profession_items = {"0": 101}
    elif conflict == "event":
        rows[20]["EventTriggerID"] = "90"
    elif conflict == "wrong_material":
        previous.items = ((44, 1),)
    elif conflict == "unavailable_rank":
        goal.level = 3
    elif conflict == "missing_parent":
        missions.clear()
    else:
        workshop = None
    with pytest.raises(ValueError, match="workshop"):
        workshop_offer(20, goal, route, rows[20], missions, workshop)


def test_city_workshop_uses_the_mounted_giver_without_a_synthetic_step(lesson):
    """Use a rank increase at a local trainer after the preceding material quest.

    Args:
        lesson: First-rank equipment and mounted contact sample.
    """
    goal, _, previous, workshop, rows = lesson
    route = Route("direct", (18,))
    row = rows[20] | {"ScriptID": "-1", "EventTriggerID": "-1", "AceptNpcDataID": "51", "ComitNpcDataID": "51"}
    fields = workshop_offer(20, goal, route, row, {18: previous}, workshop)
    assert set(fields) == {"refine_gear"}
    offer = infer_offer(goal, (2, 13), row, independent=False, conditions=fields)
    action = offer_action(goal, offer)
    assert action == {"refine_gear": {"level": 1, "item_ids": [77, 78]}}
    rule = Rule.model_validate({"mission_id": 20, "limit_id": 20, "logic_id": 20, "action": action})
    catalog = {18: (False, {"NextMisID0": 20}, (2, 6)), 20: (False, {}, (2, 13))}
    assert workshop_contact(20, rule, catalog, {20: row}, {20: row}, {20: row}) == row
    for field, value in (
        ("EventTriggerID", "99"),
        ("ScriptID", "21"),
        ("ComitNpcDataID", "60"),
        ("TarNpcDataID0", "44"),
        ("ComitPosX", "80"),
        ("AutoAccept", "1"),
    ):
        bad = {20: row | {field: value}}
        with pytest.raises(ValueError, match="workshop"):
            workshop_contact(20, rule, catalog, bad, bad, bad)
