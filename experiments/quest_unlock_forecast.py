"""Estimate structural quest unlocks from saved action and admission evidence."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from pwm.config.mission_catalog import positive_closure, read_mission_links
from quest_batch_report import read_package

DEPENDENCY_REASONS = {"pending_parent", "pending_automatic", "nonlinear_dependency", "cyclic_dependency"}


def combined_repairs(groups, project):
    """Measure separate and joint repairs without duplicating reachable missions.

    Args:
        groups: Named mission sets whose action and admission are being repaired.
        project: Function projecting the effect of an action and admission repair.

    Returns:
        Ranked groups, shared downstream effects, and joint-only unlocks.
    """
    results = []
    counts = Counter()
    for name, ids in groups.items():
        projection = project(ids, ids)
        reached = set(projection["ids"])
        counts.update(reached)
        results.append(
            {
                "name": name,
                **projection,
                "direct_ids": sorted(reached & ids),
                "downstream_ids": sorted(reached - ids),
            }
        )
    all_ids = set().union(*groups.values())
    combined = project(all_ids, all_ids)
    return {
        "groups": sorted(results, key=lambda group: (-group["count"], group["name"])),
        "independent_ids": sorted(counts),
        "shared_ids": sorted(mission_id for mission_id, count in counts.items() if count > 1),
        "joint_only_ids": sorted(set(combined["ids"]) - counts.keys()),
        "combined": combined,
    }


def forecast_unlocks(pending, existing, *, repair_groups=None, unavailable=()):
    """Measure optimistic repairs of observed gates while retaining graph constraints.

    A saved candidate offer is action evidence only when the reported refusal is
    dependent on prerequisites or its separate route restriction. An omitted or
    failed action stays unverified even when the route has been repaired. These
    scenarios estimate missions reaching review before additional validation.

    Args:
        pending: Batch diagnostics for exactly the pending server mission IDs.
        existing: Server mission IDs actually configured in the saved package.
        repair_groups: Optional named pending ID sets to assess separately and together.
        unavailable: Pending IDs whose blockers remain outside every projected repair.

    Returns:
        Baseline, independent gate counts, counterfactual repair groups and IDs.

    Raises:
        ValueError: Identity sets overlap or a repair references a nonpending mission.
    """
    existing = set(existing)
    if existing & pending.keys():
        raise ValueError("Existing and pending mission IDs overlap")
    unavailable = set(unavailable)
    repair_groups = {name: set(ids) for name, ids in (repair_groups or {}).items()}
    if (set().union(*repair_groups.values()) | unavailable) - pending.keys():
        raise ValueError("A repair group or unavailable mission is outside the pending set")
    incoming, alternatives = {}, {}
    goals, actions, routes = defaultdict(set), defaultdict(set), defaultdict(set)
    evidence = {"ready": 0, "unverified": 0, "refused_after_offer": 0}
    for key, row in pending.items():
        dependency = row["dependency"]
        parents = set(dependency["parents"])
        sibling = dependency["automatic_sibling"]
        incoming[key] = parents | ({sibling} if sibling is not None else set())
        if {"prerequisite_alternatives", "prerequisite_any_of"} & dependency["fields"].keys():
            if sibling not in parents:
                alternatives[key] = parents
            else:
                incoming[key] = {sibling}
        goals[row["goal"]].add(key)
        reason = row["reason"]
        blocked = dependency["blocked"]
        if blocked:
            routes[blocked].add(key)
        if row["offer"] is not None and (reason in DEPENDENCY_REASONS or reason == blocked):
            evidence["ready"] += 1
        else:
            actions[reason].add(key)
            evidence["unverified" if row["offer"] is None else "refused_after_offer"] += 1

    action_blocked = set().union(*actions.values())
    route_blocked = set().union(*routes.values())

    def closure(action_repairs, route_repairs):
        """Return the reachable subset with the two sets of gates relaxed."""
        blocked = (action_blocked - action_repairs) | (route_blocked - route_repairs) | unavailable
        return positive_closure(incoming, alternatives, existing=existing, blocked=blocked) & pending.keys()

    baseline = closure(set(), set())

    def project(action_repairs, route_repairs):
        """Exclude missions already reachable under the saved policy."""
        gained = closure(action_repairs, route_repairs) - baseline
        return {
            "count": len(gained),
            "ids": sorted(gained),
            "downstream_count": len(gained - (action_repairs | route_repairs)),
        }

    def scenarios(ids):
        """Separate action, admission and joint effects for a single group."""
        return {
            "action_only": project(ids, set()),
            "admission_only": project(set(), ids),
            "both": project(ids, ids),
        }

    single = {}
    for key in sorted(action_blocked | route_blocked):
        result = project({key}, {key})
        if result["count"]:
            single[key] = result
    all_ids = set(pending)
    result = {
        "scope": "counterfactual_structural_review_before_validation",
        "pending": len(pending),
        "existing": len(existing),
        "baseline": sorted(baseline),
        "action_evidence": evidence,
        "admission_ready": len(all_ids - route_blocked),
        "action_failures": {reason: len(ids) for reason, ids in sorted(actions.items())},
        "admission_failures": {reason: len(ids) for reason, ids in sorted(routes.items())},
        "all_repairs": scenarios(all_ids),
        "goal_repairs": {goal: scenarios(ids) for goal, ids in sorted(goals.items())},
        "action_repairs": {reason: project(ids, set()) for reason, ids in sorted(actions.items())},
        "route_repairs": {reason: project(set(), ids) for reason, ids in sorted(routes.items())},
        "single_mission_repairs": dict(sorted(single.items(), key=lambda item: (-item[1]["count"], item[0]))),
    }
    if repair_groups:
        result["combined_repairs"] = combined_repairs(repair_groups, project)
    return result


def forecast_package(directory, root):
    """Require matching saved post-load and batch coverage before forecasting.

    Args:
        directory: Directory containing balance, batch and audit evidence.
        root: Mounted CDN resource root for the set of server mission IDs.

    Returns:
        Structural forecast based on the verified server identity sets.

    Raises:
        ValueError: Pending coverage is inconsistent or contains a nonserver ID.
    """
    package = read_package(directory)
    server = {key for key, (client, _, _) in read_mission_links(root).items() if not client}
    if (
        package.selected != package.active
        or package.pending.keys() != package.remaining
        or not package.goals.keys() <= server
    ):
        raise ValueError("Package pending and post-load server coverage differ")
    return forecast_unlocks(package.pending, server - package.remaining)


def main():
    """Print counterfactual review counts from a saved package as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Saved quest package directory")
    parser.add_argument("--cdn-root", type=Path, required=True, help="Mounted CDN resource root")
    args = parser.parse_args()
    try:
        result = forecast_package(args.package, args.cdn_root)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
