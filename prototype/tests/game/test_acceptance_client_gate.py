"""Check client admission plans against current receipt identities."""

from dataclasses import replace

import pytest
from acceptance_client_gate import changed_operation, replay_client_plan, replay_client_review
from compile_client_gate import client_review, receipt_contract, reviewed_profile, verified_receipts

from pwm.config.mission_rules import Rule
from pwm.game.global_missions import parse_missions

PARENT, STEP, CHILD = 7621, 7622, 7623


@pytest.fixture(params=["area", "pickup"])
def route(request):
    """Provide a manual handoff and two mandatory current receipt contacts."""
    prior = {
        "scene_class": 11,
        "mission_id": PARENT,
        "npc": {"data_id": 602, "position": [1, 2, 3], "radius": 1},
        "action": {"complete_on_accept": True},
    }
    child = {
        "scene_class": 11,
        "mission_id": CHILD,
        "npc": {"data_id": 603, "position": [3, 2, 3], "radius": 1},
        "action": {"arrival_scene": 185},
        "silver": 11,
    }
    points = [{"position": [index, 2, 3], "radius": 1, "seconds": 2} for index in (2, 5)]
    if request.param == "area":
        child["area_prerequisite"] = {"area_mission_id": STEP, "scene_class": 11, "areas": points}
        subtype = 14
    else:
        child.pop("action")
        child["action"] = {"speak": True}
        child["pickup_prerequisite"] = {
            "pickup_mission_id": STEP,
            "scene_class": 11,
            "targets": [
                {"count": 2, "objects": [point | {"object_id": index} for index, point in enumerate(points, 1)]}
            ],
        }
        subtype = 9
    graph = {
        PARENT: (False, {"NextMisID0": STEP}, (2, 5)),
        STEP: (True, {"NextMisID0": CHILD}, (2, subtype)),
        CHILD: (False, {}, (2, 5)),
    }
    return parse_missions([prior, child]), graph


def test_replay_combined_receipts_and_conditions(route):
    """Check independent source boundaries, ownership, changes and saved distinct receipts."""
    missions, graph = route
    contract = verified_receipts(missions, graph)[CHILD]
    plan = {
        "receipt": contract,
        "server_access": {"min_level": 5, "professions": [0, 2], "all_of": [5], "excluded": [6]},
    }
    result = replay_client_plan(plan, missions[CHILD], missions[PARENT])
    assert result == {
        "missing_receipts": 1,
        "foreign_receipts": 1,
        "missing_role": 1,
        "wrong_step": 1,
        "wrong_definition": 1,
        "partial_receipts": 1,
        "duplicate_receipts": 1,
        "changed_operation": 1,
        "unfinished_parent": 1,
        "source_admitted": 3,
        "all_of": 3,
        "excluded": 3,
        "min_level": 1,
        "professions": 1,
        "persisted_admitted": 1,
        "duplicate_admission": 1,
    }


@pytest.mark.parametrize("change", ["wrong_parent", "wrong_type", "server_step", "extra_incoming", "automatic"])
def test_verify_only_unique_current_source_receipts(route, change):
    """Keep ambiguous, changed or deferred client actions out of the combined admission."""
    missions, graph = route
    if change == "wrong_parent":
        graph[PARENT] = (False, {}, (2, 5))
    elif change == "wrong_type":
        graph[STEP] = (True, {"NextMisID0": CHILD}, (2, 21))
    elif change == "server_step":
        graph[STEP] = (False, {"NextMisID0": CHILD}, graph[STEP][2])
    elif change == "extra_incoming":
        graph[5] = (False, {"NextMisID0": CHILD}, (2, 5))
    elif change == "automatic":
        missions[PARENT] = replace(missions[PARENT], auto_accept_next=CHILD)
    assert not verified_receipts(missions, graph)


def test_refuse_stale_receipt_plan_after_profile_change(route):
    """Fingerprint the operation and owner, in addition to the local step ID."""
    missions, graph = route
    mission, parent = missions[CHILD], missions[PARENT]
    contract = verified_receipts(missions, graph)[CHILD]
    plan = {"receipt": contract, "server_access": {"min_level": 5}}
    assert reviewed_profile(plan, mission, parent).access.min_level == 5
    for changed in (changed_operation(mission), replace(mission, mission_id=CHILD + 1)):
        with pytest.raises(ValueError, match="operation differs"):
            reviewed_profile(plan, changed, parent)
    assert receipt_contract(mission, replace(parent, mission_id=PARENT - 1)) is None


def test_review_does_not_remove_other_barriers(route):
    """Only a complete source decomposition creates a two-component candidate."""
    missions, graph = route
    contracts = verified_receipts(missions, graph)
    record = {
        "blocked": ["client_required"],
        "receipt_access": {"min_level": 1},
        "relation": "same_parents",
        "manual": True,
        "limit_id": CHILD,
        "local": [],
        "receipt_tests": 1,
    }
    common = dict(limit_id=CHILD, logic_id=1, mission_id=CHILD, client_steps=[STEP])
    source = (
        Rule(**common, action={"arrival_scene": 185}, area_action=True, portal_entry=True)
        if contracts[CHILD]["kind"] == "area"
        else Rule(**common, action={"speak": True}, pickup_counts="cdn")
    )
    rules = {CHILD: source}
    review = client_review({CHILD}, {CHILD: record}, missions, contracts, rules)
    assert review["summary"]["combined_candidates"] == 1
    assert review["missions"][CHILD]["plan"]["receipt"] == contracts[CHILD]
    assert replay_client_review(review, missions)["source_witnesses"] == 1
    for field in ("requested", "server_witnesses"):
        stale = review | {"summary": review["summary"] | {field: 2}}
        with pytest.raises(ValueError, match="count"):
            replay_client_review(stale, missions)
    missing = ["client_required", "unverified_source_receipt_rule"]
    changed_rule = source.model_copy(update={"client_steps": [STEP + 1]})
    fallback = source.model_copy(update={"area_action": False, "pickup_counts": [2]})
    for invalid in ({}, {CHILD: changed_rule}, {CHILD: fallback}):
        assert (
            client_review({CHILD}, {CHILD: record}, missions, contracts, invalid)["missions"][CHILD]["blocked"]
            == missing
        )
    for blocked in (["Camp", "client_required"], ["client_required", "client_exclusion"]):
        review = client_review({CHILD}, {CHILD: record | {"blocked": blocked}}, missions, contracts, rules)
        assert review["missions"][CHILD]["blocked"] == sorted(blocked)
