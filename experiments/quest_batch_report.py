"""Compare authored quest packages and their saved post-load coverage."""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from compile_quest_balance import BalancePlan, Goal

from pwm.config.base import read_json_profile, read_profile_document


@dataclass(frozen=True)
class Package:
    """Retain author decisions separately from post-load and batch evidence."""

    plan: BalancePlan
    goals: dict[int, Goal]
    selected: set[int]
    active: set[int]
    remaining: set[int]
    pending: dict[int, dict]


def read_package(directory):
    """Index a saved quest package and check its reported identity sets.

    Args:
        directory: Directory containing balance.toml, batch.json and audit.json.

    Returns:
        Validated author decisions and independent sets of loaded and pending missions.

    Raises:
        ValueError: A package reports inconsistent coverage or duplicate mission IDs.
    """
    plan = BalancePlan.model_validate(read_profile_document(directory / "balance.toml"))
    batch = read_json_profile(directory / "batch.json")
    audit = read_json_profile(directory / "audit.json")
    goals = {}
    for goal in plan.goals:
        if goal.pay not in plan.payouts:
            raise ValueError(f"Unknown payout: {goal.pay}")
        for key in goal.ids:
            if key in goals:
                raise ValueError(f"Duplicate goal for mission {key}")
            goals[key] = goal
    selected = set(map(int, plan.offers))
    remaining = {row["mission_id"] for row in audit["missions"]}
    active = (selected - remaining) | set(audit["configured_without_offer"])
    if (
        len(remaining) != len(audit["missions"])
        or active & remaining
        or active | remaining != goals.keys()
        or len(selected) != audit["planned_offers"]
        or len(remaining) != audit["remaining_missing"]
        or len(active) != audit["newly_configured"]
        or len(goals) != audit["baseline_missing"]
        or selected & remaining != set(audit["offered_but_missing"])
        or active - selected != set(audit["configured_without_offer"])
    ):
        raise ValueError(f"Inconsistent audit coverage in {directory}")
    pending = {int(key): row for key, row in batch["pending"].items()}
    if (
        len(pending) != len(batch["pending"])
        or len(pending) != batch["remaining"]
        or selected & pending.keys()
        or selected | pending.keys() != goals.keys()
        or batch["previous"] + len(batch["added"]) != len(selected)
        or set(batch["added"]) - selected
    ):
        raise ValueError(f"Inconsistent batch coverage in {directory}")
    return Package(plan, goals, selected, active, remaining, pending)


def summarize(package):
    """Report package coverage without interpreting configured IDs as playable.

    Args:
        package: Saved author, batch and post-load evidence.

    Returns:
        Independent counts and explicit discrepancies between the evidence sources.
    """
    return {
        "selected": len(package.selected),
        "active": len(package.active),
        "remaining": len(package.remaining),
        "batch_remaining": len(package.pending),
        "offered_but_missing": sorted(package.selected & package.remaining),
        "configured_without_offer": sorted(package.active - package.selected),
        "audit_only_pending": sorted(package.remaining - package.pending.keys()),
        "batch_only_pending": sorted(package.pending.keys() - package.remaining),
    }


def active_fields(package, key):
    """Normalize an active offer and its authored payout independently.

    Args:
        package: Package containing the explicit offer.
        key: Active mission ID with an authored offer.

    Returns:
        Comparable rule fields and nominal reward fields, without group selectors.
    """
    goal = package.goals[key]
    rule = {
        f"{section}.{name}": value
        for section, fields in (
            ("goal", goal.model_dump(exclude={"ids", "pay"}, exclude_defaults=True)),
            ("offer", package.plan.offers[str(key)].model_dump(exclude_defaults=True)),
            ("access", package.plan.access.get(str(key), {})),
        )
        for name, value in fields.items()
    }
    reward = package.plan.payouts[goal.pay].model_dump(exclude_none=True)
    return rule, reward


def examples(groups):
    """Summarize groups with up to five stable example IDs per name.

    Args:
        groups: Mission IDs grouped by a reason or changed field.

    Returns:
        Counts and sorted representative IDs for every group.
    """
    return {name: {"count": len(ids), "examples": sorted(ids)[:5]} for name, ids in sorted(groups.items())}


def mechanics(package, kind):
    """Count one objective per mission and preserve distinct refusal causes.

    Args:
        package: Package containing the objective and refusal data.
        kind: Authored goal family.

    Returns:
        Coverage for this family and separate immediate and prerequisite refusals.
    """
    ids = {key for key, goal in package.goals.items() if goal.kind == kind}
    remaining = ids & package.remaining
    reasons, blocked = defaultdict(list), defaultdict(list)
    for key in remaining & package.pending.keys():
        row = package.pending[key]
        if row.get("reason") is not None:
            reasons[row["reason"]].append(key)
        if row["dependency"].get("blocked") is not None:
            blocked[row["dependency"]["blocked"]].append(key)
    return {
        "selected": len(ids & package.selected),
        "active": len(ids & package.active),
        "remaining": len(remaining),
        "reason": examples(reasons),
        "blocked": examples(blocked),
        "without_batch_diagnostic": sorted(remaining - package.pending.keys()),
    }


def compare_packages(baseline, current):
    """Compare two saved packages using their actual post-load configuration sets.

    Args:
        baseline: Previous package directory.
        current: New package directory.

    Returns:
        Deterministic coverage, authored changes and mechanic-specific refusal summaries.
    """
    old, new = read_package(baseline), read_package(current)
    shared = old.active & new.active
    comparable = shared & old.selected & new.selected
    changed_rules, changed_rewards = [], []
    rule_keys, reward_keys = defaultdict(list), defaultdict(list)
    for key in sorted(comparable):
        old_rule, old_reward = active_fields(old, key)
        new_rule, new_reward = active_fields(new, key)
        for before, after, ids, fields in (
            (old_rule, new_rule, changed_rules, rule_keys),
            (old_reward, new_reward, changed_rewards, reward_keys),
        ):
            if before != after:
                ids.append(key)
                for name in before.keys() | after.keys():
                    if before.get(name) != after.get(name):
                        fields[name].append(key)
    return {
        "scope": "post_load_configuration_and_authored_rules",
        "baseline": summarize(old),
        "current": summarize(new),
        "active": {
            "added": sorted(new.active - old.active),
            "lost": sorted(old.active - new.active),
            "changed_rules": changed_rules,
            "changed_rewards": changed_rewards,
            "without_comparable_authored_rules": sorted(shared - comparable),
        },
        "changed_keys": {"rules": examples(rule_keys), "rewards": examples(reward_keys)},
        "mechanics": {
            kind: {"baseline": mechanics(old, kind), "current": mechanics(new, kind)}
            for kind in sorted({goal.kind for goal in (*old.goals.values(), *new.goals.values())})
        },
    }


def main():
    """Print a package comparison as JSON without modifying either package."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="Previous quest package directory")
    parser.add_argument("--current", type=Path, required=True, help="New quest package directory")
    args = parser.parse_args()
    try:
        result = compare_packages(args.baseline, args.current)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
