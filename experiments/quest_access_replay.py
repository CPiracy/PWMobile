"""Compare observed mission admissions with local gates and offline candidates."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from quest_batch_report import read_package

from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.mission_access import MissionAccess
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN

STAGES = {"game_mission_accepted": ACCEPTED, "game_mission_completed": COMPLETED, "game_mission_turned_in": TURNED_IN}
EVENTS = STAGES.keys() | {"game_role_created", "game_role_selected", "game_level_advanced", "game_mission_abandoned"}
RECEIPT_EVENTS = {"game_mission_pickup_completed": "pickup", "game_mission_area_confirmed": "area"}
REFINEMENT_EVENT = "game_mission_refinement_verified"
REFINEMENT_FIELDS = {
    "role_id": 1,
    "mission_id": 1,
    "item_id": 1,
    "item_guid": 1,
    "previous_rank": 0,
    "level": 1,
    "material_id": 1,
    "material_quantity": 1,
    "role_level": 1,
}


def observations(path, *, receipts=False, refinements=False):
    """Read relevant numeric facts in server order, including lines prefixed by pytest.

    Args:
        path: Log for one acceptance database, including reconnects.
        receipts: Include validated pickup and area confirmations in their original order.
        refinements: Include verified equipment rank changes before their mission turn-ins.

    Yields:
        Role ID, event name and validated event fields.

    Raises:
        ValueError: A relevant record cannot serve as evidence, with file and line.
    """
    selected = EVENTS | RECEIPT_EVENTS.keys() if receipts else EVENTS
    if refinements:
        selected = selected | {REFINEMENT_EVENT}
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            line = line.lstrip(". ")
            if not line.startswith("{") or not any(name in line for name in selected):
                continue
            try:
                row = json.loads(line)
                name = row["event"]
                if name not in selected:
                    continue
                fields = {"role_id": 1}
                if name == REFINEMENT_EVENT:
                    fields = REFINEMENT_FIELDS
                elif name in RECEIPT_EVENTS:
                    fields.update(mission_id=1, target_index=0)
                    if RECEIPT_EVENTS[name] == "pickup":
                        fields["object_id"] = 1
                    if "local_action_id" in row:
                        fields["local_action_id"] = 1
                elif name in STAGES or name == "game_mission_abandoned":
                    fields["mission_id"] = 1
                elif name == "game_level_advanced":
                    fields["level"] = 1
                elif name == "game_role_created" or "profession" in row or "level" in row:
                    fields["profession"] = 0
                    if name == "game_role_selected" or "level" in row:
                        fields["level"] = 1
                if any(type(row[k]) is not int or row[k] < low for k, low in fields.items()):
                    raise ValueError("Invalid numeric event")
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError(f"{path.name}:{number}: invalid mission observation") from error
            yield row["role_id"], name, row


def replay(path, gates, results):
    """Evaluate every known gate when it was accepted, before subsequent progression.

    Args:
        path: One independent acceptance scenario.
        gates: Bound mission access objects keyed by mission ID.
        results: Per-mission counters shared across independent runs.
    """
    roles, stages, passed = {}, defaultdict(dict), set()
    for actor, name, row in observations(path):
        if name == "game_role_created":
            roles[actor] = {"profession": row["profession"], "level": row.get("level", 1)}
            stages[actor].clear()
            passed = {p for p in passed if p[0] != actor}
        elif name == "game_role_selected":
            if "profession" in row:
                roles[actor] = {"profession": row["profession"], "level": row["level"]}
        elif name == "game_level_advanced":
            if actor in roles:
                roles[actor]["level"] = row["level"]
        else:
            key = row["mission_id"]
            token = (actor, key)
            if name == "game_mission_abandoned":
                stages[actor].pop(key, None)
                passed.discard(token)
                continue
            if key in gates and name == "game_mission_accepted":
                passed.discard(token)
                counters = results[key]
                counters["accepted"] += 1
                reasons = gates[key].reasons(roles.get(actor), stages[actor])
                if reasons:
                    counters["reasons"].update(reasons)
                else:
                    counters["passed"] += 1
                    passed.add(token)
            if name == "game_mission_turned_in" and token in passed:
                passed.remove(token)
                results[key]["confirmed"] += 1
            stages[actor][key] = STAGES[name]


def evaluate(paths, conditions, live):
    """Separate conflicts in enabled gates from discrepancies in projected rules.

    Args:
        paths: Independent scenario logs with chronological records.
        conditions: Compiled candidate dictionaries for active objectives.
        live: IDs of gates actually enforced in the loaded profile.

    Returns:
        Observations per mission, verified gates and unresolved evidence.

    Raises:
        ValueError: A gate is invalid or an input log is repeated.
    """
    paths = [path.resolve() for path in paths]
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate acceptance log")
    gates = {key: MissionAccess.parse(value, key) for key, value in conditions.items()}
    if not live <= gates.keys() or not all(gates.values()):
        raise ValueError("Missing or empty mission gate")
    results = {key: dict(accepted=0, passed=0, confirmed=0, reasons=Counter()) for key in gates}
    for path in paths:
        replay(path, gates, results)
    conflicts = {k for k, v in results.items() if v["reasons"]}
    confirmed = {k for k, v in results.items() if v["confirmed"]} - conflicts
    return dict(
        missions=results,
        projected_matches=sorted(confirmed - live),
        projected_conflicts=sorted(conflicts - live),
        verified=sorted(live & confirmed),
        violations=sorted(live & conflicts),
        missing=sorted(live - conflicts - confirmed),
    )


def compare(package_dir, admissions, logs):
    """Tie admission observations to the actual compiled rules and balance file.

    Args:
        package_dir: Successfully loaded and audited batch directory.
        admissions: Output of the local admission compiler.
        logs: Independent scenario log paths.

    Returns:
        Per-mission verdicts and unresolved condition IDs.

    Raises:
        ValueError: The authored, compiled and live gate sets disagree.
    """
    package = read_package(package_dir)
    raw = read_json_profile(admissions)["missions"]
    if set(raw) != {str(k) for k in package.goals}:
        raise ValueError("Admission input does not cover this package")
    conditions = {k: raw[str(k)]["access"] for k in sorted(package.active) if not raw[str(k)]["blocked"]}
    selected = {int(k): v for k, v in package.plan.access.items() if int(k) in package.active}
    rules = read_profile_document(package_dir / "rules.toml")["rules"]
    live = {r["mission_id"]: r["access"] for r in rules if "access" in r}
    if live != selected or any(conditions.get(k) != v for k, v in live.items()):
        raise ValueError("Admission gates disagree with loaded rules")
    return evaluate(logs, conditions, set(live)) | {"untranslated": sorted(package.active - conditions.keys())}


def main():
    """Print numeric evidence and fail the run for an unobserved or rejected live gate."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Directory containing the audited quest batch")
    parser.add_argument("--admissions", type=Path, required=True, help="Matching admission-checks.json")
    parser.add_argument("--log", type=Path, required=True, action="append", help="One scenario log per database")
    args = parser.parse_args()
    result = compare(args.package, args.admissions, args.log)
    print(json.dumps(result, sort_keys=True, indent=2))
    if result["missing"] or result["violations"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
