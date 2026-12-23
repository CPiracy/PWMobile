"""Separate evidence for repeatable test setups and accepted world missions."""

from types import SimpleNamespace

import pytest
from quest_mechanic_coverage import coverage


def evidence():
    """Build one delivered quest, two isolated runs and an unresolved goal.

    Returns:
        The audited identities and three independent replay reports.
    """
    package = SimpleNamespace(
        active={11},
        remaining={22, 33, 44, 55},
        goals={
            k: SimpleNamespace(kind=kind, stage=0, level=15, pay="one")
            for k, kind in [(11, "speak"), (22, "reach_level"), (33, "exchange"), (44, "speak"), (55, "exchange")]
        },
        plan=SimpleNamespace(payouts={"one": SimpleNamespace(experience=0, silver=5)}),
    )
    receipts = dict(
        mode="fixed_receipts",
        verified_full=True,
        receipts=2,
        loaded=1,
        histories=[dict(steps=[dict(mission_id=11)] * 2)],
    )
    step = dict(mission_id=22, level=15, raw_level=15, silver=5, experience=0, early_refused=True, repeat_refused=True)
    levels = dict(
        scope="isolated_level_mechanics",
        remaining_world_missions=4,
        blocked_runs=[],
        verified_ids=[22],
        chains=[
            dict(
                status="completed",
                restarted=True,
                before_parent_refused=True,
                control_parent_is_synthetic=True,
                steps=[step],
            )
        ],
    )
    trial = dict(
        status="completed",
        restarted=True,
        daily_repeat_refused=True,
        completed_steps=[33, 44],
        steps=[dict(mission_id=k, silver=5, experience=0, departed=True, arrival_acknowledged=True) for k in (33, 44)],
    )
    trades = dict(
        scope="synthetic_trade_runtime_replay",
        blocked_roots=[],
        variants=[trial],
        summary=dict(verified_steps=2, persisted_steps=2),
    )
    return package, receipts, levels, trades


def test_repeated_delivery_and_isolated_mechanics_do_not_raise_playable_count():
    """Only loaded mission identities with TCP evidence contribute to the world."""
    result = coverage(*evidence())
    assert result["total"] == 5
    assert result["world"] == [11]
    assert result["isolated"] == {"levels": [22], "trade": [33, 44]}
    assert result["pending"] == 4
    assert result["outside_these_runs"] == [55]
    assert result["by_goal"]["speak"] == dict(world=1, isolated=1, outside_these_runs=0)


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "reprice",
        "unloaded",
        "partial",
        "duplicate",
        "changed_level",
        "surplus_xp",
        "changed_method",
        "live_as_trial",
        "mismatched_kind",
        "failed_repeat",
        "stale_price",
        "stale_world",
    ],
)
def test_conflicting_reports_fail_closed(case):
    """Reject stale, partial or overlapping histories before producing any counts.

    Args:
        case: Evidence inconsistency introduced into a complete run.
    """
    package, receipts, levels, trades = evidence()
    trial = trades["variants"][0]
    level = levels["chains"][0]["steps"][0]
    match case:
        case "missing":
            receipts["histories"].clear()
        case "reprice":
            receipts["mode"] = "proposal"
        case "unloaded":
            receipts["histories"][0]["steps"][0]["mission_id"] = 44
        case "partial":
            trades["blocked_roots"].append(33)
        case "duplicate":
            levels["chains"] *= 2
        case "changed_level":
            level["raw_level"] = 17
        case "surplus_xp":
            level["experience"] = 12
        case "changed_method":
            trades["scope"] = "world"
        case "live_as_trial":
            trial["steps"][1]["mission_id"] = trial["completed_steps"][1] = 11
        case "mismatched_kind":
            package.goals[33].kind = "fish"
        case "failed_repeat":
            level["repeat_refused"] = False
        case "stale_price":
            trial["steps"][0]["silver"] += 1
        case "stale_world":
            levels["remaining_world_missions"] += 1
    with pytest.raises(ValueError):
        coverage(package, receipts, levels, trades)
