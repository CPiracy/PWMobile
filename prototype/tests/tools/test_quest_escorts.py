"""Prove that a private rescue requires the full route before reporting outside."""

from types import SimpleNamespace

import pytest
from compile_quest_balance import Goal, offer_action
from compile_quest_batches import infer_offer
from quest_batch_routes import Admissions, resolve_routes

from pwm.config.mission_rules import MissionTables, Rule, authored_predecessors, load_continuations


@pytest.fixture
def journey():
    """Provide one ordered route with two misleading secondary links to the report."""
    catalog = {
        41: (False, {"NextMisID0": 42, "NextMisID1": 44}, (2, 5)),
        42: (False, {"NextMisID0": 43, "NextMisID1": 44}, (2, 5)),
        43: (True, {"NextMisID0": 44}, (2, 14)),
        44: (False, {}, (2, 5)),
    }
    row = dict(
        AutoAccept="1",
        AutoAcceptTrigerType="1",
        AutoComit="0",
        LogicID0="78",
        LogicID1="-1",
        LogicID2="-1",
        ScriptID="35",
        EventTriggerID="77",
    )
    return catalog, row


def report_rule(journey):
    """Resolve the same reviewed offer as both compiler and loader."""
    catalog, row = journey
    policy = Admissions(conditions={"44": {"escort": True}})
    route = resolve_routes(catalog, {44: row}, policy, {41, 42})[44]
    assert not route.blocked and route.parents == (42,)
    goal = Goal(kind="reach", pay="errand", ids=[44], radius=0.5)
    offer = infer_offer(goal, (2, 5), row, independent=False, conditions=route.fields)
    return Rule(
        mission_id=44,
        logic_id=78,
        limit_id=8,
        bonus_id=48,
        action=offer_action(goal, offer),
        **offer.model_dump(exclude_defaults=True),
    )


def test_escort_requires_survey_instead_of_either_shortcut(journey):
    """Keep the timed action mandatory even when both preceding rows link to delivery."""
    catalog, _ = journey
    rule = report_rule(journey)
    template = Rule.model_validate(rule.model_dump(exclude={"mission_id", "bonus_id"}, exclude_defaults=True))
    assert template.mission_id is None and template.escort
    assert rule.escort and rule.action.reach.point == "target" and not rule.action.reach.requires_interaction
    assert authored_predecessors(catalog, {44: rule}, {41, 42}) == {44: [42]}
    catalog[43][1]["NextMisID1"] = 40
    with pytest.raises(ValueError):
        authored_predecessors(catalog, {44: rule}, {41, 42})


@pytest.mark.parametrize(
    "key,value",
    [
        ("AutoAccept", "0"),
        ("AutoComit", "1"),
        ("AutoAcceptTrigerType", "7"),
        ("ScriptID", "-1"),
        ("EventTriggerID", "-1"),
        ("LogicID1", "19"),
    ],
)
def test_escort_cannot_replace_other_objectives(journey, key, value):
    """Reject missing prerequisites and unhandled secondary effects."""
    journey[1][key] = value
    with pytest.raises(ValueError):
        report_rule(journey)


@pytest.mark.parametrize(
    "changes",
    [
        {"prerequisite_id": 41},
        {"client_steps": [43]},
        {"automatic_from": [{"mission_id": 42, "column": "NextMisID1"}]},
        {"turn_in_on_move": True},
        {"action": {"speak": True}},
    ],
)
def test_escort_rejects_mixed_admissions(journey, changes):
    """Refuse alternative entry points or payment on the endpoint step."""
    rule = report_rule(journey)
    with pytest.raises(ValueError):
        Rule.model_validate(rule.model_dump(exclude_defaults=True) | changes)


@pytest.mark.parametrize(
    "problem", [None, "other_copy", "wrong_action", "wrong_script", "wrong_exit", "shortcut", "missing_step"]
)
def test_loader_verifies_each_mounted_rescue(journey, problem):
    """Keep admission tied to the same walk, action, copy and public actor."""
    catalog, raw = journey
    rule = report_rule(journey)
    rule = Rule.model_validate(
        rule.model_dump(exclude_defaults=True) | {"access": {"professions": [0, 3], "all_of": [42]}}
    )
    row = raw | dict(
        LimitID="8",
        BonusID="48",
        IsCanAbandon="0",
        AceptNpcDataID="-1",
        ComitNpcDataID="62",
        ComitNpcSceneID="23",
        ComitPosX="10",
        ComitPosY="20",
        ComitPosZ="30",
        TarNpcDataID0="-1",
    )
    carry = dict(position=[2, 2, 2], radius=1, seconds=2)
    route = dict(
        parent_id=42,
        previous_id=41,
        client_mission_id=43,
        scene_class=72,
        public_scene_class=23,
        event_id=77,
        script_id=35,
        parent_position=[4, 2, 2],
        previous_position=[5, 2, 2],
        action=carry,
        endpoint=dict(logic_id=78, position=[7, 2, 2]),
        delivery=dict(scene_class=23, npc_data_id=62, position=[10, 20, 30]),
    )
    previous = dict(
        mission_id=41, scene_class=72, turn_in_on_move=True, auto_accept_next=42, action=dict(position=[5, 2, 2])
    )
    parent = dict(
        mission_id=42, scene_class=72, turn_in_on_move=True, prerequisite_id=41, action=dict(position=[4, 2, 2])
    )
    actor = SimpleNamespace(data_id=62, position=(10, 20, 30))
    ground = SimpleNamespace(on_surface=lambda point: True, supports_grounded_move=lambda a, b: True)
    scenes = {
        23: SimpleNamespace(
            ground=ground,
            supports_public_return=True,
            require_ground_contact=True,
            npcs=[actor],
            accepts_move=lambda a, b: True,
        ),
        72: SimpleNamespace(exit_to=23, arrival_only=True, require_ground_contact=True),
    }
    if problem == "other_copy":
        parent["scene_class"] = 75
    if problem == "wrong_action":
        route["client_mission_id"] = 39
    if problem == "wrong_script":
        route["script_id"] = 99
    if problem == "wrong_exit":
        scenes[72].exit_to = 79
    if problem == "shortcut":
        previous["auto_accept_next"] = 44
    sources = {} if problem == "missing_step" else {44: route}
    tables = MissionTables(catalog, {44: row}, {44: row}, {62: {"DialogRadius": "2"}}, escorts=sources)
    args = (None, {44: rule}, {"48": {"experience": 2, "silver": 11}}, [previous, parent], scenes)
    if problem:
        before = parent.copy(), previous.copy()
        with pytest.raises(ValueError):
            load_continuations(*args, tables=tables)
        assert before == (parent, previous)
    else:
        (quest,) = load_continuations(*args, tables=tables)
        assert quest["access"] == {"professions": [0, 3], "all_of": [42]}
        assert quest["action"]["position"] == [7, 2, 2]
        assert quest["area_prerequisite"] == dict(area_mission_id=43, scene_class=72, areas=[carry])
        assert quest["turn_in_npc"]["scene_class"] == 23
        assert quest["accept_in_arrival"] and quest["arrival_report"] and quest["silver"] == 11
        assert not quest.get("turn_in_on_move") and not parent.get("auto_accept_next")
