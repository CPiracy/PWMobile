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
                key: sorted(map(int, value["lost_witnesses"]))
                for key, value in comparison["route_changes"].items() if value["lost_witnesses"]
            },
        }
    return result


def profession_summary(directory, manifest, job, name):
    """Read and reduce a single file before loading the next profession.

    Args:
        directory: Root of the split report.
        manifest: Expected current and optional baseline profile identifiers.
        job: Profession assigned to this file.
        name: Generated report filename.

    Returns:
        Compact audit, coverage sets and comparison scope for this profession.

    Raises:
        ValueError: The file contains mismatched profiles, models or targets.
        OSError: The report cannot be read.
    """
    if not str(job).isdecimal() or name != f"profession-{int(job):02}.json":
        raise ValueError(f"Unexpected profession file for {job}")
    with (directory / name).open(encoding="utf-8-sig") as stream:
        report = json.load(stream)
    comparison = report.get("comparison", {})
    if report["profile_id"] != manifest["profile_id"] or (
        comparison.get("baseline_profile_id") != manifest.get("baseline_profile_id")
    ):
        raise ValueError(f"Mismatched profession profile in {name}")
    histories = {"current": report["target_histories"]}
    if "baseline_profile_id" in manifest:
        histories["baseline"] = comparison["baseline_target_histories"]
    targets = None
    coverage = {}
    for side, history in histories.items():
        ordered, admitted = set(), set()
        for model, rows in history["models"].items():
            if model.partition(":")[0] != str(job):
                raise ValueError(f"Unexpected profession model {model} in {name}")
            if targets is None:
                targets = set(rows)
            if targets != rows.keys():
                raise ValueError(f"Inconsistent profession targets in {name}")
            ordered.update(key for key, row in rows.items() if "turn_ins" in row)
            admitted.update(key for key, row in rows.items() if route_classification(row) == "admission_witness")
        coverage[side] = (ordered, admitted)
    if not targets:
        raise ValueError(f"No targets in profession report {name}")
    scope = targets, comparison.get("changed_rules", {}), comparison.get("dependent_missions", [])
    return audit_summary(report), coverage, scope


def summarize_matrix(manifest, directory):
    """Combine the profession files of one audit without retaining their histories.

    Each model contributes one result per target. The union of target IDs across
    models measures unique coverage. A delayed target can have different first
    obstacles in two professions, so group it independently under each cause.

    Args:
        manifest: File list and profile identifiers from the split balance run.
        directory: Directory passed to the balance command for this file list.

    Returns:
        Summaries of both available sides, exact failures and unique affected targets.

    Raises:
        ValueError: A file disagrees with the manifest, target set or comparison.
        OSError: A listed file cannot be read.
    """
    sides = {"current": "profile_id"}
    if "baseline_profile_id" in manifest:
        sides["baseline"] = "baseline_profile_id"
    result = {
        side: {"profile_id": manifest[field], "by_model": {}, "by_profession": {}}
        for side, field in sides.items()
    }
    ordered = {side: set() for side in sides}
    admitted = {side: set() for side in sides}
    scope = None
    for job, name in manifest["files"].items():
        summary, coverage, part_scope = profession_summary(directory, manifest, job, name)
        if scope is not None and part_scope != scope:
            raise ValueError(f"Inconsistent profession scope in {name}")
        scope = part_scope
        for side, (paths, witnesses) in coverage.items():
            ordered[side].update(paths)
            admitted[side].update(witnesses)
            if result[side]["by_model"].keys() & summary[side]["by_model"].keys():
                raise ValueError(f"Duplicate profession model in {name}")
            for key in ("by_model", "by_profession"):
                result[side][key].update(summary[side][key])
        if "comparison" in summary:
            combined = result.setdefault("comparison", {})
            for key, value in summary["comparison"].items():
                if key.endswith("_witnesses"):
                    combined.setdefault(key, {}).update(value)
                else:
                    combined[key] = value
    if scope is None:
        raise ValueError("Empty profession manifest")
    targets = scope[0]
    for side in sides:
        statuses = Counter()
        for row in result[side]["by_model"].values():
            statuses.update(row["statuses"])
        result[side]["totals"] = {
            "pairs": statuses.total(),
            "statuses": dict(statuses),
            "targets": len(targets),
            "admitted_targets": len(admitted[side]),
            "ordered_targets": len(ordered[side]),
            "without_order": sorted(map(int, targets - ordered[side])),
        }
    if "comparison" in result:
        result["comparison"]["deferred_causes"] = deferred_causes(result["comparison"].get("deferred_witnesses", {}))
    return result


def deferred_causes(deferred):
    """Group each delayed model and goal by its first blocking step.

    Args:
        deferred: Per-model evidence grouped by reason and blocking mission.

    Returns:
        Pair counts and distinct target IDs for each reason and step.
    """
    grouped = {}
    for model in deferred.values():
        for reason, obstacles in model.items():
            causes = grouped.setdefault(reason, {})
            for obstacle, ids in obstacles.items():
                entry = causes.setdefault(obstacle, {"pairs": 0, "targets": set()})
                entry["pairs"] += len(ids)
                entry["targets"].update(ids)
    for causes in grouped.values():
        for entry in causes.values():
            entry["targets"] = sorted(entry["targets"])
    return grouped


def main(argv=None):
    """Print counts and per-profession model differences from an existing audit.

    Args:
        argv: Optional arguments overriding the command line.

    Raises:
        SystemExit: The report or the named profession files are invalid.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="JSON from quest_profile_balance.py with selected targets")
    parser.add_argument("--by-profession", type=Path, help="Directory of profession files named by the report manifest")
    args = parser.parse_args(argv)
    try:
        with args.report.open(encoding="utf-8-sig") as stream:
            audit = json.load(stream)
        result = summarize_matrix(audit, args.by_profession) if args.by_profession else audit_summary(audit)
        print(json.dumps(result, indent=2, sort_keys=True))
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
