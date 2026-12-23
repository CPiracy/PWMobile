"""Validate a private client objective followed by a single payable server report."""

import pytest
from compile_quest_balance import Goal, offer_action
from compile_quest_batches import infer_offer
from quest_batch_routes import Route
from quest_encounters import report_encounter
from test_quest_encounters import contacts

from pwm.config.mission_rules import Rule, authored_predecessors


@pytest.fixture
def chain():
    """Provide one linear local battle between two accountable server missions."""
    catalog = {73: (False, {"NextMisID0": 80}, (2, 5)), 80: (True, {"NextMisID0": 81}, (2, 7)), 81: (False, {}, (2, 3))}
    report = contacts(
        AutoAccept="1",
        AceptNpcSceneID="-1",
        AceptNpcDataID="-1",
        AceptPosX="-1",
        AceptPosY="-1",
        AceptPosZ="-1",
        ComitPosX="5",
        ComitPosY="8",
        ComitPosZ="2",
        TarNpcSceneID0="13",
        TarNpcDataID0="303",
        TarPosX0="5",
        TarPosY0="8",
        TarPosZ0="2",
    )
    battle = contacts(EventTriggerID="80", ComitPosX="5", ComitPosY="8", ComitPosZ="2")
    previous = contacts(ComitNpcDataID="302", ComitPosX="3", ComitPosY="8", ComitPosZ="2")
    route = Route(
        "client_steps",
        parents=(73,),
        fields={"client_steps": [80], "automatic_from": [{"mission_id": 73, "column": "NextMisID0"}]},
        blocked="client_condition",
    )
    access = {"73": {"min_level": 2, "professions": [1, 4], "any_of": [71]}}
    return catalog, {73: previous, 80: battle, 81: report}, route, access


def test_client_fight_precedes_the_only_paid_report(chain):
    """Use the verified client step for battle, leaving payout on the server ID.

    Args:
        chain: Synthetic source contacts, route and access rules.
    """
    catalog, rows, route, access = chain
    resolved = report_encounter(81, 3221, catalog, rows, route, access)
    assert resolved.blocked is None and resolved.parents == (73,)
    assert route.blocked == "client_condition"
    goal = Goal(kind="speak", pay="report", ids=[81])
    offer = infer_offer(goal, catalog[81][2], rows[81], independent=False, conditions=resolved.fields)
    assert offer.client_steps == [80] and not offer.automatic_from
    assert offer.copy_scene.professions == [1, 4] and offer.copy_scene.min_level == 2
    assert offer.copy_scene.scene_class == 52 and offer.copy_scene.defeat_targets == [3221]
    rule = Rule(
        mission_id=81,
        limit_id=8,
        logic_id=5,
        action=offer_action(goal, offer),
        client_steps=[80],
        return_point="giver",
        entry_source="scene",
        correct_contact_height="both",
    )
    assert authored_predecessors(catalog, {81: rule}, {73}) == {81: [73]}


@pytest.mark.parametrize(
    "mission,field,changed",
    [
        (73, "ComitPosY", "9"),
        (80, "TarPosIsFly0", "1"),
        (80, "EventTriggerID", "99"),
        (80, "ScriptID", "9"),
        (80, "ComitNpcDataID", "307"),
        (80, "LogicID2", "9"),
        (80, "AutoComit", "1"),
        (81, "AutoAccept", "0"),
        (81, "TarPosX0", "6"),
        (81, "ComitNpcSceneID", "14"),
        (81, "AceptNpcSceneID", "13"),
        (81, "LogicID1", "8"),
        (81, "ScriptID", "9"),
    ],
)
def test_mismatched_fight_does_not_unlock_dialogue(chain, mission, field, changed):
    """Reject stale links, extra conditions and unrelated report contacts.

    Args:
        chain: Synthetic unambiguous chain.
        mission: Which row to change.
        field: A contact, trigger or condition.
        changed: Incompatible source value.
    """
    catalog, rows, route, access = chain
    rows[mission][field] = changed
    with pytest.raises(ValueError, match="encounter"):
        report_encounter(81, 3221, catalog, rows, route, access)


def test_no_alternate_reward_or_unbound_actor(chain):
    """Do not accept a playable local step when its link or class gate is missing.

    Args:
        chain: Synthetic unambiguous chain.
    """
    catalog, rows, route, access = chain
    for change in (
        {80: (False, {"NextMisID0": 81}, (2, 7))},
        {73: (False, {"NextMisID1": 80}, (2, 5))},
        {80: (True, {"NextMisID0": 81, "NextMisID1": 90}, (2, 7))},
    ):
        with pytest.raises(ValueError, match="encounter"):
            report_encounter(81, 3221, catalog | change, rows, route, access)
    with pytest.raises(ValueError, match="encounter"):
        report_encounter(81, 3221, catalog, rows, route, {})
