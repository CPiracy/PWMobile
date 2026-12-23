"""Guard portal selection before running the full encounter compiler."""

import pytest
from compile_authored_mission_rules import bind_rule
from compile_quest_balance import Goal, Offer, offer_action
from compile_quest_batches import infer_offer
from quest_batch_routes import Admissions, resolve_routes


@pytest.fixture
def arrival():
    """Provide one explicit, manually entered portal with no secondary action."""
    return dict(
        AutoAccept="0",
        AutoAcceptTrigerType="1",
        AutoComit="1",
        ScriptID="-1",
        EventTriggerID="-1",
        LogicID1="-1",
        LogicID2="-1",
    )


@pytest.mark.parametrize("with_action", [False, True])
def test_compile_confirmed_portal(arrival, with_action):
    """Carry the selected step and the derived scene into an arrival objective."""
    source = 2 if with_action else 3
    catalog = {1: (False, {"NextMisID0": source}, (3, 3)), 3: (False, {}, (3, 7))}
    settings = {"portal_entry": True}
    if with_action:
        catalog[2] = (True, {"NextMisID0": 3}, (3, 14))
        settings["area_action"] = True
    route = resolve_routes(
        catalog,
        {3: arrival},
        Admissions(conditions={"3": settings}),
        {1},
        steps={2: {"LogicID1": "21", "LogicID2": "22"}},
    )[3]
    assert not route.blocked and route.parents == (1,)
    assert route.fields == settings | ({"client_steps": [2]} if with_action else {})
    goal = Goal(ids=[3], pay="journey", kind="change_scene")
    offer = infer_offer(goal, (3, 7), arrival, independent=False, conditions=route.fields | {"arrival_scene": 90})
    assert offer_action(goal, offer) == {"arrival_scene": 90}
    template = route.fields | {"action": offer_action(goal, offer)}
    assert bind_rule(template, 1, 1)["portal_entry"]


@pytest.mark.parametrize(
    "field", ["ScriptID", "EventTriggerID", "LogicID1", "LogicID2", "AutoAccept", "AutoComit", "AutoAcceptTrigerType"]
)
def test_portal_refuses_implicit_costs(arrival, field):
    """Reject extra actions, automatic assignments and unreviewed triggers."""
    goal = Goal(ids=[3], pay="journey", kind="change_scene")
    with pytest.raises(ValueError, match="unverified_portal"):
        infer_offer(
            goal,
            (3, 7),
            arrival | {field: "7"},
            independent=False,
            conditions={"portal_entry": True, "arrival_scene": 90},
        )


@pytest.mark.parametrize(
    "fields",
    [
        {"client_steps": [2]},
        {"area_action": True},
        {"area_action": True, "client_steps": [1, 2]},
        {"prerequisite_id": 44},
    ],
)
def test_portal_does_not_skip_actions(fields):
    """Require one checked action per client route and retain the original parent."""
    goal = Goal(ids=[3], pay="journey", kind="change_scene")
    with pytest.raises(ValueError, match="portal"):
        offer_action(goal, Offer(portal_entry=True, arrival_scene=90, **fields))


def test_portal_does_not_reinterpret_client_dialogue(arrival):
    """Preserve the distinction between an area request and a client conversation."""
    catalog = {1: (False, {"NextMisID0": 2}, (3, 3)), 2: (True, {"NextMisID0": 3}, (3, 3)), 3: (False, {}, (3, 7))}
    policy = Admissions(conditions={"3": {"area_action": True, "portal_entry": True}})
    with pytest.raises(ValueError, match="portal"):
        resolve_routes(catalog, {3: arrival}, policy, {1})
