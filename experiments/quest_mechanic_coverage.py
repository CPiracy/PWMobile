"""Compare live quest turn-ins with isolated level and trade trials for the balancer."""

import argparse
import json
from collections import Counter
from pathlib import Path

from quest_batch_report import read_package
from quest_reward_replay import receipt_profile_ids

from pwm.config.base import read_json_profile
from pwm.config.mission_levels import raw_level


def world_ids(package, receipts):
    """Match full-price receipts to the post-load set, preserving repeated deliveries.

    Args:
        package: Audited quest package.
        receipts: Fixed-price replay for the package.

    Returns:
        Unique mission IDs appearing in the live history.

    Raises:
        ValueError: A price override, missing receipt or stale active set is present.
    """
    delivered = [step["mission_id"] for history in receipts["histories"] for step in history["steps"]]
    if (
        receipts["mode"] != "fixed_receipts"
        or not receipts["verified_full"]
        or receipts["receipts"] != len(delivered)
        or receipts["loaded"] != len(package.active)
        or set(delivered) != package.active
    ):
        raise ValueError("World receipts do not cover the loaded package")
    return set(delivered)


def pending_steps(package, runs):
    """Match steps to pending objectives and their current prices.

    Args:
        package: Post-load package and authored payouts.
        runs: Fully completed rotations or milestone chains.

    Yields:
        Evidence, authored goal and whether this is the last step of its run.

    Raises:
        ValueError: A step was repeated, promoted or repriced, or the run failed.
    """
    seen = set()
    for run in runs:
        steps = run["steps"]
        if run["status"] != "completed" or not run["restarted"] or not steps:
            raise ValueError("Incomplete isolated run")
        for index, step in enumerate(steps, start=1):
            key = step["mission_id"]
            if key not in package.remaining or key in seen:
                raise ValueError(f"Trial identity is not a unique pending goal: {key}")
            seen.add(key)
            goal = package.goals[key]
            pay = package.plan.payouts[goal.pay]
            if (step["silver"], step["experience"]) != (pay.silver, pay.experience):
                raise ValueError(f"Trial price changed for mission {key}")
            yield step, goal, index == len(steps)


def level_ids(package, report):
    """Collect successful claims tested above and below their actual threshold.

    Args:
        package: Current post-load package.
        report: Isolated level chains and their negative controls.

    Returns:
        Unique pending IDs with early and repeated claim refusals.

    Raises:
        ValueError: The replay is partial or refers to different milestones.
    """
    chains = report["chains"]
    if (
        report["scope"] != "isolated_level_mechanics"
        or report["blocked_runs"]
        or report["remaining_world_missions"] != len(package.remaining)
        or not all(c["before_parent_refused"] and c["control_parent_is_synthetic"] for c in chains)
    ):
        raise ValueError("Incomplete isolated level trials")
    found = set()
    for step, goal, _ in pending_steps(package, chains):
        if not (
            goal.kind == "reach_level"
            and step["experience"] == 0
            and step["level"] == step["raw_level"] == raw_level(goal.stage, goal.level)
            and step["early_refused"]
            and step["repeat_refused"]
        ):
            raise ValueError(f"Invalid milestone evidence for {step['mission_id']}")
        found.add(step["mission_id"])
    if sorted(report["verified_ids"]) != sorted(found):
        raise ValueError("Inconsistent milestone identities")
    return found


def trade_ids(package, report):
    """Count carried tokens and their final merchant reports once per mission.

    Args:
        package: Current post-load package.
        report: Merchant trials with their own starts and arrival acknowledgements.

    Returns:
        Unique pending IDs proven in completed rotations.

    Raises:
        ValueError: A rotation is incomplete or disagrees with authored goals.
    """
    if report["scope"] != "synthetic_trade_runtime_replay" or report["blocked_roots"]:
        raise ValueError("Incomplete isolated trade trials")
    for run in report["variants"]:
        if not run["daily_repeat_refused"] or run["completed_steps"] != [s["mission_id"] for s in run["steps"]]:
            raise ValueError("Invalid daily rotation evidence")
    found = set()
    for step, goal, last in pending_steps(package, report["variants"]):
        if goal.kind != ("speak" if last else "exchange") or not step["departed"] or not step["arrival_acknowledged"]:
            raise ValueError(f"Invalid trade step for {step['mission_id']}")
        found.add(step["mission_id"])
    if not report["summary"]["verified_steps"] == len(found) == report["summary"]["persisted_steps"]:
        raise ValueError("Inconsistent trade counts")
    return found


def coverage(package, receipts, levels, trades):
    """Partition identities for planning without promoting test-only evidence.

    Args:
        package: Saved post-load audit and goal inventory.
        receipts: Full world receipt replay.
        levels: Claims against artificial entry points and XP.
        trades: Rotations using authored stops and simulated acknowledgements.

    Returns:
        Stable identity lists and per-goal counts for the three evidence classes.

    Raises:
        ValueError: The evidence conflicts with the package or overlaps.
    """
    world = world_ids(package, receipts)
    milestones = level_ids(package, levels)
    exchange = trade_ids(package, trades)
    if milestones & exchange:
        raise ValueError("An isolated goal is reported by two trials")
    isolated = milestones | exchange
    outside = package.remaining - isolated
    counts = {
        name: Counter(package.goals[k].kind for k in keys)
        for name, keys in (("world", world), ("isolated", isolated), ("outside_these_runs", outside))
    }
    kinds = sorted({goal.kind for goal in package.goals.values()})
    return dict(
        total=len(package.goals),
        pending=len(package.remaining),
        world=sorted(world),
        isolated=dict(levels=sorted(milestones), trade=sorted(exchange)),
        outside_these_runs=sorted(outside),
        by_goal={kind: {name: count[kind] for name, count in counts.items()} for kind in kinds},
    )


def main():
    """Write a numeric evidence inventory for one saved package to standard output."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Audited post-load package")
    parser.add_argument("--receipts", type=Path, required=True, help="Fixed-price quest reward replay")
    parser.add_argument("--levels", type=Path, required=True, help="Isolated level trial report")
    parser.add_argument("--trade", type=Path, required=True, help="Isolated merchant circuit report")
    args = parser.parse_args()
    try:
        receipts = read_json_profile(args.receipts)
        if receipts["profile_sha256"] != receipt_profile_ids(args.package):
            raise ValueError("Replayed prices or rules differ from the saved profile")
        result = coverage(
            read_package(args.package), receipts, read_json_profile(args.levels), read_json_profile(args.trade)
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
