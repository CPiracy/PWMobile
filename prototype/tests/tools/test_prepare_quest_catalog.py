"""Test one source-checked inventory across different stages of quest production."""

import os
from pathlib import Path

import pytest
from compile_quest_access import admission_report
from compile_quest_balance import BalancePlan
from prepare_quest_catalog import build_index, prepare
from quest_batch_report import Package


@pytest.fixture
def scenario():
    """Model a released rule, a priced draft, and a distinct unresolved branch."""
    plan = BalancePlan.model_validate(
        {
            "goals": [{"kind": "speak", "ids": [10, 20, 30], "pay": "talk"}],
            "payouts": {"talk": {"experience": 7, "silver": 11}},
            "offers": {"10": {}},
            "access": {"10": {"min_level": 1}},
        }
    )
    pending = {
        20: {"reason": "pending_parent", "offer": {}},
        30: {"reason": "trigger", "offer": None},
    }
    package = Package(plan, dict.fromkeys((10, 20, 30), plan.goals[0]), {10}, {10}, {20, 30}, pending)
    gates = {
        10: {"access": {"min_level": 1}, "blocked": []},
        20: {"access": {"min_level": 3, "all_of": [30]}, "blocked": []},
        30: {"blocked": ["client_required"]},
    }
    return package, gates, {"mode": "review_only", "drafts": {"20": {}}, "speakers": {"20": {}, "30": {}}}


def test_overlapping_drafts_and_evidence_count_once(scenario):
    """Report one price and one primary stage per identity, without awarding anything."""
    index = build_index(*scenario)
    assert index["mode"] == "review_only"
    assert index["summary"]["stages"] == {"loaded": 1, "draft": 1, "unbound": 1}
    assert index["summary"]["review_toml_ids"] == 2
    assert index["summary"]["goals"]["speak"] == index["summary"]["stages"]
    assert index["missions"][10]["enabled_access"]
    assert not index["missions"][20]["enabled_access"]
    assert index["missions"][20]["facts"] == ["drafts", "speakers"]
    assert index["missions"][20]["reason"] == "pending_parent"
    assert index["missions"][30]["admission_blocks"] == ["client_required"]
    assert index["missions"][30]["nominal"] == {"experience": 7, "silver": 11}
    assert index["missions"][30]["stage"] == "unbound"


def test_staged_access_does_not_authorize_an_unloaded_mission(scenario):
    """Keep operator selections distinct from gates installed in runtime rules."""
    package, gates, review = scenario
    package.plan.access["20"] = gates[20]["access"]
    result = build_index(package, gates, review)
    assert not result["missions"][20]["enabled_access"]
    assert result["missions"][20]["declared_access"]
    assert result["summary"]["declared_access"] == 2
    assert result["summary"]["enabled_access"] == 1


@pytest.mark.parametrize("steps", [[20, 30], [20, 10], [20, 20], [30, 20], []])
def test_trade_scope_covers_each_linked_step(scenario, steps):
    """Count each verified trade step, including nonroot contacts, without inflating drafts."""
    _, _, review = scenario
    review.pop("speakers")
    review["trades"] = {
        "20": {"root_mission_id": 20, "pending_steps": steps, "steps": [{"mission_id": k} for k in steps]}
    }
    if steps != [20, 30]:
        with pytest.raises(ValueError):
            build_index(*scenario)
        return
    data = build_index(*scenario)
    assert data["missions"][30]["facts"] == ["trades"]
    assert data["missions"][20]["facts"] == ["drafts", "trades"]
    assert data["summary"]["review_toml_ids"] == 2


def test_loaded_trade_root_does_not_hide_held_descendants(scenario):
    """Include exactly the pending steps even after a root has become playable."""
    _, _, review = scenario
    review["trades"] = {
        "10": {"root_mission_id": 10, "pending_steps": [30], "steps": [{"mission_id": 10}, {"mission_id": 30}]}
    }
    data = build_index(*scenario)
    assert data["missions"][10]["facts"] == []
    assert data["missions"][30]["facts"] == ["speakers", "trades"]


def test_published_admissions_are_replayable(scenario):
    """Keep the original database witness contract across both export paths."""
    package, gates, _ = scenario
    gates[10]["tests"] = 1
    gates[20]["tests"] = 3
    report = admission_report(gates, package.plan.access)
    assert report["missions"] == gates
    assert report["summary"]["selected"] == [10]
    assert report["summary"]["synthetic_checks"] == 4
    assert report["summary"]["translated"] == 2
    assert report["summary"]["held"] == 1
    assert report["summary"]["blocked"] == {"client_required": 1}


@pytest.mark.parametrize(
    "mismatch", ["unpriced_gate", "missing_gate", "changed_gate", "draft", "live_as_fact", "active", "wrong_mode"]
)
def test_rejects_source_or_coverage_drift(scenario, mismatch):
    """Do not combine a previous review with a newly compiled catalog."""
    package, gates, review = scenario
    match mismatch:
        case "unpriced_gate":
            gates[50] = gates[10]
        case "missing_gate":
            del gates[20]
        case "changed_gate":
            gates[10]["access"]["min_level"] = 2
        case "draft":
            review["drafts"] = {"30": {}}
        case "live_as_fact":
            review["speakers"]["10"] = {}
        case "active":
            package.active.add(20)
        case "wrong_mode":
            review["mode"] = "run"
    with pytest.raises(ValueError):
        build_index(package, gates, review)
    assert package.plan.payouts["talk"].silver == 11


@pytest.mark.parametrize("failure", ["cdn", "duplicate", "compile"])
def test_never_publishes_partial_reviews(tmp_path, failure):
    """Keep inputs and previous exports intact when any compilation stage fails."""
    root = tmp_path / "mount"
    root.mkdir()
    original = root / "data"
    original.write_text("unchanged")
    output = root / "new" if failure == "cdn" else tmp_path / "review"
    if failure == "duplicate":
        output.mkdir()
        (output / "data").write_text("first")

    def fail(directory: Path):
        """Write an intermediate stage and fail the whole run."""
        (directory / "data").write_text("incomplete")
        raise ValueError("unresolved")

    with pytest.raises(ValueError):
        prepare(root, output, fail)
    assert original.read_text() == "unchanged"
    assert list(root.iterdir()) == [original]
    if failure == "duplicate":
        assert (output / "data").read_text() == "first"
    else:
        assert list(tmp_path.iterdir()) == [root]


def test_finalizes_all_outputs_at_once(tmp_path):
    """Publish a complete artifact group only after every step has returned."""
    output = tmp_path / "out"

    def write(directory):
        """Create an independent evidence file before the result appears."""
        assert not output.exists()
        (directory / "evidence.json").write_text("{}")
        return {"count": 3}

    assert prepare(tmp_path / "source", output, write) == {"count": 3}
    assert (output / "evidence.json").read_text() == "{}"


def test_published_world_keeps_relative_profile_paths(tmp_path):
    """Keep the original launch resources resolvable after publishing a generated package."""
    root = tmp_path / "mount"
    root.mkdir()
    initial = root / "rules.toml"
    initial.write_text("version = 1")
    output = tmp_path / "release"

    def write(directory):
        """Store the same relative reference that a world overlay would use."""
        package = directory / "batch"
        package.mkdir()
        (package / "ref").write_text(os.path.relpath(initial, package))

    prepare(root, output, write)
    batch = output / "batch"
    assert (batch / (batch / "ref").read_text()).resolve() == initial
