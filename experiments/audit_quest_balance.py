"""Audit structural gaps in a fully priced plan against loaded mission reports.

Supply the complete baseline and remaining catalogs produced by
inspect_missing_missions.py --references, using the same local resource root.
All inferred graph paths are diagnostic; admission and gameplay remain unverified.
"""

import argparse
import json
from collections import Counter, deque
from pathlib import Path

from compile_quest_balance import BalancePlan, compile_balance, offer_action
from inspect_missing_missions import client_routes, missing_missions

from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.mission_catalog import predecessor_links, read_mission_links

FRONTIER_STRUCTURES = {
    "configured_parent",
    "configured_client_route",
    "no_catalog_parent",
}


def ancestry(key, incoming, configured):
    """Trace upstream catalog links without passing through configured missions.

    Args:
        key: Missing destination to inspect.
        incoming: Catalog predecessor index.
        configured: IDs present in the loaded profile.

    Returns:
        BFS successors toward the destination and whether it belongs to a cycle.
    """
    successors = {key: None}
    queue = deque([key])
    cycle = False
    while queue:
        child = queue.popleft()
        for parent in sorted(incoming[child].keys() - configured):
            if parent == key:
                cycle = True
            if parent not in successors:
                successors[parent] = child
                queue.append(parent)
    return successors, cycle


def summarize_graph(catalog, missing, configured, *, local=None):
    """Classify missing server missions using the validated catalog graph.

    Args:
        catalog: Catalog rows with client flags, successor columns and type pairs.
        missing: Unconfigured server mission IDs.
        configured: IDs with loaded server definitions.
        local: Verified additional predecessors for destinations without incoming links.

    Returns:
        Structural hypotheses with an optional nearest frontier path. Paths
        start at the requested destination and follow catalog links backwards.
        Alternative branches remain explicit and routes are not admission proof.

    Raises:
        ValueError: Local links conflict with the catalog or an unknown mission.
    """
    incoming = predecessor_links(catalog, catalog.keys())
    for key, parents in (local or {}).items():
        if (
            key not in missing
            or incoming[key]
            or any(parent not in catalog and parent not in configured for parent in parents)
        ):
            raise ValueError(f"Invalid local diagnostic route for mission {key}")
        incoming[key] = {parent: [] for parent in parents}
    routes = client_routes(catalog, configured, missing)
    rows = {}
    for key in sorted(missing):
        parents = incoming[key]
        if key in routes:
            structure = "configured_client_route"
        elif parents.keys() & configured:
            structure = "configured_parent"
        elif not parents:
            structure = "no_catalog_parent"
        elif parents.keys() & missing:
            structure = "pending_server_parent"
        else:
            structure = "unresolved_client_parent"
        rows[key] = {
            "structure": structure,
            "client_route": routes.get(key),
            "multiple_parents": len(parents) > 1,
            "parent_branches": any(
                columns and (len(catalog[parent][1]) > 1 or columns != ["NextMisID0"])
                for parent, columns in parents.items()
            ),
        }
    frontier = {key for key, row in rows.items() if row["structure"] in FRONTIER_STRUCTURES}
    cycles = {key for key in catalog.keys() - configured if ancestry(key, incoming, configured)[1]}
    for key, row in rows.items():
        successors, cycle = ancestry(key, incoming, configured)
        row["cycle_member"] = cycle
        row["upstream_cycle_ids"] = sorted(successors.keys() & cycles)
        nearest = next((node for node in successors if node in frontier), None)
        path = []
        while nearest is not None:
            path.append(nearest)
            nearest = successors[nearest]
        row["frontier_path"] = path[::-1]
    return rows


def report_missions(root, catalog, report, *, check_modes):
    """Check that an inspection report is complete and agrees with the catalog.

    Args:
        root: Selected local resource root.
        catalog: Validated mission graph.
        report: Full inspection report with reference fields.
        check_modes: Recheck current trigger classifications, which may change
            between baseline and remaining reports as action types are implemented.

    Returns:
        Rows by missing mission ID and inferred configured catalog IDs.

    Raises:
        ValueError: The report is filtered, duplicated or inconsistent.
    """
    rows = {row["mission_id"]: row for row in report["missions"]}
    if len(rows) != len(report["missions"]) or report["selected"] != len(rows) or report["server_missing"] != len(rows):
        raise ValueError("Expected a complete missing-mission report")
    server = {key for key, (client, _, _) in catalog.items() if not client}
    if rows.keys() - server:
        raise ValueError("Report contains unknown or client-only missions")
    configured = server - rows.keys()
    configured.update(
        parent["mission_id"]
        for row in rows.values()
        for parent in row["predecessors"]
        if parent["client_only"] and parent["configured"]
    )
    current = missing_missions(root, catalog, configured, include_references=True)
    if report["reference_summary"] != current["reference_summary"]:
        raise ValueError("Catalog reference summary drift")
    for row in current["missions"]:
        previous = rows[row["mission_id"]]
        fields = ["mis_type", "logic_type", "predecessors", "references"]
        if check_modes:
            fields.append("possible_mode")
        if any(previous[field] != row[field] for field in fields):
            raise ValueError(f"Catalog or mode drift for mission {row['mission_id']}")
    return rows, configured


def action_shape(goal):
    """Check if the existing offer compiler accepts a prospective action.

    Args:
        goal: One priced but potentially inactive authored objective.

    Returns:
        Whether the compiler accepts this objective shape.
    """
    try:
        offer_action(goal)
    except ValueError:
        return False
    return True


def next_review(row, executable_shape):
    """Choose one immediate authoring question without asserting playability.

    Args:
        row: Missing mission with catalog and structural audit fields.
        executable_shape: Whether its planned action is accepted by the NPC compiler.

    Returns:
        A deterministic first review question.
    """
    mode = row["possible_mode"]
    if mode in {"unsupported_type", "unknown_type"}:
        return mode
    if row["structure"] not in FRONTIER_STRUCTURES:
        return "cycle_review" if row["cycle_member"] else row["structure"]
    if mode.startswith("unsupported_") or mode == "unknown":
        return "trigger_review"
    if not executable_shape:
        return "objective_implementation"
    if row["multiple_parents"] or row["parent_branches"]:
        return "branch_review"
    return "admission_and_objective_review"


def group_mechanics(rows):
    """Prioritize comparable mission entries without promoting their descendants.

    Each pending ID contributes to its own mechanic and at most one upstream
    entry. A path through an entry does not guarantee a playable continuation.

    Args:
        rows: Remaining mission rows with priced goals and nearest upstream paths.

    Returns:
        Mechanic groups ordered by the number of paths through their entries.
    """
    paths = Counter(row["frontier_path"][-1] for row in rows if row["frontier_path"])
    groups = {}
    for row in rows:
        key = row["goal"]["kind"], row["mis_type"], row["logic_type"], row["possible_mode"]
        groups.setdefault(key, []).append(row["mission_id"])
    result = []
    for (goal, family, logic, mode), ids in sorted(groups.items()):
        entries = sorted(key for key in ids if key in paths)
        result.append(
            dict(
                goal=goal,
                mis_type=family,
                logic_type=logic,
                mode=mode,
                count=len(ids),
                entries=entries,
                paths_via_entries=sum(paths[key] for key in entries),
            )
        )
    return sorted(result, key=lambda group: group["paths_via_entries"], reverse=True)


def audit(root, catalog, baseline, remaining, document):
    """Audit the full priced plan against actual remaining omissions.

    Args:
        root: Selected resource catalog root.
        catalog: Validated mission links.
        baseline: Original complete missing-mission report.
        remaining: Complete report from the loaded candidate profile.
        document: Decoded authored balance plan.

    Returns:
        Per-mission evidence, aggregate groups, and the nearest review candidates.

    Raises:
        ValueError: Report sets or plan coverage are inconsistent.
    """
    initial, _ = report_missions(root, catalog, baseline, check_modes=False)
    pending, configured = report_missions(root, catalog, remaining, check_modes=True)
    if pending.keys() - initial.keys():
        raise ValueError("Remaining report contains new omissions outside the baseline")
    draft = compile_balance(baseline, document)
    plan = BalancePlan.model_validate(document)
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    graph = summarize_graph(catalog, set(pending), configured)
    rows = []
    for key, source in pending.items():
        goal = goals[key]
        row = dict(source)
        row.update(graph[key])
        row["goal"] = goal.model_dump(exclude={"ids"}, exclude_none=True)
        if plan.completion is not None:
            row["completion"] = plan.completion[goal.kind].proof
        row["offer_action_supported"] = action_shape(goal)
        row["next_review"] = next_review(row, row["offer_action_supported"])
        rows.append(row)
    active = initial.keys() - pending.keys()
    offered = set(draft["assigned_mission_ids"])
    fields = ("possible_mode", "structure", "next_review")
    summaries = {field: dict(Counter(row[field] for row in rows).most_common()) for field in fields}
    summaries["goal_kind"] = dict(Counter(row["goal"]["kind"] for row in rows).most_common())
    summaries["payout"] = dict(Counter(row["goal"]["pay"] for row in rows).most_common())
    summaries["type_pair"] = dict(Counter(f"{row['mis_type']},{row['logic_type']}" for row in rows).most_common())
    frontier = [row for row in rows if row["structure"] in FRONTIER_STRUCTURES]
    adjacent = [row for row in frontier if row["structure"] != "no_catalog_parent"]
    return {
        "admission": "unverified",
        "baseline_missing": len(initial),
        "remaining_missing": len(pending),
        "newly_configured": len(active),
        "planned_offers": len(offered),
        "offered_but_missing": sorted(offered - active),
        "configured_without_offer": sorted(active - offered),
        "summary": summaries,
        "multiple_parents": sum(row["multiple_parents"] for row in rows),
        "parent_branches": sum(row["parent_branches"] for row in rows),
        "cycle_members": [row["mission_id"] for row in rows if row["cycle_member"]],
        "upstream_cycles": sum(bool(row["upstream_cycle_ids"]) for row in rows),
        "without_frontier_path": [row["mission_id"] for row in rows if not row["frontier_path"]],
        "configured_frontier": {
            name: [row["mission_id"] for row in adjacent if row["next_review"] == name]
            for name in sorted({row["next_review"] for row in adjacent})
        },
        "frontier": {
            name: [row["mission_id"] for row in frontier if row["next_review"] == name]
            for name in sorted({row["next_review"] for row in frontier})
        },
        "mechanics": group_mechanics(rows),
        "missions": rows,
    }


def main():
    """Print the complete diagnostic as JSON without modifying the loaded profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="Complete original report with references")
    parser.add_argument("--remaining", type=Path, required=True, help="Complete post-load report with references")
    parser.add_argument("--balance", type=Path, required=True, help="Authored balance plan TOML")
    parser.add_argument("--catalog-root", type=Path, required=True, help="Local resource catalog root")
    args = parser.parse_args()
    try:
        result = audit(
            args.catalog_root,
            read_mission_links(args.catalog_root),
            read_json_profile(args.baseline),
            read_json_profile(args.remaining),
            read_profile_document(args.balance),
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
