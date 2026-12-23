"""Audit admission gates backed by current server-owned client-step receipts."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path

from compile_quest_access import GatePolicy, build_records

from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_catalog import predecessor_links, read_mission_links
from pwm.config.mission_rules import read_mission_rules
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_missions import parse_missions


def receipt_contract(mission, parent):
    """Describe the exact existing receipt prerequisite of a manual mission.

    Args:
        mission: Validated runtime mission profile.
        parent: Its unique runtime predecessor.

    Returns:
        Numeric ownership and a stable operation fingerprint, or None when the
        receipt is unavailable before the manual acceptance request.
    """
    if (
        mission.prerequisites != (parent.mission_id,)
        or parent.auto_accept_next == mission.mission_id
        or mission.npc is None
        and not mission.accept_in_arrival
        or mission.start_professions
        or mission.client_accept is not None
        or mission.choice_prerequisite is not None
        or mission.complete_on_accept
        or mission.read_message
        or mission.personal_level_report
    ):
        return None
    pickup, area = mission.pickup_prerequisite, mission.area_prerequisite
    if (pickup is None) == (area is None):
        return None
    if area is not None:
        kind, step, definition = "area", area.area_mission_id, mission.area_definition()
    else:
        kind, step = "pickup", pickup.pickup_mission_id
        definition = [
            [target.count, [[obj.object_id, pickup.definition(index, obj)] for obj in target.objects]]
            for index, target in enumerate(pickup.targets)
        ]
    contract = {
        "kind": kind,
        "step_id": step,
        "owner_mission_id": mission.mission_id,
        "parent_id": parent.mission_id,
    }
    encoded = json.dumps([contract, definition], sort_keys=True, separators=(",", ":")).encode()
    return contract | {"operation_sha256": hashlib.sha256(encoded).hexdigest()}


def verified_receipts(missions, graph):
    """Bind the parsed runtime contracts to unique mounted source transitions.

    Args:
        missions: Current parsed runtime profiles, including predecessors.
        graph: Mounted graph with client/ordinary ownership.

    Returns:
        Contracts suitable for independent admission review, keyed by child ID.
    """
    incoming = predecessor_links(graph, graph.keys())
    local_steps = Counter(
        prerequisite.pickup_mission_id if kind == "pickup" else prerequisite.area_mission_id
        for mission in missions.values()
        for kind, prerequisite in (("pickup", mission.pickup_prerequisite), ("area", mission.area_prerequisite))
        if prerequisite is not None
    )
    result = {}
    for key, mission in sorted(missions.items()):
        if len(mission.prerequisites) != 1 or mission.prerequisites[0] not in missions:
            continue
        parent = missions[mission.prerequisites[0]]
        contract = receipt_contract(mission, parent)
        if contract is None:
            continue
        step = contract["step_id"]
        parent_id = parent.mission_id
        if (
            step in missions
            or local_steps[step] != 1
            or not {key, step, parent_id} <= graph.keys()
            or graph[key][0]
            or graph[parent_id][0]
            or not graph[step][0]
            or graph[step][2][1] != (14 if contract["kind"] == "area" else 9)
            or graph[step][1] != {"NextMisID0": key}
            or incoming.get(key) != {step: ["NextMisID0"]}
            or incoming.get(step) != {parent_id: ["NextMisID0"]}
        ):
            continue
        result[key] = contract
    return result


def reviewed_profile(plan, mission, parent):
    """Materialize an offline witness profile only while its operation still matches.

    Args:
        plan: Combined source conditions and receipt contract.
        mission: Current validated mission.
        parent: Current validated predecessor.

    Returns:
        Mission profile with the additional source conditions for offline replay.

    Raises:
        ValueError: A stale operation or conflicting prior admission is detected.
    """
    if plan.get("receipt") is None or plan["receipt"] != receipt_contract(mission, parent):
        raise ValueError("Current client receipt operation differs from the admission plan")
    access = MissionAccess.parse(plan["server_access"], mission.mission_id)
    if access is None or parent.mission_id in access.excluded or mission.access not in (None, access):
        raise ValueError("Client admission plan conflicts with an existing gate")
    return replace(mission, access=access)


def source_receipt_rule(key, limit_id, contract, rules):
    """Recognize the mounted-rule path that actually produced the runtime receipt.

    Args:
        key: Owning server mission ID.
        limit_id: Its verified source limit selector.
        contract: Current verified receipt identity.
        rules: Rule declarations used by the runtime configuration loader.

    Returns:
        Whether the current source rule matches the receipt and uses mounted data.
    """
    rule = rules.get((limit_id, key), rules.get(limit_id))
    return (
        rule is not None
        and rule.client_steps == [contract["step_id"]]
        and (rule.area_action if contract["kind"] == "area" else rule.pickup_counts == "cdn")
    )


def client_review(ids, records, missions, contracts, rules):
    """Assemble combined candidates, retaining all other requested IDs as held.

    Args:
        ids: Requested mission IDs from the earlier condition inventory.
        records: Revalidated source conditions including deferred receipt groups.
        missions: Current parsed runtime profiles keyed by mission ID.
        contracts: Verified receipt identities keyed by owning mission.
        rules: Mounted-rule declarations used to construct the runtime profiles.

    Returns:
        Deterministic combined admission plans and held reasons with totals.
    """
    result = {}
    for key in sorted(ids):
        row = records[key]
        contract = contracts.get(key)
        blockers = set(row["blocked"]) | {"client_required"}
        if contract is None:
            mission = missions.get(key)
            reason = "receipt_not_supported"
            if mission is not None and (
                mission.pickup_prerequisite is not None or mission.area_prerequisite is not None
            ):
                reason = "unverified_receipt_contract"
                if any(missions[parent].auto_accept_next == key for parent in mission.prerequisites):
                    reason = "receipt_deferred_until_after_acceptance"
            result[key] = {"blocked": sorted(blockers | {reason})}
        elif row["blocked"] != ["client_required"] or "receipt_access" not in row:
            result[key] = {"blocked": sorted(blockers)}
        elif row["relation"] != "same_parents" or not row["manual"]:
            result[key] = {"blocked": sorted(blockers | {"incompatible_source_admission"})}
        elif not source_receipt_rule(key, row["limit_id"], contract, rules):
            result[key] = {"blocked": sorted(blockers | {"unverified_source_receipt_rule"})}
        else:
            plan = {
                "server_access": row["receipt_access"],
                "receipt": contract,
                "limit_id": row["limit_id"],
                "local": row["local"],
                "server_witnesses": row["receipt_tests"],
            }
            try:
                reviewed_profile(plan, missions[key], missions[contract["parent_id"]])
            except ValueError:
                result[key] = {"blocked": sorted(blockers | {"conflicting_profile"})}
            else:
                result[key] = {"plan": plan}
    return {
        "summary": {
            "requested": len(ids),
            "combined_candidates": sum("plan" in row for row in result.values()),
            "held": sum("blocked" in row for row in result.values()),
            "server_witnesses": sum(row["plan"]["server_witnesses"] for row in result.values() if "plan" in row),
            "receipt_kinds": Counter(row["plan"]["receipt"]["kind"] for row in result.values() if "plan" in row),
            "blocked": Counter(reason for row in result.values() for reason in row.get("blocked", ())),
        },
        "missions": result,
    }


def current_configuration(profiles, *, catalog_root=None):
    """Load mounted-rule-validated missions and authored rules without opening a world.

    Args:
        profiles: Scenario configuration paths in the normal load order.
        catalog_root: Required mounted resource revision for source review, if supplied.

    Returns:
        Parsed runtime mission profiles and the authored rule declarations.

    Raises:
        ValueError: The requested mounted source is not used by the configuration.
    """
    with redirect_stdout(sys.stderr):
        files = ConfigFiles.load(profiles)
        _, options = parse_options(
            [],
            database=":memory:",
            api_port=0,
            game_port=0,
            allow_registration=False,
            require_game=True,
            scenario=resolve_scenario(files),
        )
        if catalog_root is not None and (
            options.game_profession_cdn_root is None
            or options.game_profession_cdn_root.resolve() != catalog_root.resolve()
            or options.game_mission_rules is None
        ):
            raise ValueError("Current profile does not validate mission rules against the requested mounted catalog")
        _, settings = game_options(options)
        rules = read_mission_rules(options.game_mission_rules) if options.game_mission_rules is not None else {}
    return parse_missions(settings["quest"]), rules


def audit_clients(apk, schema, root, checks, profiles, policy):
    """Revalidate all reported client requirements and bind only proven receipt operations.

    Args:
        apk: Operator-supplied offline source.
        schema: Matching numeric declarations for the offline tables.
        root: Mounted numeric resource root.
        checks: Prior admission-checks inventory.
        profiles: Runtime configuration paths in load order.
        policy: Explicit local resolutions for omitted source values.

    Returns:
        Offline review of every previously held client requirement.
    """
    ids = {int(key) for key, row in checks["missions"].items() if "client_required" in row["blocked"]}
    missions, rules = current_configuration(profiles, catalog_root=root)
    graph = read_mission_links(root)
    contracts = verified_receipts(missions, graph)
    records = build_records(
        apk,
        schema,
        root,
        ids,
        policy,
        graph=graph,
        receipt_steps={key: contract["step_id"] for key, contract in contracts.items()},
    )
    return client_review(ids, records, missions, contracts, rules)


def main(argv=None):
    """Print a deterministic offline review without writing an admission profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--schema", type=Path, required=True, help="Matching declarations or - for stdin")
    parser.add_argument("--catalog-root", type=Path, required=True)
    parser.add_argument("--checks", type=Path, required=True, help="Saved admission-checks.json")
    parser.add_argument(
        "--profile", type=Path, required=True, action="append", help="Current runtime profile, repeated"
    )
    parser.add_argument("--access-policy", type=Path, help="Explicit local resolutions for missing source values")
    args = parser.parse_args(argv)
    try:
        schema = sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig")
        policy = (
            GatePolicy.model_validate(read_profile_document(args.access_policy)) if args.access_policy else GatePolicy()
        )
        result = audit_clients(
            args.apk,
            schema,
            args.catalog_root,
            json.loads(args.checks.read_text()),
            args.profile,
            policy,
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
