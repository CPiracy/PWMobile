"""Summarize a mounted quest comparison by profession and creation model."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from quest_profile_balance import route_classification


def runtime_requirements(row):
    """Count each kind of action or extra evidence once per targeted route."""
    kinds = set()
    for step in row.get("scene_route", {}).get("steps", ()):
        kinds.update(requirement["kind"] for requirement in step["requirements"])
        if step["admission"]["kind"] == "client":
            kinds.add("client_acceptance")
        if "choice" in step and "successor" not in step["choice"]:
            kinds.add("player_choice")
    if row.get("reason") == "recurring_schedule" or row.get("recurring_predecessors"):
        kinds.add("trade_calendar_and_receipt")
    kinds.update(
        "unpriced:" + action for action in row.get("resource_estimate", {}).get("unpriced_actions", {}).values()
    )
    return kinds


def summarize_model(rows):
    """Keep admission, expense and scene evidence separate for one creation model."""
    return {
        "targets": len(rows),
        "statuses": dict(Counter(map(route_classification, rows.values()))),
        "serial_witnesses": sum("turn_ins" in row for row in rows.values()),
        "supported_xp_routes": sum(bool(row.get("supporting_turn_ins")) for row in rows.values()),
        "unverified_scenes": sum(bool(row.get("scene_route", {}).get("first_unverified")) for row in rows.values()),
        "unfunded_resources": sum(
            bool(row.get("resource_estimate", {}).get("first_unfunded_operation")) for row in rows.values()
        ),
        "runtime_requirements": dict(Counter(kind for row in rows.values() for kind in runtime_requirements(row))),
    }


def summarize_side(histories, profile_id):
    """Count target outcomes once per profession and expose differences between models."""
    models = histories["models"]
    cohorts = defaultdict(list)
    for model in sorted(models):
        cohorts[model.partition(":")[0]].append(model)
    by_profession = {}
    for job, keys in cohorts.items():
        statuses, requirements, differences = Counter(), Counter(), []
        targets = set().union(*(models[key].keys() for key in keys))
        for target in targets:
            choices = [models[key].get(target, {}) for key in keys]
            outcomes = {route_classification(row) for row in choices}
            requirements.update(set().union(*(runtime_requirements(row) for row in choices)))
            if len(outcomes) == 1:
                statuses[outcomes.pop()] += 1
            else:
                statuses["model_specific"] += 1
                differences.append(int(target))
        by_profession[job] = {
            "models": keys,
            "targets": len(targets),
            "statuses": dict(statuses),
            "runtime_requirements": dict(requirements),
            "model_specific_targets": sorted(differences),
        }
    return {
        "profile_id": profile_id,
        "by_model": {key: summarize_model(rows) for key, rows in models.items()},
        "by_profession": by_profession,
    }


def witness_changes(comparison, current):
    """Distinguish a withdrawn route from later access or incomplete evidence.

    A route can retain its ordered steps but need levels, a manual advancement
    or a purchase before a previously available target. Report the first such
    step, so descendants point to one cause and a search limit stays separate.

    Args:
        comparison: Matched route changes including confirmed losses by model.
        current: Per-model target histories, using in-memory or JSON keys.

    Returns:
        Nonempty sets of deferred and unresolved targets grouped by model.
    """
    deferred, unresolved = {}, {}
    for model, report in comparison["route_changes"].items():
        lost = set(map(int, report["lost_witnesses"]))
        rows = current["models"].get(model, {})
        for key, change in sorted(report.get("changed_paths", {}).items(), key=lambda item: int(item[0])):
            reason = change["after"]
            if change["before"] != "admission_witness" or reason == "admission_witness" or int(key) in lost:
                continue
            row = rows.get(key, {})
            obstacle = row.get("first_unfunded_level")
            if reason == "example_needs_resources":
                obstacle = row["resource_estimate"]["first_unfunded_operation"]
            if obstacle and "mission_id" in obstacle:
                roots = deferred.setdefault(model, {}).setdefault(reason, {})
                roots.setdefault(str(obstacle["mission_id"]), []).append(int(key))
            else:
                unresolved.setdefault(model, []).append(int(key))
    result = {}
    if deferred:
        result["deferred_witnesses"] = deferred
    if unresolved:
        result["unresolved_witnesses"] = unresolved
    return result


def audit_summary(report):
    """Reduce a complete route audit without repeating detailed witness paths.

    Args:
        report: Full history audit with an optional baseline comparison.

    Returns:
        Counts per creation model, profession differences and changes in access.
    """
    result = {"current": summarize_side(report["target_histories"], report["profile_id"])}
    comparison = report.get("comparison")
    if comparison is not None and "baseline_target_histories" in comparison:
        result["baseline"] = summarize_side(comparison["baseline_target_histories"], comparison["baseline_profile_id"])
        result["comparison"] = {
            **witness_changes(comparison, report["target_histories"]),
            "direct_changes": len(comparison.get("changed_rules", {})),
            "dependent_missions": len(comparison.get("dependent_missions", ())),
            "lost_witnesses": {
                key: value["lost_witnesses"] for key, value in comparison["route_changes"].items() if value["lost_witnesses"]
            },
        }
    return result


def main():
    """Print counts and per-profession model differences from an existing audit."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="JSON from quest_profile_balance.py with selected targets")
    args = parser.parse_args()
    try:
        with args.report.open(encoding="utf-8-sig") as stream:
            audit = json.load(stream)
        print(json.dumps(audit_summary(audit), indent=2, sort_keys=True))
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
