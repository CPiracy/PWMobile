"""Keep pending level trials separate from the playable progression graph."""

from types import SimpleNamespace

import pytest
from compile_quest_balance import Goal
from quest_level_batches import level_runs

from pwm.config.mission_rules import FallbackReward


def inputs(edges=((35, 21, 12), (88, 35, 18), (101, 100, 19))):
    """Build fresh numeric evidence with nonconsecutive identifiers.

    Args:
        edges: Triples of milestone, exact predecessor and target level.

    Returns:
        Package view, mounted thresholds, bonus references and prepared reward records.
    """
    sources, pending, goals, rows, reserve = {}, {}, {}, {}, {}
    for key, parent, level in edges:
        sources[key] = dict(parent=parent, raw_level=level, level=level, stage=0, reason=None)
        goals[key] = Goal(kind="reach_level", pay="test", ids=[key], stage=0, level=level)
        fields = dict(personal_level_report=True, automatic_from=[dict(mission_id=parent, column="NextMisID0")])
        pending.setdefault(parent, {"reason": "trigger", "goal": "speak", "offer": None})
        pending[key] = dict(
            reason="pending_parent",
            goal="reach_level",
            offer=fields,
            dependency=dict(source="automatic", parents=[parent], fields=fields, blocked=None, automatic_sibling=None),
        )
        rows[key] = {"BonusID": str(900 + key)}
        reserve[str(900 + key)] = {"experience": 0, "silver": 11}
    plan = SimpleNamespace(access={}, payouts={"test": FallbackReward(experience=0, silver=11)})
    package = SimpleNamespace(plan=plan, pending=pending, remaining=set(pending), goals=goals)
    return package, sources, rows, reserve


def test_builds_only_exact_dormant_chains_in_predecessor_order():
    """Follow the mounted dependency rather than numeric proximity."""
    package, sources, rows, reserve = inputs(((88, 35, 18), (35, 21, 12), (101, 100, 19)))
    chains = level_runs(package, sources, rows, reserve)
    assert [[row["mission_id"] for row in series] for series in chains] == [[35, 88], [101]]
    assert chains[0][0] == {"mission_id": 35, "parent": 21, "raw_level": 12, "silver": 11}
    assert package.pending[21]["offer"] is None and 21 in package.remaining


def test_contact_milestones_stay_in_their_own_mechanic():
    """Keep ordinary NPC reports separate from the automatic contact-free tests."""
    package, sources, rows, reserve = inputs()
    package.pending[200] = dict(
        reason="pending_parent",
        goal="reach_level",
        offer={"correct_contact_height": "both"},
        dependency={"source": "direct"},
    )
    sources[200] = dict(reason="unsupported_shape")
    assert sum(map(len, level_runs(package, sources, rows, reserve))) == 3


@pytest.mark.parametrize(
    "reason",
    [
        "stale",
        "branch",
        "gate",
        "price",
        "experience",
        "no_bonus",
        "parent",
        "live",
        "secondary",
        "raw_level",
        "level",
        "incomplete",
        "unknown",
        "indirect",
        "missing_record",
        "missing_offer",
    ],
)
def test_refuse_drift_instead_of_granting_a_partial_chain(reason):
    """Do not cut an unverified predecessor out of the replay.

    Args:
        reason: Conflict between the author package and the current data.
    """
    package, sources, rows, reserve = inputs()
    first = package.pending[35]
    if reason == "stale":
        sources[35]["reason"] = "unsupported_shape"
    elif reason == "branch":
        first["dependency"]["automatic_sibling"] = 49
    elif reason == "gate":
        package.plan.access["35"] = {"min_level": 2}
    elif reason == "price":
        reserve["935"]["silver"] = 16
    elif reason == "experience":
        package.plan.payouts["test"] = FallbackReward(experience=5, silver=11)
    elif reason == "no_bonus":
        rows[35]["BonusID"] = "-1"
    elif reason == "parent":
        sources[35]["parent"] = 201
    elif reason == "live":
        package.remaining.remove(35)
    elif reason == "secondary":
        first["offer"]["branch"] = True
    elif reason == "raw_level":
        sources[35]["raw_level"] = 45
    elif reason == "level":
        sources[35]["level"] = 11
    elif reason == "incomplete":
        del package.pending[21]
    elif reason == "indirect":
        first["dependency"]["source"] = "client_steps"
    elif reason == "missing_record":
        del rows[35]
    elif reason == "missing_offer":
        first["offer"] = None
    else:
        del sources[35]
    with pytest.raises(ValueError, match="35"):
        level_runs(package, sources, rows, reserve)


@pytest.mark.parametrize(
    "edges",
    [
        ((22, 21, 2), (23, 21, 4)),
        ((22, 21, 2), (23, 22, 2)),
        ((22, 23, 2), (23, 22, 5)),
        ((22, 21, 7), (23, 22, 4)),
    ],
)
def test_no_branch_cycle_or_non_increasing_threshold_is_a_linear_run(edges):
    """Reject ambiguous graph structure before creating the first role.

    Args:
        edges: Conflicting parent links or levels.
    """
    with pytest.raises(ValueError):
        level_runs(*inputs(edges))
