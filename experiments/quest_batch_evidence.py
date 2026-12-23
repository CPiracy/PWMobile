"""Report independent admission, objective and execution evidence for pending quests."""

import argparse
import json
from pathlib import Path

from audit_quest_balance import report_missions
from compile_quest_batches import SKIP_ACTION_PREFIXES
from quest_actions import review_actions
from quest_batch_report import Package, read_package
from quest_dialogue_contacts import review_contacts
from quest_draft_review import write_review
from quest_level_goals import resolve_levels

from pwm.config.base import read_json_profile
from pwm.config.mission_catalog import localized_rows, read_mission_links
from pwm.config.mission_cultivation import resolve_cultivation
from pwm.config.mission_destinations import locate_mission_destinations
from pwm.config.mission_letters import read_letter_sources
from pwm.config.mission_trades import read_trade_sources


def trade_evidence(series, pending):
    """Index complete reviewed trade variants by pending step without approving admission."""
    result = {}
    for root, record in sorted(series.items()):
        if record["reason"] is not None:
            if root in pending:
                result[root] = {"root_mission_id": root, "reason": record["reason"]}
            continue
        steps = [step["mission_id"] for step in record["steps"]]
        held = [key for key in steps if key in pending]
        if not held:
            continue
        for key in held:
            result[key] = {"root_mission_id": root}
        result[held[0]].update(
            record
            | {
                "pending_steps": held,
                "blockers": ["variant_selection", "source_price", "runtime_exchange", "route_availability"],
            }
        )
    return result


def collect_evidence(package: Package, root):
    """Index pending quest evidence without promoting a candidate into the loaded world.

    Args:
        package: Saved author, batch and post-load evidence.
        root: Mounted numeric catalog root.

    Returns:
        Diagnostic records keyed by pending mission ID.

    Raises:
        ValueError: A pending mission or a referenced source is invalid.
    """
    ids = set(package.pending)
    if not ids:
        return {}
    catalog = read_mission_links(root)
    server = {key for key, (client, _, _) in catalog.items() if not client}
    if ids - server or package.remaining - server:
        raise ValueError("Quest evidence requires known server mission IDs")
    configured = server - package.remaining
    action_keys = {
        step
        for pending in package.pending.values()
        for step in pending["dependency"]["fields"].get("client_steps", ())
        if catalog[step][0] and catalog[step][2][1] == 14
    }
    actions = review_actions(root, action_keys, catalog=catalog)
    letters = read_letter_sources(
        root, {key for key in ids if package.goals[key].kind == "read_message"}, catalog=catalog
    )
    trades = trade_evidence(
        read_trade_sources(root, {key for key in ids if package.goals[key].kind == "exchange"}, catalog=catalog), ids
    )
    references = localized_rows(
        root,
        "MisBase",
        ids,
        (
            "LimitID",
            "BonusID",
            "LogicID0",
            "LogicID1",
            "LogicID2",
            "ScriptID",
            "EventTriggerID",
            "AutoAccept",
            "AutoAcceptTrigerType",
            "AutoComit",
        ),
        integers=True,
    )
    destinations = locate_mission_destinations(
        root, {key for key in ids if package.goals[key].kind == "change_scene"}, catalog=catalog
    )
    contacts = review_contacts(root, {key for key in ids if package.goals[key].kind == "speak"}, catalog=catalog)
    levels = resolve_levels(root, {key: package.goals[key] for key in ids})
    ranks = resolve_cultivation(
        root,
        {key for key in ids if package.goals[key].kind == "cultivation_rank"},
        catalog=catalog,
        fallback={int(key): rank for key, rank in package.plan.cultivation_fallback.items() if int(key) in ids},
    )
    records = {}
    for key in sorted(ids):
        pending = package.pending[key]
        route = pending["dependency"]
        fields = route["fields"]
        parents = tuple(route["parents"])
        available = sorted(configured.intersection(parents))
        missing = sorted(set(parents) - configured)
        alternatives = fields.get("prerequisite_alternatives", fields.get("prerequisite_any_of", []))
        client_steps = fields.get("client_steps", [])
        sibling = route.get("automatic_sibling")
        entry_reason = route.get("blocked")
        if not entry_reason and sibling is not None and sibling not in configured:
            entry_reason = "pending_automatic"
        if not entry_reason and (missing and (not alternatives or not available)):
            entry_reason = "pending_parent"
        target = client_steps[0] if client_steps else key
        links = [
            {
                "source": parent,
                "slots": sorted(
                    slot for slot, child in catalog.get(parent, (False, {}, ()))[1].items() if child == target
                ),
            }
            for parent in parents
        ]
        entry = {
            "kind": route["source"],
            "parents": list(parents),
            "links": links,
            "automatic_from": fields.get("automatic_from", []),
            "alternatives": alternatives,
            "client_steps": client_steps,
            "actions": [{"step": step, **actions[step]} for step in client_steps if step in actions],
            "configured_parents": available,
            "missing_parents": missing,
            "automatic_sibling": sibling,
            "blocked": route.get("blocked"),
        }
        if len(links) == 1:
            entry["source"] = links[0]["source"]
            if len(links[0]["slots"]) == 1:
                entry["slot"] = links[0]["slots"][0]
        offer = pending.get("offer")
        reason = pending["reason"]
        skipped = reason == route.get("blocked") and reason.startswith(SKIP_ACTION_PREFIXES)
        action_result = "prepared" if offer is not None else "not_checked" if skipped else "unknown"
        goal = package.goals[key]
        objective = {
            "kind": goal.kind,
            "origin": "local_goal",
            "parameters": goal.model_dump(exclude={"ids", "kind", "pay"}, exclude_none=True),
            "references": {name: int(value) for name, value in references[key].items()},
            "offer": offer,
        }
        if key in destinations:
            objective["destination"] = destinations[key]
        if key in contacts:
            objective["contact"] = contacts[key]
        if key in levels:
            objective["level"] = levels[key]
        if key in letters:
            objective["letter"] = letters[key]
        if key in trades:
            objective["trade"] = trades[key]
        if key in ranks:
            objective["cultivation"] = ranks[key]
        binding_rejected = (
            offer is not None
            and not entry_reason
            and reason not in {"pending_parent", "pending_automatic", "cyclic_dependency", "nonlinear_dependency"}
        )
        checks = [
            {"stage": "dependency", "result": "blocked" if entry_reason else "linked", "reason": entry_reason},
            {"stage": "action", "result": action_result, "reason": reason if offer is None else None},
            {
                "stage": "binding",
                "result": "rejected" if binding_rejected else "not_checked",
                "reason": reason if binding_rejected else None,
            },
            {"stage": "execution", "result": "not_checked"},
        ]
        records[key] = {"mission_id": key, "entry": entry, "objective": objective, "checks": checks}
    return records


def main():
    """Read the saved diagnostic package and print pending quest evidence as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-root", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, help="Original numeric report for offline rule validation")
    parser.add_argument("--review", type=Path, help="New TOML file for held rules and independent objective facts")
    args = parser.parse_args()
    if bool(args.baseline) != bool(args.review):
        parser.error("--baseline and --review must be supplied together")
    try:
        package = read_package(args.package)
        result = collect_evidence(package, args.catalog_root)
        if args.review:
            if args.review.resolve().is_relative_to(args.catalog_root.resolve()):
                raise ValueError("Write mission drafts outside the mounted resource tree")
            baseline = read_json_profile(args.baseline)
            report_missions(args.catalog_root, read_mission_links(args.catalog_root), baseline, check_modes=False)
            write_review(args.review, baseline, package, result)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
