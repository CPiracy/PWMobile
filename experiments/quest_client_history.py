"""Verify inherited client-step admissions in existing server event histories.

Receipt events attest to numeric identities and order, not measured coordinates,
timings or newly executed gameplay. The current prepared profile supplies those
operation definitions.
"""

import argparse
import hashlib
import json
import os
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from compile_client_gate import current_configuration, reviewed_profile
from compile_quest_access import validate_witness
from quest_access_replay import RECEIPT_EVENTS, STAGES, observations

from pwm.config.base import read_json_profile
from pwm.config.mission_access import MissionAccess
from pwm.db.missions import TURNED_IN


@dataclass(frozen=True)
class ClientHistoryPlan:
    """Bind the compiled admission to a manual child, its parent and receipt targets."""

    child: int
    parent: int
    step: int
    kind: str
    access: MissionAccess
    parent_access: MissionAccess | None
    targets: tuple[tuple[int, dict[int | None, int | None]], ...]
    inherited: bool
    operation_sha256: str
    child_access_enabled: bool

    @property
    def expected_receipts(self):
        """Return the exact number of distinct required confirmations."""
        return sum(count for count, _ in self.targets)


def inherited_access(source, parent):
    """Prove that the parent's immutable profession and level constraints imply the source gate."""
    return (
        parent is not None
        and not source.mission_ids
        and parent.min_level >= source.min_level
        and (not source.professions or bool(parent.professions) and set(parent.professions) <= set(source.professions))
    )


def receipt_targets(mission):
    """Extract receipt indices, counts and object-action identities from the parsed profile."""
    if mission.area_prerequisite is not None:
        return tuple((1, {None: None}) for _ in mission.area_prerequisite.areas)
    return tuple(
        (target.count, {obj.object_id: obj.local_action_id for obj in target.objects})
        for target in mission.pickup_prerequisite.targets
    )


def checked_plans(review, missions):
    """Revalidate each reviewed operation against the current runtime profile.

    Args:
        review: Numeric combined-client admission report.
        missions: Current parsed runtime profiles, including parents.

    Returns:
        Unique client-step plans keyed by their owning mission ID.
    """
    plans, steps = {}, set()
    for raw, row in review["missions"].items():
        if "plan" not in row:
            continue
        key = int(raw)
        if row.get("blocked"):
            raise ValueError(f"Combined client plan also marked held for {key}")
        plan = row["plan"]
        receipt = plan["receipt"]
        if str(key) != str(raw) or key in plans or receipt["step_id"] in steps:
            raise ValueError(f"Duplicate or invalid client history selector {raw}")
        mission, parent = missions[key], missions[receipt["parent_id"]]
        candidate = reviewed_profile(plan, mission, parent)
        access = candidate.access
        if type(plan["server_witnesses"]) is not int or plan["server_witnesses"] != validate_witness(access):
            raise ValueError(f"Changed source condition witness count for {key}")
        plans[key] = ClientHistoryPlan(
            key,
            parent.mission_id,
            receipt["step_id"],
            receipt["kind"],
            access,
            parent.access,
            receipt_targets(mission),
            inherited_access(access, parent.access),
            receipt["operation_sha256"],
            mission.access is not None,
        )
        steps.add(receipt["step_id"])
    if not plans or review["summary"]["combined_candidates"] != len(plans):
        raise ValueError("Invalid combined client review scope")
    return plans


def record_receipt(plan, event, row, collected):
    """Validate one distinct receipt against its current target and action identity.

    Args:
        plan: Checked receipt operation for the owning mission.
        event: Server receipt event name.
        row: Validated numeric event fields.
        collected: Distinct prior identities for the same role and mission.

    Raises:
        ValueError: An event substitutes an object, action, target or duplicate.
    """
    index, obj = row["target_index"], row.get("object_id")
    if RECEIPT_EVENTS[event] != plan.kind or index >= len(plan.targets):
        raise ValueError(f"Wrong receipt operation or target for {plan.child}")
    count, objects = plan.targets[index]
    identity = index, obj
    if (
        obj not in objects
        or row.get("local_action_id") != objects[obj]
        or identity in collected
        or sum(slot == index for slot, _ in collected) >= count
        or (plan.kind == "area" and ("object_id" in row or "local_action_id" in row))
    ):
        raise ValueError(f"Wrong or duplicate receipt identity for {plan.child}")
    collected.add(identity)


def receipt_identities(plan, collected):
    """Render compact numeric proof of the distinct observed target and object identities."""
    result = []
    for index, obj in sorted(collected):
        identity = {"target_index": index}
        if obj is not None:
            identity["object_id"] = obj
            if (action := plan.targets[index][1][obj]) is not None:
                identity["local_action_id"] = action
        result.append(identity)
    return result


def role_observation(row, roles, unstable):
    """Keep character facts stable across reconnects; mark reused or regressing identities."""
    role, event = row["role_id"], row["event"]
    previous = roles.get(role)
    if event == "game_role_created":
        if previous is not None:
            unstable.add(role)
        roles[role] = {"profession": row["profession"], "level": row.get("level", 1)}
    elif event == "game_role_selected" and "profession" in row:
        if previous and (previous["profession"] != row["profession"] or previous["level"] > row["level"]):
            unstable.add(role)
        roles[role] = {"profession": row["profession"], "level": row["level"]}
    elif event == "game_level_advanced" and previous:
        if previous["level"] > row["level"]:
            unstable.add(role)
        previous["level"] = row["level"]


def observe_history(path, scenario, plans):
    """Check receipt order and inherited conditions for each unique owner in a scenario.

    Args:
        path: Ordered event log of one acceptance database.
        scenario: Independent scenario selector in the output.
        plans: Revalidated client history plans by child mission ID.

    Returns:
        Recorded child admissions and the count of receipt-only histories.

    Raises:
        ValueError: A trace contains invalid identity, ordering or receipt evidence.
    """
    roles, unstable, relevant = {}, set(), set()
    history = defaultdict(dict)
    parent_accepts, observed = {}, {}
    collected, conflicts, receipt_levels = defaultdict(set), defaultdict(set), defaultdict(set)
    by_step = {plan.step: plan for plan in plans.values()}
    parents = {plan.parent: plan.parent_access for plan in plans.values()}
    for role, event, row in observations(path, receipts=True):
        if event not in STAGES and event not in RECEIPT_EVENTS and event != "game_mission_abandoned":
            role_observation(row, roles, unstable)
            continue
        key = row["mission_id"]
        facts = roles.get(role)
        stages = history[role]
        token = role, key
        if event in STAGES or event == "game_mission_abandoned":
            if event == "game_mission_accepted" and key in parents:
                gate = parents[key]
                parent_accepts[token] = (
                    dict(facts) if facts is not None and (gate is None or not gate.reasons(facts, stages)) else None
                )
            elif event == "game_mission_abandoned" and key in parents:
                parent_accepts.pop(token, None)
        plan = by_step.get(key) if event in RECEIPT_EVENTS else plans.get(key)
        if plan is not None:
            relevant.add(role)
            owner = role, plan.child
            if facts is None or role in unstable:
                raise ValueError(f"Unknown or unstable role {scenario}/{role}")
            if event in RECEIPT_EVENTS or event == "game_mission_accepted":
                if stages.get(plan.parent) != TURNED_IN or not parent_accepts.get((role, plan.parent)):
                    raise ValueError(f"Missing valid parent acceptance or turn-in for {scenario}/{role}/{plan.child}")
                if plan.child in stages or owner in observed:
                    raise ValueError(
                        f"Receipt after acceptance or repeated child history for {scenario}/{role}/{plan.child}"
                    )
                conflicts[owner].update(plan.access.reasons(facts, stages))
                if plan.inherited and conflicts[owner]:
                    raise ValueError(f"Inherited condition contradicted for {scenario}/{role}/{plan.child}")
            if event in RECEIPT_EVENTS:
                record_receipt(plan, event, row, collected[owner])
                receipt_levels[owner].add(facts["level"])
            elif event == "game_mission_accepted":
                if len(collected[owner]) != plan.expected_receipts:
                    raise ValueError(f"Incomplete client receipts for {scenario}/{role}/{plan.child}")
                observed[owner] = {
                    "scenario": scenario,
                    "role_id": role,
                    **facts,
                    "parent_accept_level": parent_accepts[role, plan.parent]["level"],
                    "receipts": len(collected[owner]),
                    "receipt_ids": receipt_identities(plan, collected[owner]),
                    "receipt_levels": sorted(receipt_levels[owner]),
                    "projection_conflicts": sorted(conflicts[owner]),
                    "turned_in": False,
                }
            elif event == "game_mission_turned_in":
                if owner not in observed or observed[owner]["turned_in"]:
                    raise ValueError(f"Unobserved or repeated child turn-in for {scenario}/{role}/{plan.child}")
                observed[owner]["turned_in"] = True
        if event == "game_mission_abandoned":
            stages.pop(key, None)
        elif event in STAGES:
            stages[key] = STAGES[event]
    if unstable & relevant:
        raise ValueError(f"Unstable client history identity in scenario {scenario}")
    return observed, {owner: len(entries) for owner, entries in collected.items() if entries and owner not in observed}


def history_report(review, missions, logs):
    """Return witnessed inherited conditions separately from unfulfilled source projections.

    Args:
        review: Combined client admission review for the current profile.
        missions: Runtime profiles parsed by the normal configuration loader.
        logs: Distinct ordered server logs, one per acceptance database.

    Returns:
        Inheritance and projection verdicts, numeric receipts and observed role
        histories. Missing admissions stay unproved.

    Raises:
        ValueError: The prepared plan, profile or observed event history disagrees.
    """
    plans = checked_plans(review, missions)
    traces, digests = [], set()
    observed, receipt_only = defaultdict(list), defaultdict(list)
    for scenario, path in enumerate(logs, 1):
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest in digests:
            raise ValueError("Duplicate acceptance log content")
        digests.add(digest)
        traces.append({"scenario": scenario, "name": path.name, "sha256": digest})
        rows, partial = observe_history(path, scenario, plans)
        for (_, child), count in partial.items():
            receipt_only[child].append(count)
        for (_, child), row in sorted(rows.items()):
            observed[child].append(row)
    result = {}
    for key, plan in sorted(plans.items()):
        histories = observed[key]
        result[key] = {
            "parent_id": plan.parent,
            "step_id": plan.step,
            "kind": plan.kind,
            "inherited": plan.inherited,
            "server_access": asdict(plan.access),
            "parent_access": asdict(plan.parent_access) if plan.parent_access else None,
            "child_access_enabled": plan.child_access_enabled,
            "operation_sha256": plan.operation_sha256,
            "expected_receipts": plan.expected_receipts,
            "accepted": len(histories),
            "turned_in": sum(row["turned_in"] for row in histories),
            "receipt_only_histories": len(receipt_only[key]),
            "receipt_only_events": sum(receipt_only[key]),
            "projection_conflicts": sorted({reason for row in histories for reason in row["projection_conflicts"]}),
            "histories": histories,
        }
    return {
        "mode": "observed_client_history",
        "summary": {
            "plans": len(result),
            "inherited_observed": sorted(key for key, row in result.items() if row["inherited"] and row["accepted"]),
            "projection_conflicts": sorted(key for key, row in result.items() if row["projection_conflicts"]),
            "unobserved": sorted(key for key, row in result.items() if not row["accepted"]),
            "accepted": sum(row["accepted"] for row in result.values()),
            "turned_in": sum(row["turned_in"] for row in result.values()),
            "accepted_receipts": sum(hist["receipts"] for row in result.values() for hist in row["histories"]),
            "receipt_only_events": sum(row["receipt_only_events"] for row in result.values()),
        },
        "logs": traces,
        "receipt_evidence": "logged_identity_and_order",
        "missions": result,
    }


def main():
    """Compare a client admission review to the current profiles and independent server logs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-gate", type=Path, required=True, help="Combined client admission review JSON")
    parser.add_argument("--catalog-root", type=Path, required=True, help="Mounted root used for the current profiles")
    profiles = parser.add_mutually_exclusive_group(required=True)
    profiles.add_argument("--profile", action="append", type=Path, help="Current runtime profile, repeated")
    profiles.add_argument("--profiles-file", type=Path, help="Current runtime paths separated by the OS path separator")
    parser.add_argument(
        "--log", action="append", type=Path, required=True, help="One server log per acceptance database"
    )
    args = parser.parse_args()
    try:
        paths = args.profile or [Path(value) for value in args.profiles_file.read_text().strip().split(os.pathsep)]
        missions, _ = current_configuration(paths, catalog_root=args.catalog_root)
        result = history_report(read_json_profile(args.client_gate), missions, args.log)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True))
    if result["summary"]["unobserved"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
