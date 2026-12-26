"""Reconcile current quest coverage, blocker evidence and speculative repair waves."""

import argparse
import json
import sys
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from pathlib import Path

from attach_quest_dialogues import load_profile
from audit_mission_limits import load_tables
from audit_quest_balance import summarize_graph
from inspect_missing_missions import missing_missions
from pwm.config.acceptance import starting_chain_frontiers
from pwm.config.base import read_json_profile
from pwm.config.mission_catalog import read_mission_links
from pwm.config.mission_levels import raw_level
from pwm.game.global_game import progression_rules
from pwm.game.global_missions import parse_missions
from quest_batch_report import read_package
from quest_mechanic_coverage import world_ids
from quest_unlock_forecast import forecast_unlocks

CHECKS = {
    "above_current_level_cap": ("loaded_progression", "Verify an earned route to the required level on this profile."),
    "author_binding": (
        "saved_batch",
        "Validate the giving contact, objective evidence and turn-in in the mounted world.",
    ),
    "client_bridge_unverified": (
        "catalog_and_saved_batch",
        "Observe the client step and the server receipt authorizing its successor.",
    ),
    "cultivation_trial_missing": (
        "loaded_progression",
        "Mount a reachable trial that awards the required cultivation rank.",
    ),
    "missing_diagnostic": ("catalog", "Record the admission and completion conditions for this unreviewed server row."),
    "missing_server_predecessor": (
        "saved_batch",
        "Resolve the missing prerequisite or prove a valid alternative admission.",
    ),
    "progression_target_unresolved": (
        "saved_batch",
        "Verify the required stage and level against the source objective and progression table.",
    ),
    "recurring_attempt_unverified": (
        "loaded_recurrence",
        "Verify the prerequisite against a settled step of the role's recurring attempt.",
    ),
    "unsupported_event": (
        "catalog_and_saved_batch",
        "Identify the triggering and completion events and verify a source for both.",
    ),
    "unverified_admission": ("saved_batch", "Verify the trigger, required role facts and the acceptance route."),
}


def pending_gate(row, client_ids, existing):
    """Find unresolved client steps and missing mandatory or alternate server parents.

    Args:
        row: Saved batch diagnostic for a missing server mission.
        client_ids: Client-only IDs from the mounted source catalog.
        existing: Currently configured server IDs.

    Returns:
        Unverified client bridge IDs and unresolved server prerequisites.
    """
    dependency = row["dependency"]
    fields = dependency["fields"]
    parents = set(dependency["parents"])
    sibling = dependency["automatic_sibling"]
    client_steps = set(fields.get("client_steps", ()))
    alternate = {"prerequisite_alternatives", "prerequisite_any_of"} & fields.keys()
    if alternate and sibling not in parents:
        missing = parents - existing if not parents & existing else set()
        if missing - client_ids:
            missing -= client_ids
        if sibling is not None and sibling not in existing:
            missing.add(sibling)
    else:
        required = {sibling} if alternate else parents | ({sibling} if sibling is not None else set())
        missing = required - existing
    return client_steps | (missing & client_ids), missing - client_ids


def progression_blocker(kind, goal, level_cap, cultivation_available):
    """Find a progression requirement unavailable under the effective launch settings.

    Args:
        kind: Expected objective family.
        goal: Saved objective parameters, when present.
        level_cap: Upper bound on earned levels in this world, when known.
        cultivation_available: Whether a cultivation trial is configured, if checked.

    Returns:
        A named blocker or None when no blocker has been established.
    """
    if kind == "cultivation_rank" and cultivation_available is False:
        return "cultivation_trial_missing"
    if kind != "reach_level" or goal is None:
        return None
    try:
        required = raw_level(goal.stage, goal.level)
    except ValueError:
        return "progression_target_unresolved"
    return "above_current_level_cap" if level_cap is not None and required > level_cap else None


def read_source_limits(apk, schema):
    """Return ordinary level floors identified by mission and numeric limit ID.

    The caller matches each limit to the mounted catalog reference before using it.

    Args:
        apk: Local versioned input containing the numeric source tables.
        schema: Field declarations for that version.

    Returns:
        Mission IDs mapped to source limit IDs and positive ordinary level floors.
    """
    tables = load_tables(apk, schema, ("MisBase", "MisLimit"))
    bases, limits = (tables[name][0] for name in ("MisBase", "MisLimit"))
    result = {}
    for mission_id, row in bases.items():
        limit_id = row.get("m_LimitID")
        level = limits.get(limit_id, {}).get("m_LowLevel")
        if type(level) is int and level > 0:
            result[mission_id] = limit_id, level
    return result


def source_level_groups(ids, levels, cap):
    """Separate measured ordinary level gates from rows without matching evidence.

    Args:
        ids: Mission IDs in a forecast wave.
        levels: Matched source minimums keyed by mission ID.
        cap: Ordinary level ceiling of the mounted profile.

    Returns:
        Sorted IDs at or below the cap, above it, and without a checked floor.
    """
    groups = {"at_or_below_cap": [], "above_cap": [], "unknown": []}
    for key in sorted(ids):
        minimum = levels.get(key)
        if minimum is None:
            groups["unknown"].append(key)
        else:
            groups["at_or_below_cap" if minimum <= cap else "above_cap"].append(key)
    return groups


def build_ledger(
    catalog,
    configured,
    starts,
    inspection,
    package,
    *,
    confirmed=(),
    level_cap=None,
    source_limits=None,
    cultivation_available=None,
    recurring_ids=(),
    daily_ids=(),
    waves=(),
):
    """Join the effective launch snapshot and historical diagnostics by mission ID.

    Args:
        catalog: Validated mission graph and client/server type information.
        configured: Effective mission IDs from the current launch profile.
        starts: Missing server IDs on the strict starting frontier.
        inspection: Complete current inspection, with type and reference evidence.
        package: Validated package containing the saved objectives and admission graph.
        confirmed: IDs in validated historical turn-in receipts.
        level_cap: Upper bound from the active progression rules, when supplied.
        source_limits: Optional source limit IDs and ordinary level floors per mission.
        cultivation_available: Whether the profile configures a cultivation trial, if checked.
        recurring_ids: Configured rotation steps, without presuming completion in any history.
        daily_ids: Installed ordinary objectives with a daily reset.
        waves: Optional comma-separated objective families to project together.

    Returns:
        Current coverage, first blocker and route for each omission, and forecasts.

    Raises:
        ValueError: The inspection does not match the catalog, a wave is unknown,
            or a source level review lacks the profile cap.
    """
    configured, confirmed = set(configured), set(confirmed)
    trade, daily = set(recurring_ids), set(daily_ids)
    if configured & trade:
        raise ValueError("An exchange must not share a payable ordinary mission")
    if not daily <= configured:
        raise ValueError("Daily objectives must be installed as ordinary missions")
    recurring = trade | daily
    if source_limits is not None and level_cap is None:
        raise ValueError("Source level review requires the ordinary level cap")
    client = {mission_id for mission_id, (client_only, _, _) in catalog.items() if client_only}
    server = catalog.keys() - client
    existing = (server & configured) - daily
    mounted = configured | recurring
    missing = server - mounted
    records = {row["mission_id"]: row for row in inspection["missions"]}
    if records.keys() != missing or len(records) != len(inspection["missions"]) or not set(starts) <= missing:
        raise ValueError("The missing-mission inspection does not match the effective profile")
    graph = summarize_graph(catalog, missing, mounted)
    pending, unavailable, details, matched_levels = {}, set(), [], {}
    by_goal = defaultdict(set)
    for mission_id, record in sorted(records.items()):
        saved = package.pending.get(mission_id)
        goal = package.goals.get(mission_id)
        kind = saved["goal"] if saved is not None else goal.kind if goal is not None else "unknown"
        row = saved or {
            "goal": kind,
            "reason": "missing_diagnostic",
            "offer": None,
            "dependency": {"parents": [], "fields": {}, "blocked": None, "automatic_sibling": None},
        }
        client_steps, unconfirmed_parents = pending_gate(row, client, existing)
        recurring_parents = unconfirmed_parents & recurring
        server_parents = unconfirmed_parents - recurring
        progression = progression_blocker(kind, goal, level_cap, cultivation_available)
        if saved is None or progression is not None or row["dependency"]["fields"].get("client_steps"):
            unavailable.add(mission_id)
        if saved is None:
            blocker = "missing_diagnostic"
        elif progression is not None:
            blocker = progression
        elif client_steps:
            blocker = "client_bridge_unverified"
        elif server_parents:
            blocker = "missing_server_predecessor"
        elif recurring_parents:
            blocker = "recurring_attempt_unverified"
        elif row["dependency"]["blocked"]:
            blocker = "unverified_admission"
        elif record["possible_mode"].startswith(("unsupported", "unknown")):
            blocker = "unsupported_event"
        else:
            blocker = "author_binding"
        pending[mission_id] = row
        by_goal[kind].add(mission_id)
        source, check = CHECKS[blocker]
        level_review = {}
        if source_limits is not None:
            limit_id, minimum = source_limits.get(mission_id, (None, None))
            if limit_id is not None and limit_id == (record.get("references") or {}).get("limit_id"):
                matched_levels[mission_id] = minimum
            level_review["source_minimum_level"] = matched_levels.get(mission_id)
        details.append(
            record
            | graph[mission_id]
            | {
                "objective": kind,
                "first_blocker": blocker,
                "blocker_source": source,
                "next_check": check,
                "saved_refusal": row["reason"],
                "saved_dependency": row["dependency"],
                "unverified_client_steps": sorted(client_steps),
                "missing_server_parents": sorted(server_parents),
                "unverified_recurring_parents": sorted(recurring_parents),
            }
            | level_review
        )

    wave_ids = by_goal
    if waves:
        known_goals = by_goal.keys() | {goal.kind for goal in package.goals.values()}
        wave_ids = {}
        for wave in waves:
            names = set(wave.split(","))
            if names - known_goals:
                raise ValueError(f"Unknown objective family in wave {wave}")
            wave_ids[wave] = set().union(*(by_goal[name] for name in names))
    forecast = forecast_unlocks(pending, existing, repair_groups=wave_ids, unavailable=unavailable)
    groups = forecast.get("combined_repairs", {}).get("groups", [])
    groups = [group | {"starting_ids": sorted(set(starts).intersection(group["ids"]))} for group in groups]
    groups.sort(key=lambda group: (not group["starting_ids"], -group["count"], group["name"]))
    source_review = {}
    if source_limits is not None:
        for group in groups:
            group["source_level"] = source_level_groups(group["ids"], matched_levels, level_cap)
        source_review["source_level_review"] = {"cap": level_cap, "matched_limits": len(matched_levels)}
    return {
        "coverage": {
            "catalog_rows": len(catalog),
            "server_rows": len(server),
            "configured": len(mounted),
            "server_configured": len(server & mounted),
            "recurring_server_configured": len(server & recurring),
            "trade_server_configured": len(server & trade),
            "daily_server_configured": len(server & daily),
            "client_only_configured_ids": sorted(client & mounted),
            "outside_catalog_configured_ids": sorted(mounted - catalog.keys()),
            "server_missing": len(missing),
            "starting_missing_ids": sorted(starts),
            "additional_missing": len(missing - set(starts)),
            "known_type_pair_missing": sum(
                row["possible_mode"] not in {"unsupported_type", "unknown_type"} for row in details
            ),
        },
        "confirmation": {
            "scope": "validated_historical_turn_ins",
            "currently_configured_ids": sorted(confirmed & server & mounted),
            "outside_current_profile_ids": sorted(confirmed - (server & mounted)),
        },
        "first_blockers": dict(Counter(row["first_blocker"] for row in details).most_common()),
        "missions": details,
        "forecast": forecast,
        "ranked_waves": groups,
        **source_review,
    }


def main():
    """Report the current profile without opening a world or creating a role."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, action="append", required=True, help="Launch document in normal order")
    parser.add_argument("--package", type=Path, required=True, help="Saved balance, batch and audit directory")
    parser.add_argument("--cdn-root", type=Path, required=True, help="Mounted numeric CDN catalog")
    parser.add_argument("--source-apk", type=Path, help="Read ordinary level floors from this local version")
    parser.add_argument("--source-schema", type=Path, help="Field declarations matching --source-apk")
    parser.add_argument("--receipts", type=Path, help="Optional verified fixed-price turn-ins for the saved package")
    parser.add_argument(
        "--wave", action="append", default=[], help="Comma-separated objective families in a repair wave"
    )
    args = parser.parse_args()
    if (args.source_apk is None) != (args.source_schema is None):
        parser.error("--source-apk and --source-schema must be supplied together")
    try:
        with redirect_stdout(sys.stderr):
            _, _, options = load_profile(args.profile)
        missions = parse_missions(options["quest"])
        package = read_package(args.package)
        catalog = read_mission_links(args.cdn_root)
        cycle = options.get("mission_trade")
        recurring_ids = cycle.mission_ids if cycle is not None else set()
        inspection = missing_missions(args.cdn_root, catalog, missions.keys() | recurring_ids, include_references=True)
        _, _, starts = starting_chain_frontiers(catalog, missions, recurring_ids=recurring_ids)
        receipts = read_json_profile(args.receipts) if args.receipts else None
        confirmed = world_ids(package, receipts) if receipts is not None else set()
        automatic, manual = progression_rules(options.get("progression"))
        level_cap = max(automatic.max_auto_level if automatic is not None else 1, max(manual, default=0) + 1)
        source_limits = (
            read_source_limits(args.source_apk, args.source_schema.read_text(encoding="utf-8-sig"))
            if args.source_apk is not None
            else None
        )
        result = build_ledger(
            catalog,
            missions,
            starts,
            inspection,
            package,
            confirmed=confirmed,
            level_cap=level_cap,
            source_limits=source_limits,
            cultivation_available=bool(options.get("cultivation")),
            recurring_ids=recurring_ids,
            daily_ids={key for key, quest in missions.items() if quest.repeat_daily},
            waves=args.wave,
        )
        if receipts is not None:
            result["confirmation"]["receipt_count"] = receipts["receipts"]
            result["confirmation"]["history_count"] = len(receipts["histories"])
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
