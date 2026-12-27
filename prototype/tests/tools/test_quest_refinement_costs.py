"""Exercise issued equipment costs in the mounted quest ledger."""

from dataclasses import replace

import pytest
from quest_profile_balance import path_resources

from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_inventory import BagItem, BagProfile, RefinementRule
from pwm.game.global_missions import MissionProfile, MissionRefineGear


@pytest.fixture
def lesson():
    """Issue a single weapon and its first rank material before teaching a lesson.

    Returns:
        Grant, lesson, and bag with a two-unit training cost.
    """
    grant = MissionProfile(11, 454, None, None, None, 1, None, items=((2000, 2),), profession_items={"4": 62010})
    objective = MissionRefineGear((62010,), 1, grant_mission_id=454, require_inputs=True)
    job = MissionProfile(11, 1960, None, None, None, 1, None, refine_gear=objective)
    bag = BagProfile(
        4, {62010: BagItem(1, True), 2000: BagItem(20, False)}, refinement=RefinementRule(62010, 2000, 2, 1)
    )
    return grant, job, bag


def test_training_cost_uses_the_mounted_rule_before_payout(lesson):
    """Charge the configured material once and retain the assigned weapon.

    Args:
        lesson: Independent equipment grant, objective and bag.
    """
    grant, job, bag = lesson
    result = path_resources([grant, job], 4, bag, snapshot={"items": {}}, include_ledger=True)
    assert result["items"] == {62010: 1}
    assert result["ledger"][1]["event_costs"] == {2000: 2}
    assert result["ledger"][1]["costs"] == {}
    assert result["unpriced_actions"] == {}
    assert result["first_unfunded_operation"] is None
    assert result["backpack"]["minimum_peak_slots_if_retained"] == 2


@pytest.mark.parametrize("stage", [None, ACCEPTED, COMPLETED])
def test_saved_refinement_never_borrows_its_own_payout(stage, lesson):
    """Require material only before a successful improvement has been saved.

    Args:
        stage: Lesson state in the returning role.
        lesson: Independent equipment grant, objective and bag.
    """
    _, job, bag = lesson
    job = replace(job, items=((2000, 2),))
    stages = {454: TURNED_IN}
    if stage is not None:
        stages[1960] = stage
    snapshot = {"items": {62010: 1, 2000: 1}, "stages": stages}
    result = path_resources([job], 4, bag, snapshot=snapshot, include_ledger=True)
    if stage == COMPLETED:
        assert result["first_unfunded_operation"] is None
        assert "event_costs" not in result["ledger"][0]
        assert result["items"] == {2000: 2}
    else:
        assert result["first_unfunded_operation"] == {
            "mission_id": 1960,
            "kind": "item",
            "item_id": 2000,
            "need": 2,
            "available": 1,
        }
    assert result["unpriced_actions"] == {}


@pytest.mark.parametrize("changes", [{"level": 3}, {"grant_mission_id": None}, {"require_inputs": False}])
def test_unproven_rank_or_source_remains_a_manual_operation(changes, lesson):
    """Leave uncertain item choice and earlier ranks to the server evidence.

    Args:
        changes: Constraint to remove from the linked introductory objective.
        lesson: Independent equipment grant, objective and bag.
    """
    grant, job, bag = lesson
    job = replace(job, refine_gear=replace(job.refine_gear, **changes))
    result = path_resources([grant, job], 4, bag, snapshot={"items": {}})
    assert result["unpriced_actions"] == {1960: "refinement_requires_operation_evidence"}
    assert result["items"] == {62010: 1, 2000: 2}
