"""Verify that letter admission requires a reviewed dialogue and an earned handoff."""

from types import SimpleNamespace

import pytest
from compile_quest_balance import Goal, Offer, offer_action
from compile_quest_batches import infer_offer
from quest_batch_routes import Admissions, resolve_routes

from pwm.config.mission_rules import MissionTables, Rule, load_continuations


@pytest.fixture
def letter_row():
    """Provide one trigger-11 objective without side effects."""
    return dict(
        AutoAccept="1",
        AutoAcceptTrigerType="11",
        AutoComit="0",
        AceptNpcDataID="-1",
        ComitNpcDataID="-1",
        LogicID0="78",
        LogicID1="-1",
        LogicID2="-1",
        ScriptID="-1",
        EventTriggerID="-1",
        LimitID="38",
        BonusID="99",
        IsCanAbandon="0",
    )


@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("problem", [None, "occupied", "private", "no_parent_npc", "unverified"])
def test_reading_starts_at_a_public_report(letter_row, linked, problem):
    """Require a single free public report before a dialogue can start."""
    catalog = {7: (False, {"NextMisID0": 8} if linked else {}, (4, 3)), 8: (False, {}, (12, 3))}
    conditions = {} if linked else {"8": {"prerequisite_id": 7}}
    row = {8: letter_row}
    route = resolve_routes(catalog, row, Admissions(conditions=conditions), {7}, letters={8})[8]
    assert not route.blocked and route.parents == (7,)
    assert route.fields["turn_in_trigger"] == 11
    assert ("automatic_from" in route.fields) == linked
    goal = Goal(kind="read_message", pay="brief", ids=[8])
    offer = infer_offer(goal, (12, 3), letter_row, independent=False, conditions=route.fields)
    action = offer_action(goal, offer)
    assert action == {"read_message": True}
    rule = Rule(limit_id=38, logic_id=78, mission_id=8, bonus_id=99, action=action, **route.fields)
    parent = {
        "mission_id": 7,
        "scene_class": 51,
        "prerequisite_id": None,
        "turn_in_npc": {"data_id": 49},
        "action": {"speak": True},
    }
    if problem == "no_parent_npc":
        parent.pop("turn_in_npc")
    if problem == "occupied":
        parent["auto_accept_next"] = 11
    scenes = {51: SimpleNamespace(supports_public_return=problem != "private", require_ground_contact=True)}
    tables = MissionTables(catalog, row, row, {}, letters=frozenset() if problem == "unverified" else frozenset({8}))
    args = (None, {(38, 8): rule}, {"99": {"experience": 1, "silver": 11}}, [parent], scenes)
    if problem:
        before = parent.copy()
        with pytest.raises(ValueError):
            load_continuations(*args, tables=tables)
        assert parent == before
    else:
        (quest,) = load_continuations(*args, tables=tables)
        assert parent["auto_accept_next"] == 8
        assert quest["npc"] is None and not quest.get("turn_in_npc")
        assert quest["action"] == action and quest["scene_class"] == 51
        assert quest["prerequisite_any_of"] == [7] and quest["silver"] == 11


@pytest.mark.parametrize("problem", ["trigger", "script", "root", "extra", "type"])
def test_letter_rejects_repurposed_trigger(letter_row, problem):
    """Keep unknown actions and triggers out of the committed profile."""
    goal = Goal(kind="read_message", pay="brief", ids=[8])
    conditions = {"turn_in_trigger": 11, "prerequisite_id": 7}
    if problem == "trigger":
        letter_row["AutoAcceptTrigerType"] = "3"
    if problem == "script":
        letter_row["ScriptID"] = "80"
    if problem == "extra":
        conditions["excluded_missions"] = [123]
    with pytest.raises(ValueError, match="letter"):
        infer_offer(
            goal,
            (3, 7) if problem == "type" else (3, 3),
            letter_row,
            independent=problem == "root",
            conditions=conditions,
        )


def test_regular_dialogue_cannot_use_a_letter_trigger():
    """Do not treat scenario admission as a blanket NPC bypass."""
    goal = Goal(kind="speak", pay="brief", ids=[8])
    with pytest.raises(ValueError, match="letter"):
        offer_action(goal, Offer(prerequisite_id=7, turn_in_trigger=11))


def test_letter_cannot_replace_mounted_parent(letter_row):
    """Refuse an authored prerequisite when an incoming source already exists."""
    catalog = {7: (False, {"NextMisID0": 8}, (4, 3)), 8: (False, {}, (12, 3))}
    policy = Admissions(conditions={"8": {"turn_in_trigger": 11, "prerequisite_id": 9}})
    with pytest.raises(ValueError):
        resolve_routes(catalog, {8: letter_row}, policy, {7, 9}, letters={8})
