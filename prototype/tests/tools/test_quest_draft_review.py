"""Compile held quest rules and objective facts into a non-launchable review document."""

import tomllib

import pytest
from compile_quest_balance import BalancePlan
from quest_batch_report import Package
from quest_draft_review import objective_facts, write_review

from pwm.config.mission_rules import read_mission_rules


def test_emit_only_confirmed_dialogue_groups():
    """Withhold mail and unverified contactless shapes from the offline draft."""
    assert objective_facts({"letter": {"reason": "mailbox_delivery"}}) is None
    assert objective_facts({"letter": {"reason": None, "source": "quest_dialogue", "completion_group": 19}}) == (
        "letters",
        {"source": "quest_dialogue", "completion_group": 19},
    )


@pytest.fixture
def bundle():
    """Provide one active rule, a fixed bonus, a fallback, and a pending level fact."""
    plan = BalancePlan.model_validate(
        {
            "payouts": {"basic": {"experience": 1, "silver": 2}, "rank": {"experience": 0, "silver": 4}},
            "goals": [
                {"kind": "speak", "pay": "basic", "ids": [10, 11]},
                {"kind": "wait", "pay": "basic", "ids": [12], "seconds": 6},
                {"kind": "reach_level", "pay": "rank", "ids": [13], "stage": 1, "level": 9},
            ],
            "offers": {"10": {"open_at_npc": True}},
        }
    )
    goals = {key: group for group in plan.goals for key in group.ids}
    pending = {
        key: {"goal": goals[key].kind, "reason": "pending_parent", "offer": offer}
        for key, offer in [(11, {"open_at_npc": True}), (12, {"event_id": 88}), (13, None)]
    }
    package = Package(plan, goals, {10}, {10}, set(pending), pending)
    report = {
        "selected": 4,
        "missions": [
            {
                "mission_id": key,
                "references": {"limit_id": key + 1, "logic_id": key + 2, "bonus_id": None if key == 12 else key},
            }
            for key in goals
        ],
        "reference_summary": {"ambiguous_limit_ids": [], "reused_bonus_ids": []},
    }
    evidence = {
        key: {
            "mission_id": key,
            "entry": {"parents": [key - 1], "kind": "direct"},
            "objective": {"kind": goals[key].kind, "offer": row["offer"]},
            "checks": [{"stage": "dependency", "result": "blocked", "reason": "pending_parent"}],
        }
        for key, row in pending.items()
    }
    evidence[13]["objective"]["level"] = {"level": 9, "stage": 1, "source": "CN+EN", "reason": None}
    return report, package, evidence


def test_review_drafts_reserve_all_rewards_and_refuse_runtime_loading(bundle, tmp_path):
    """Check both payout paths and keep an unresolved fact separate from executable rules.

    Args:
        bundle: Priced author choices, sources and pending candidates.
        tmp_path: Isolated destination.
    """
    report, package, evidence = bundle
    before = package.plan.model_dump()
    evidence[12]["entry"]["actions"] = [
        {"step": 3, "known_area_action": False},
        {"step": 7, "known_area_action": True, "logic_ids": [70], "slots": [{"radius": 3, "seconds": 0}]},
    ]
    path = tmp_path / "review.toml"
    write_review(path, report, package, evidence)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["mode"] == "review_only" and "rules" not in data and "offers" not in data
    assert set(data["drafts"]) == {"11", "12"}
    assert data["drafts"]["11"]["rule"]["bonus_id"] == 11
    assert data["drafts"]["11"]["reward"]["silver"] == 2
    assert data["areas"] == {"12": {"steps": [{"step": 7, "logic_ids": [70], "radii": [3], "seconds": [0]}]}}
    step = data["drafts"]["12"]
    assert step["rule"]["action"] == {"countdown_seconds": 6}
    assert step["rule"]["fallback_reward"] == step["reward"]
    assert step["parents"] == [11] and step["reason"] == "pending_parent"
    assert data["levels"]["13"] == {"stage": 1, "level": 9, "source": "CN+EN"}
    with pytest.raises(ValueError):
        read_mission_rules(path)
    with pytest.raises(FileExistsError):
        write_review(path, report, package, evidence)
    assert package.plan.model_dump() == before and package.active == {10}
    other = tmp_path / "repeat.toml"
    write_review(other, report, package, dict(reversed(evidence.items())))
    assert path.read_bytes() == other.read_bytes()


@pytest.mark.parametrize("problem", ["audit", "missing", "offer", "goal", "references"])
def test_inconsistent_review_never_creates_a_partial_file(bundle, tmp_path, problem):
    """Reject mixed snapshots and invalid proposed rules before publishing a review.

    Args:
        bundle: Priced author choices, sources and pending candidates.
        tmp_path: Isolated destination.
        problem: Evidence or reference to invalidate.
    """
    report, package, evidence = bundle
    if problem == "audit":
        package.remaining.remove(12)
    elif problem == "missing":
        evidence.pop(11)
    elif problem == "offer":
        evidence[11]["objective"]["offer"] = {"event_id": 7}
    elif problem == "goal":
        package.pending[11]["goal"] = "wait"
    else:
        report["missions"][1]["references"]["limit_id"] = None
    path = tmp_path / "review.toml"
    with pytest.raises(ValueError):
        write_review(path, report, package, evidence)
    assert not path.exists()
