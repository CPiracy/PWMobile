"""Verify recorded access per role and test run without trusting later progress."""

import json

import pytest
from quest_access_replay import evaluate, observations


def event(kind, key=None, *, actor=1, **values):
    """Render a minimal acceptance event with the pytest output prefix."""
    data = dict(event="game_" + kind, role_id=actor, **values)
    if key is not None:
        data["mission_id"] = key
    return "..." + json.dumps(data) + "\n"


def test_receipt_replay_orders_the_whole_trace_without_changing_normal_observations(tmp_path):
    """Keep receipts between their real neighbors and leave ordinary access checks unchanged."""
    path = tmp_path / "restart.log"
    path.write_text(
        event("mission_turned_in", 2)
        + event("mission_pickup_completed", 3, target_index=0, object_id=1)
        + event("mission_area_confirmed", 4, target_index=1)
        + event("mission_accepted", 5)
    )
    assert [row["mission_id"] for _, _, row in observations(path)] == [2, 5]
    assert [row["mission_id"] for _, _, row in observations(path, receipts=True)] == [2, 3, 4, 5]


def gate(**changes):
    """Supply a gate with two conditions and a role-specific exclusion."""
    return {"min_level": 2, "professions": [0], "any_of": [9, 10], "excluded": [8]} | changes


def test_replay_preserves_history_on_reconnect_and_keeps_each_role_separate(tmp_path):
    """Use the level at acceptance and the actual owner's committed predecessor."""
    path = tmp_path / "restart.log"
    path.write_text(
        event("role_created", profession=0)
        + event("mission_turned_in", 10)
        + event("mission_completed", 8, actor=2)
        + event("level_advanced", level=2)
        + event("role_selected", level=2, profession=0)
        + event("mission_accepted", 11)
        + event("mission_completed", 11)
        + event("mission_turned_in", 11)
        + event("role_selected", actor=2, level=1, profession=0)
        + event("mission_accepted", 11, actor=2)
        + event("level_advanced", actor=2, level=3)
        + event("mission_turned_in", 10, actor=2)
    )
    result = evaluate([path], {11: gate(), 12: gate()}, {11, 12})
    item = result["missions"][11]
    assert item["accepted"] == 2 and item["passed"] == 1 and item["confirmed"] == 1
    assert item["reasons"] == {"any_of": 1, "excluded": 1, "min_level": 1}
    assert result["violations"] == [11] and result["missing"] == [12]


def test_replay_never_carries_a_receipt_to_another_database(tmp_path):
    """Do not count a bare turn-in or a pre-existing actor as a successful proof."""
    a, b = tmp_path / "first", tmp_path / "second"
    a.write_text(event("role_created", profession=0) + event("mission_turned_in", 9) + event("mission_turned_in", 11))
    b.write_text(
        event("mission_accepted", 11) + event("role_selected", level=2, profession=0) + event("mission_accepted", 11)
    )
    report = evaluate([a, b], {11: gate()}, {11})
    assert report["missions"][11]["reasons"] == {"role": 1, "any_of": 1}
    assert report["missions"][11]["confirmed"] == 0 and report["violations"] == [11]
    with pytest.raises(ValueError, match="Duplicate"):
        evaluate([a, a], {11: gate()}, {11})


def test_only_loaded_gates_block_acceptance_and_only_after_a_matching_receipt(tmp_path):
    """Keep projected level gaps separate from active failures and missing confirmation."""
    source = tmp_path / "level"
    source.write_text(
        event("role_created", profession=0)
        + event("mission_turned_in", 9)
        + event("mission_accepted", 11)
        + event("mission_accepted", 12)
    )
    gates = {11: gate(min_level=1), 12: gate()}
    result = evaluate([source], gates, {11})
    assert result["missing"] == [11] and not result["violations"]
    source.write_text(source.read_text() + event("mission_turned_in", 11) + event("mission_turned_in", 11))
    result = evaluate([source], gates, {11})
    assert result["verified"] == [11] and result["missions"][11]["confirmed"] == 1
    assert result["missions"][12]["reasons"] == {"min_level": 1}


@pytest.mark.parametrize(
    "line",
    [
        '{"event":"game_mission_accepted",',
        event("mission_accepted", True),
        event("level_advanced", level=-1),
        event("role_selected", profession=0, level=0),
    ],
)
def test_incomplete_or_malformed_events_are_not_evidence(tmp_path, line):
    """Stop with a file location without including complete input lines."""
    source = tmp_path / "broken.log"
    source.write_text("test result\n" + line)
    with pytest.raises(ValueError, match="broken.log:2"):
        evaluate([source], {11: gate()}, {11})
