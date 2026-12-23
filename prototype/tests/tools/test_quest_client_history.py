"""Verify inherited client-step admission against ordered server observations."""

import json
from dataclasses import replace

import pytest
from compile_client_gate import receipt_contract
from quest_client_history import history_report

from pwm.game.global_missions import parse_missions

PARENT, STEP, CHILD = 101, 102, 103


@pytest.fixture(params=["pickup", "area"])
def route(request):
    """Provide one manual receipt handoff with an explicit parent gate."""
    prior = {
        "scene_class": 11,
        "mission_id": PARENT,
        "npc": {"data_id": 602, "position": [1, 2, 3], "radius": 1},
        "action": {"complete_on_accept": True},
        "access": {"min_level": 2, "professions": [0, 1]},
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
        events = [dict(event="game_mission_area_confirmed", target_index=index) for index in range(2)]
    else:
        child["action"] = {"speak": True}
        child["pickup_prerequisite"] = {
            "pickup_mission_id": STEP,
            "scene_class": 11,
            "targets": [
                {
                    "count": 2,
                    "objects": [
                        point | {"object_id": index, "local_action_id": 20} for index, point in enumerate(points, 1)
                    ],
                }
            ],
        }
        events = [
            dict(event="game_mission_pickup_completed", target_index=0, object_id=index, local_action_id=20)
            for index in (1, 2)
        ]
    missions = parse_missions([prior, child])
    plan = {
        "receipt": receipt_contract(missions[CHILD], missions[PARENT]),
        "server_access": {"min_level": 1, "professions": [0, 1, 2]},
        "server_witnesses": 2,
    }
    report = {"summary": {"combined_candidates": 1}, "missions": {str(CHILD): {"plan": plan}}}
    history = [
        dict(event="game_role_created", role_id=5, profession=1),
        dict(event="game_role_selected", role_id=5, profession=1, level=4),
        dict(event="game_mission_accepted", role_id=5, mission_id=PARENT),
        dict(event="game_mission_turned_in", role_id=5, mission_id=PARENT),
        *(event | {"role_id": 5, "mission_id": STEP} for event in events),
        dict(event="game_mission_accepted", role_id=5, mission_id=CHILD),
        dict(event="game_mission_turned_in", role_id=5, mission_id=CHILD),
    ]
    return missions, report, history


def trace(path, rows):
    """Write a synthetic ordered observation stream."""
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def test_inherited_conditions_and_ordered_distinct_receipts(tmp_path, route):
    """Confirm parent-gated roles across separate independent databases."""
    missions, report, rows = route
    other = [row | {"time": "another scenario"} for row in rows]
    result = history_report(report, missions, [trace(tmp_path / "a.log", rows), trace(tmp_path / "b.log", other)])
    mission = result["missions"][CHILD]
    assert mission["inherited"]
    assert mission["expected_receipts"] == 2
    assert mission["accepted"] == mission["turned_in"] == 2
    assert mission["projection_conflicts"] == []
    assert {(row["scenario"], row["role_id"]) for row in mission["histories"]} == {(1, 5), (2, 5)}
    assert all(row["receipts"] == 2 for row in mission["histories"])


def test_higher_level_projection_is_separate_from_observed_receipts(tmp_path, route):
    """Do not treat a historical acceptance as proof of a later level requirement."""
    missions, report, rows = route
    report["missions"][str(CHILD)]["plan"]["server_access"] = {"min_level": 80}
    result = history_report(report, missions, [trace(tmp_path / "level.log", rows)])
    mission = result["missions"][CHILD]
    assert not mission["inherited"]
    assert mission["accepted"] == mission["turned_in"] == 1
    assert mission["projection_conflicts"] == ["min_level"]
    assert mission["histories"][0]["level"] == 4


@pytest.mark.parametrize(
    "change",
    [
        "wrong_index",
        "wrong_identity",
        "wrong_object",
        "duplicate",
        "partial",
        "early_receipt",
        "late_receipt",
        "foreign",
        "reused_role",
        "missing_parent_accept",
        "unfinished_parent",
        "parent_gate_conflict",
    ],
)
def test_reject_incomplete_or_substituted_receipt_histories(tmp_path, route, change):
    """No client operation can substitute an unrelated receipt or parent history."""
    missions, report, rows = route
    if change == "wrong_index":
        rows[4]["target_index"] = 9
    elif change == "wrong_identity":
        if "object_id" in rows[4]:
            rows[4]["local_action_id"] = 21
        else:
            rows[4]["object_id"] = 50
    elif change == "wrong_object":
        rows[4]["object_id"] = 99
    elif change == "duplicate":
        rows[5] = rows[4]
    elif change == "partial":
        rows.pop(5)
    elif change == "early_receipt":
        rows[3], rows[4] = rows[4], rows[3]
    elif change == "late_receipt":
        rows.insert(-1, rows[4])
    elif change == "foreign":
        rows[4]["role_id"] = 7
    elif change == "reused_role":
        rows.insert(5, dict(event="game_role_created", role_id=5, profession=1))
    elif change == "missing_parent_accept":
        rows.pop(2)
    elif change == "unfinished_parent":
        rows[3]["event"] = "game_mission_completed"
    elif change == "parent_gate_conflict":
        rows[1]["level"] = 1
    with pytest.raises(ValueError):
        history_report(report, missions, [trace(tmp_path / "bad.log", rows)])


def test_refuse_stale_profile_and_duplicate_trace(tmp_path, route):
    """Bind the plan to current operation definitions and independent logs."""
    missions, report, rows = route
    log = trace(tmp_path / "a.log", rows)
    duplicate = trace(tmp_path / "copy.log", rows)
    with pytest.raises(ValueError, match="Duplicate"):
        history_report(report, missions, [log, duplicate])
    current = missions[CHILD]
    if current.area_prerequisite:
        area = current.area_prerequisite
        current = replace(current, area_prerequisite=replace(area, scene_class=12))
    else:
        pickup = current.pickup_prerequisite
        current = replace(current, pickup_prerequisite=replace(pickup, scene_class=12))
    with pytest.raises(ValueError, match="operation differs"):
        history_report(report, missions | {CHILD: current}, [log])


def test_conflict_at_receipt_can_precede_a_matching_acceptance(tmp_path, route):
    """Late progression never retroactively proves lower-level client actions."""
    missions, report, rows = route
    report["missions"][str(CHILD)]["plan"]["server_access"] = {"min_level": 80}
    rows.insert(-2, dict(event="game_level_advanced", role_id=5, level=80))
    observed = history_report(report, missions, [trace(tmp_path / "later.log", rows)])
    history = observed["missions"][CHILD]["histories"][0]
    assert history["level"] == 80
    assert history["receipt_levels"] == [4]
    assert history["parent_accept_level"] == 4
    assert history["projection_conflicts"] == ["min_level"]


def test_a_broader_parent_profession_gate_does_not_prove_the_source(tmp_path, route):
    """Report a projection mismatch without pretending the role inherited it."""
    missions, report, rows = route
    report["missions"][str(CHILD)]["plan"]["server_access"] = {"min_level": 1, "professions": [0]}
    observed = history_report(report, missions, [trace(tmp_path / "broader.log", rows)])
    mission = observed["missions"][CHILD]
    assert not mission["inherited"]
    assert mission["projection_conflicts"] == ["professions"]


def test_receipts_without_child_acceptance_are_not_admission_evidence(tmp_path, route):
    """A legitimate unaccepted local operation provides no witnessed server admission."""
    missions, report, rows = route
    observed = history_report(report, missions, [trace(tmp_path / "unfinished.log", rows[:-2])])
    mission = observed["missions"][CHILD]
    assert observed["summary"]["unobserved"] == [CHILD]
    assert mission["accepted"] == 0
    assert mission["receipt_only_histories"] == 1
    assert mission["receipt_only_events"] == 2
