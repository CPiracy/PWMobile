"""Find concrete same-profession admission histories for a local balance review."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from quest_batch_report import read_package

from pwm.config.base import read_json_profile
from pwm.config.mission_access import MissionAccess
from pwm.db.missions import TURNED_IN


@dataclass(frozen=True)
class History:
    """Keep either one witnessed ordering or the limits of this search."""

    steps: tuple[int, ...] = ()
    reason: str | None = None
    missing: tuple[int, ...] = ()
    level_blockers: tuple[tuple[int, int], ...] = ()
    profession_blockers: tuple[tuple[int, tuple[int, ...]], ...] = ()
    order_conflicts: tuple[tuple[int, int, str], ...] = ()


def plan_history(
    gates, target, profession, level, *, limit=4096, additional_choices=None, initial_stages=None, variants=None
):
    """Find one feasible order by choosing the last remaining turn-in first.

    A suffix forbids its own IDs and everything excluded by its steps. An OR
    selects one predecessor. All mandatory siblings remain in the same history.
    Search each fully specified order before trying its siblings. Because the
    stack expands the suffix first, visit consumers before their required
    receipts. Prefer an already paid or required alternative without pruning
    any other permissible order. Report blocked requirements only when no
    order succeeded. A conflict with one attempted suffix alone cannot prove
    that the whole graph contains an unresolvable cycle.

    Args:
        gates: Conditions indexed by prepared server mission ID.
        target: Last mission to prove.
        profession: One fixed character profession.
        level: Fixed hypothetical character level, without automatic XP gain.
        limit: Maximum distinct search states per target and profession.
        additional_choices: Other independent OR groups keyed by mission ID.
        initial_stages: Saved starts and hand-ins at the beginning of the witnessed route.
        variants: Optional complete admission conditions for a mission with independent entry modes.

    Returns:
        An ordered witness or the reason the search stopped. An unknown
        predecessor never counts as satisfied, including external starter IDs.
    """
    initial_stages = initial_stages or {}
    settled = {key for key, stage in initial_stages.items() if stage == TURNED_IN}
    if target in settled:
        return History(reason="already_turned_in")
    started = {key for key, stage in initial_stages.items() if stage is not None}
    pending = [(frozenset({target}), frozenset(), ())]
    seen, missing, refused, saved_conflicts = set(), set(), set(), set()
    level_blockers, profession_blockers, order_conflicts = set(), set(), set()
    additional_choices = additional_choices or {}
    variants = variants or {}
    while pending:
        required, forbidden, suffix = pending.pop()
        if not required:
            return History(suffix)
        state = (required, forbidden)
        if state in seen:
            continue
        if len(seen) >= limit:
            return History(
                reason="search_limit",
                missing=tuple(sorted(missing)),
                level_blockers=tuple(sorted(level_blockers)),
                profession_blockers=tuple(sorted(profession_blockers)),
                order_conflicts=tuple(sorted(order_conflicts)),
            )
        seen.add(state)
        absent = {key for key in required if key not in gates}
        if absent:
            missing.update(absent)
            continue
        preferred = required | settled
        ordered = sorted(
            required,
            key=lambda key: (not required.isdisjoint(gates[key].any_of + gates[key].all_of), key),
        )
        for key in ordered:
            for gate in reversed(variants.get(key, (gates[key],))):
                if gate.professions and profession not in gate.professions:
                    refused.add("profession")
                    profession_blockers.add((key, gate.professions))
                    continue
                if gate.min_level > level:
                    refused.add("level")
                    level_blockers.add((key, gate.min_level))
                    continue
                if collision := started.intersection(gate.excluded):
                    saved_conflicts.update(collision)
                    refused.add("saved_exclusion")
                    continue
                blocked = forbidden.union(gate.excluded, (key,))
                parents = (required - {key}).union(gate.all_of)
                choices = additional_choices.get(key, ())
                if gate.any_of:
                    choices = (gate.any_of, *choices)
                groups = (sorted(reversed(options), key=preferred.__contains__) for options in choices)
                for selection in product(*groups):
                    needed = parents.union(selection).difference(settled)
                    if conflicts := needed & blocked:
                        refused.add("cycle_or_exclusion")
                        for parent in conflicts:
                            why = "already_ordered" if parent == key or parent in suffix else "excluded"
                            order_conflicts.add((key, parent, why))
                    else:
                        pending.append((needed, blocked, (key, *suffix)))
    reason = "unresolved_parent" if missing else "+".join(sorted(refused))
    return History(
        reason=reason,
        missing=tuple(sorted(missing | saved_conflicts)),
        level_blockers=tuple(sorted(level_blockers)),
        profession_blockers=tuple(sorted(profession_blockers)),
        order_conflicts=tuple(sorted(order_conflicts)),
    )


def prove(gates, steps, profession, *, additional_choices=None, initial_stages=None, variants=None):
    """Replay the proposed order through the server condition evaluator.

    Args:
        gates: Conditions used to generate the order.
        steps: Unique candidate turn-ins in chronological order.
        profession: One profession throughout the sequence.
        additional_choices: Other independent OR groups keyed by mission ID.
        initial_stages: Saved starts and hand-ins at the beginning of the witnessed route.
        variants: Optional complete admission conditions for a mission with independent entry modes.

    Returns:
        Highest admission threshold for this particular path.

    Raises:
        ValueError: A repeated step or a runtime rejection invalidates the plan.
    """
    history = dict(initial_stages or {})
    additional_choices = additional_choices or {}
    variants = variants or {}
    minimum = 1
    for key in steps:
        admissible_levels = [
            gate.min_level
            for gate in variants.get(key, (gates[key],))
            if not gate.reasons({"profession": profession, "level": gate.min_level}, history)
        ]
        if (
            history.get(key) == TURNED_IN
            or not admissible_levels
            or any(
                not any(history.get(parent) == TURNED_IN for parent in choices)
                for choices in additional_choices.get(key, ())
            )
        ):
            raise ValueError(f"Access witness rejected at {key} for profession {profession}")
        minimum = max(minimum, min(admissible_levels))
        history[key] = TURNED_IN
    return minimum


def analyze_paths(records, prices, *, professions, level, limit=4096):
    """Find witnesses and price each independent path exactly once for each role.

    Args:
        records: Compiled admission records, including quarantined rows.
        prices: Author reward amounts per mission, excluding non-currency effects.
        professions: Distinct professions for this scenario.
        level: Maximum admission level in the scenario.
        limit: Distinct state budget per mission and profession.

    Returns:
        Grouped paths and per-profession blockers, without authorizing an offer.
        Nominal amounts are independent examples and must not be summed across paths.

    Raises:
        ValueError: Scope, selectors or source conditions are invalid.
    """
    if (
        not professions
        or any(type(job) is not int or job < 0 for job in professions)
        or len(set(professions)) != len(professions)
        or any(type(v) is not int or v < 1 for v in (level, limit))
        or records.keys() != prices.keys()
    ):
        raise ValueError("Invalid history scenario or inconsistent price scope")
    gates = {k: MissionAccess.parse(v["access"], k) for k, v in records.items() if not v["blocked"]}
    if not all(gates.values()):
        raise ValueError("Empty history gate")
    missions = {}
    counts = Counter(held=len(records) - len(gates), proved=0, unresolved=0, pairs=0, limited_pairs=0)
    for target, record in sorted(records.items()):
        if record["blocked"]:
            missions[target] = {"held": record["blocked"]}
            continue
        paths, missing, failures = {}, set(), defaultdict(list)
        for job in sorted(professions):
            witness = plan_history(gates, target, job, level, limit=limit)
            if witness.reason:
                missing.update(witness.missing)
                failures[witness.reason].append(job)
                counts["limited_pairs"] += int(witness.reason == "search_limit")
                continue
            required = prove(gates, witness.steps, job)
            if witness.steps not in paths:
                nominal = {
                    field: sum(prices[key].get(field, 0) for key in witness.steps) for field in ("experience", "silver")
                }
                paths[witness.steps] = {
                    "steps": list(witness.steps),
                    "professions": [],
                    "level_required": required,
                    "nominal": nominal,
                }
            paths[witness.steps]["professions"].append(job)
            counts["pairs"] += 1
        counts["proved" if paths else "unresolved"] += 1
        missions[target] = {"paths": list(paths.values()), "missing": sorted(missing), "failures": dict(failures)}
    return {
        "mode": "conditions_only",
        "level": level,
        "professions": sorted(professions),
        "summary": dict(counts),
        "missions": missions,
    }


def main():
    """Build a reproducible projection from an audited balance and its gate compiler output."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Directory containing the audited local batch")
    parser.add_argument("--admissions", type=Path, required=True, help="Matching admission-checks.json")
    parser.add_argument("--level", type=int, required=True, help="Fixed level for the projection")
    parser.add_argument("--profession", type=int, required=True, action="append", help="Repeat for each profession")
    parser.add_argument("--state-limit", type=int, default=4096, help="Search state budget per target and profession")
    args = parser.parse_args()
    package = read_package(args.package)
    data = read_json_profile(args.admissions)["missions"]
    if set(data) != {str(key) for key in package.goals}:
        parser.error("Mission gate scope does not match the balance")
    records = {int(k): v for k, v in data.items()}
    prices = {k: package.plan.payouts[g.pay].model_dump(exclude_none=True) for k, g in package.goals.items()}
    result = analyze_paths(records, prices, professions=args.profession, level=args.level, limit=args.state_limit)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
