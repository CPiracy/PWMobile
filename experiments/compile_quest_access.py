"""Build local admission rules and isolate incomplete or conflicting sources."""

import argparse
import json
import sys
import tomllib
from collections import Counter
from pathlib import Path
from typing import Literal

import tomlkit
from audit_mission_limits import compare_base, limit_fields, load_tables, mounted_rows, parent_relation
from compile_quest_balance import BalancePlan
from pydantic import Field
from quest_batch_routes import Admissions

from pwm.config.base import Model, read_profile_document
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_catalog import localized_rows, predecessor_links, read_mission_links
from pwm.config.profession_starts import read_starts
from pwm.config.profile_fields import Id
from pwm.db.missions import COMPLETED, TURNED_IN


class GatePolicy(Model):
    """Make every local reduction and live family selection explicit."""

    level_if_unset: Id | None = None
    allow_server_subset: bool = False
    manual_handoffs: bool = False
    profession_starts: bool = False
    activate: list[Literal["private_walk", "rescue"]] = Field(default_factory=list)


GROUPS = {"PreMisIDOr": "any_of", "PreMisIDAnd": "all_of", "PreMisIDNot": "excluded"}
EXTRA_FIELDS = {"SeasonLimit", "ServerStartTime", "UnlockNewFunId", "LowXiuZhenLevel", "Camp", "RechargeCase"}


def admission_witnesses(gate):
    """Yield independent synthetic admission boundaries for a validated gate.

    Args:
        gate: Runtime conditions for one mission.

    Yields:
        Expected failure name or None, character facts, and recorded mission stages.
    """
    role = {"level": gate.min_level, "profession": next(iter(gate.professions), 0)}
    history = dict.fromkeys(gate.all_of, TURNED_IN)
    if gate.any_of:
        history[gate.any_of[0]] = TURNED_IN
    yield None, role, history
    if gate.min_level > 1:
        yield "min_level", role | {"level": gate.min_level - 1}, history
    if gate.professions:
        yield "professions", role | {"profession": max(gate.professions) + 1}, history
    if gate.any_of:
        yield "any_of", role, history | dict.fromkeys(gate.any_of, COMPLETED)
    for key in gate.all_of:
        yield "all_of", role, history | {key: COMPLETED}
    for key in gate.excluded:
        yield "excluded", role, history | {key: COMPLETED}


def validate_witness(gate):
    """Prove admission boundaries with synthetic histories, independently of playability.

    Args:
        gate: Validated runtime conditions for one mission.

    Returns:
        Number of distinct positive and negative checks performed.

    Raises:
        ValueError: A valid boundary is denied or a missing condition is accepted.
    """
    count = 0
    for name, current, stages in admission_witnesses(gate):
        if gate.reasons(current, stages) != (() if name is None else (name,)):
            if name is None:
                raise ValueError("A positive admission witness failed")
            raise ValueError(f"Incorrect negative admission witness for {name}")
        count += 1
    return count


def valid_slots(limit):
    """Recognize the numeric scalar and mission-list slots of the local declaration.

    Args:
        limit: Complete source condition row, including empty slots.

    Returns:
        Whether each absent slot uses the sentinel and each mission ID is positive.
        Zero is valid for scalar selectors such as professions.
    """
    for field, value in limit.items():
        if field.removeprefix("m_") in GROUPS:
            if not isinstance(value, list) or any(type(i) is not int or i < -1 or i == 0 for i in value):
                return False
        elif type(value) is not int or value < -1:
            return False
    return True


def compile_gate(key, base, row, limit, catalog, races, incoming, policy, *, receipt_step=None):
    """Resolve one numeric limit only after confirming the common mounted revision.

    Args:
        key: Server mission ID.
        base: Offline base row or None.
        row: Mounted localized base fields or None.
        limit: Offline admission definition or None.
        catalog: Current graph and client-step ownership.
        races: Mounted race by profession, including profession zero.
        incoming: Explicit predecessor IDs from the mounted graph.
        policy: Operator choices for unavailable values.
        receipt_step: Independently verified client operation, only for offline review.

    Returns:
        Provenance and either a runtime-compatible gate or refusal reasons, with
        a separate receipt decomposition for explicitly requested offline review.
    """
    if (
        not base
        or not row
        or key not in catalog
        or catalog[key][0]
        or base.get("m_Id") != key
        or compare_base(base, row, catalog[key][1])
    ):
        return {"blocked": ["source_mismatch"]}
    if not limit or limit.get("m_Id") != base["m_LimitID"]:
        return {"blocked": ["missing_limit"]}
    if (
        not {"m_PreMisIDOr", "m_PreMisIDAnd", "m_PreMisIDNot", "m_LowLevel", "m_ProfessionID", "m_RaceID", "m_IsLoop"}
        <= limit.keys()
    ):
        return {"blocked": ["missing_condition_fields"]}
    if not valid_slots(limit):
        return {"blocked": ["malformed_condition"]}
    blocked, local, duplicates = [], [], []
    values = limit_fields(limit)
    if any(
        name.removeprefix("m_")
        not in GROUPS.keys() | EXTRA_FIELDS | {"Id", "LowLevel", "ProfessionID", "RaceID", "IsLoop"}
        for name in limit
    ):
        blocked.append("unknown_condition")
    blocked.extend(sorted(values.keys() & EXTRA_FIELDS))
    if limit["m_IsLoop"] not in (-1, 0):
        blocked.append("IsLoop")
    level = limit["m_LowLevel"]
    if level == -1 and policy.level_if_unset:
        level = policy.level_if_unset
        local.append("level_if_unset")
    if level < 1:
        blocked.append("missing_level")
    access = {"min_level": level}
    job, race = limit["m_ProfessionID"], limit["m_RaceID"]
    if job != -1 or race != -1:
        allowed = sorted(k for k, r in races.items() if (job == -1 or k == job) and (race == -1 or r == race))
        if allowed:
            access["professions"] = allowed
        else:
            blocked.append("profession_race")
    deferred = False
    declared = set(values.get("PreMisIDAnd", ())) | set(values.get("PreMisIDOr", ()))
    for field, name in GROUPS.items():
        raw = limit["m_" + field]
        refs = values.get(field, [])
        if sum(k > 0 for k in raw) != len(refs):
            duplicates.append(field)
        if set(refs) - catalog.keys():
            blocked.append("missing_reference")
            continue
        server = [target for target in refs if not catalog[target][0]]
        if server != refs:
            if name == "any_of" and refs == [receipt_step]:
                deferred = True
            elif name == "any_of" and server and policy.allow_server_subset:
                local.append("server_subset")
            else:
                blocked.append("client_exclusion" if name == "excluded" else "client_required")
        if server:
            access[name] = server
    record = dict(
        limit_id=limit["m_Id"],
        manual=base.get("m_AutoAccept") == 0 and base.get("m_AutoAcceptTrigerType") in (0, 1),
        pair=list(catalog[key][2]),
        relation=parent_relation(set(incoming), declared),
        local=local,
        duplicates=duplicates,
        blocked=sorted(set(blocked)),
    )
    if not blocked:
        try:
            gate = MissionAccess.parse(access, key)
        except ValueError:
            record["blocked"] = ["contradiction"]
        else:
            count = validate_witness(gate)
            if deferred:
                record.update(receipt_access=access, receipt_tests=count)
            else:
                record.update(access=access, tests=count)
    if deferred:
        record["blocked"] = sorted(set(record["blocked"]) | {"client_required"})
    return record


def apply_gates(policy, families, records, current, *, manual_report_types=()):
    """Select complete opt-in families and reject stale author overrides.

    Args:
        policy: Explicit live family selection.
        families: Approved family for each reviewed mission.
        records: Admission candidates indexed by mission.
        current: Earlier constraints in the source balance document.
        manual_report_types: Explicitly selected dialogue types whose later level
            gates must survive preparation even above the active profile cap.

    Returns:
        Additional gates keyed by canonical mission selectors.

    Raises:
        ValueError: An enabled family lacks a matching source or contains a conflict.
    """
    if set(policy.activate) - set(families.values()) or len(policy.activate) != len(set(policy.activate)):
        raise ValueError("Expected distinct nonempty admission families")
    required = {key for key, family in families.items() if family in policy.activate}
    starts = set()
    if policy.profession_starts:
        starts = {
            key
            for key, row in records.items()
            if row.get("manual")
            and not row.get("local")
            and not row["blocked"]
            and row["relation"] == "no_parents"
            and row["access"].keys() == {"min_level", "professions"}
            and row["access"]["min_level"] == 1
        }
    selected = required | starts
    if policy.manual_handoffs:
        selected.update(key for key, row in records.items() if row.get("manual") and not row.get("local"))
    result = {}
    for key in sorted(selected):
        entry = records.get(key)
        later_report = (
            key not in required
            and policy.manual_handoffs
            and entry.get("manual")
            and any(entry.get("pair") == [kind, 3] for kind in manual_report_types)
        )
        if key not in starts and (
            not entry
            or entry["blocked"]
            or entry["relation"] != "same_parents"
            or not entry["access"].get("any_of")
            or entry["access"].get("all_of")
            or entry["access"]["min_level"] != 1
            and not later_report
        ):
            if key in required:
                raise ValueError(f"Unverified admission for approved {families[key]} mission {key}")
            continue
        values = entry["access"]
        if current.get(str(key), values) != values:
            raise ValueError(f"Refusing to overwrite local admission {key}")
        result[str(key)] = values
    return result


def load_races(root):
    """Resolve the same profession selectors in every mounted locale.

    Args:
        root: Mounted resource catalog.

    Returns:
        Race selectors indexed by profession, including profession zero.

    Raises:
        ValueError: Profession or race declarations are missing or inconsistent.
    """
    tables = sorted((root / "UpdateResPackage/ResData").glob("*/Table/ProfessionConfig_Com_JD.txt"))
    if not tables:
        raise ValueError("Missing mounted profession table")
    jobs = read_starts(tables[0]).keys()
    if any(read_starts(path).keys() != jobs for path in tables[1:]):
        raise ValueError("Profession selectors disagree across locales")
    job_rows = localized_rows(root, "ProfessionConfig_Com", jobs, ("Race",), canonical_integers=True)
    races = {job: int(job_rows[job]["Race"]) for job in jobs}
    if any(race < 0 for race in races.values()):
        raise ValueError("Unexpected negative race selector")
    return races


def build_records(apk, schema, root, ids, policy, *, receipt_steps=None, graph=None):
    """Translate all independently verified references in one pass over the inputs.

    Args:
        apk: Operator-supplied offline build used for absent limit definitions.
        schema: Matching numeric declarations.
        root: Mounted CDN resources.
        ids: Complete authored mission selection.
        policy: Local resolutions for missing data.
        receipt_steps: Verified client operation by child mission, for offline review only.
        graph: Optional previously loaded mounted mission graph.

    Returns:
        Admission diagnostics and candidate fields indexed by mission.
    """
    graph = read_mission_links(root) if graph is None else graph
    receipt_steps = receipt_steps or {}
    incoming = predecessor_links(graph, ids)
    mounted = mounted_rows(root, schema, ids)
    decoded = load_tables(apk, schema, ("MisBase", "MisLimit"))
    bases, limits = (decoded[t][0] for t in ("MisBase", "MisLimit"))
    races = load_races(root)
    return {
        key: compile_gate(
            key,
            bases.get(key),
            mounted.get(key),
            limits.get(mounted.get(key, {}).get("LimitID")),
            graph,
            races,
            incoming.get(key, {}),
            policy,
            receipt_step=receipt_steps.get(key),
        )
        for key in sorted(ids)
    }


def admission_report(records, gates):
    """Keep admission counts and replay inputs identical across export commands.

    Args:
        records: Translated and held missions, keyed by source ID.
        gates: Gate selectors included in the resolved author balance.

    Returns:
        Diagnostics and individual test counts for the database replay.
    """
    candidates = {k: row["access"] for k, row in records.items() if not row["blocked"]}
    held = {k: row["blocked"] for k, row in records.items() if row["blocked"]}
    summary = {
        "missions": len(records),
        "translated": len(candidates),
        "held": len(held),
        "nontrivial": sum(values != {"min_level": 1} for values in candidates.values()),
        "synthetic_checks": sum(record.get("tests", 0) for record in records.values()),
        "blocked": Counter(reason for reasons in held.values() for reason in reasons),
        "relations": Counter(row.get("relation", "unknown") for row in records.values()),
        "local": Counter(reason for row in records.values() for reason in row.get("local", ())),
        "selected": sorted(map(int, gates)),
    }
    return {"summary": summary, "missions": records}


def export_plan(output, document, records, gates):
    """Write an independent review inventory and a narrowly enabled author balance.

    Args:
        output: New destination outside all mounted resources.
        document: Parsed source balance TOML, including comments.
        records: Complete diagnostics and admission candidates by mission ID.
        gates: Conditions explicitly selected for the runtime profile.

    Returns:
        Scope counts and selected runtime IDs.

    Raises:
        ValueError: Review output does not match the plan or fails round-trip validation.
    """
    original = BalancePlan.model_validate(document.unwrap())
    if set(records) != {key for goal in original.goals for key in goal.ids}:
        raise ValueError("Gate records must cover the entire balance plan")
    review = tomlkit.document()
    review.add(
        tomlkit.comment("Offline admission candidates. This is not a launch profile or a list of playable quests.")
    )
    review.add(tomlkit.comment("Apply ordinary conditions only after validating their handoff, role and history."))
    review["mode"] = "condition_review"
    candidates = {str(k): row["access"] for k, row in records.items() if not row["blocked"]}
    held = {str(k): row["blocked"] for k, row in records.items() if row["blocked"]}
    review["candidates"] = candidates
    review["held"] = held
    if gates:
        if "access" not in document:
            document.add(tomlkit.nl())
            document.add(tomlkit.comment("Additional server admission for reviewed local playtest families."))
            document.add(
                tomlkit.comment("References are cumulative with the journey and never bypass a required action.")
            )
            document["access"] = {}
        for key, gate in gates.items():
            if gate != candidates.get(key) or original.access.get(key, gate) != gate:
                raise ValueError(f"Unverified admission export for {key}")
            if key not in document["access"]:
                document["access"][key] = gate
    materialized = BalancePlan.model_validate(document.unwrap())
    if materialized != original.model_copy(update={"access": original.access | gates}):
        raise ValueError("Balance changed outside the selected admission fields")
    report = admission_report(records, gates)
    data = review.as_string()
    if tomllib.loads(data) != {"mode": "condition_review", "candidates": candidates, "held": held}:
        raise ValueError("Admission review failed its TOML round trip")
    output.mkdir()
    (output / "admission-review.toml").write_text(data, encoding="utf-8")
    (output / "balance.toml").write_text(document.as_string(), encoding="utf-8")
    (output / "admission-checks.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report["summary"]


def main(argv=None):
    """Compile admission families without reading a live database or granting rewards."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Local offline reference package")
    parser.add_argument("--schema", type=Path, required=True, help="Matching table declarations, or - for stdin")
    parser.add_argument("--catalog-root", type=Path, required=True, help="Mounted CDN resource root")
    parser.add_argument("--balance", type=Path, required=True, help="Commented objective and payout TOML")
    parser.add_argument("--policy", type=Path, required=True, help="Reviewed action families TOML")
    parser.add_argument(
        "--access-policy", type=Path, required=True, help="Optional reductions and explicitly selected families"
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for review and generated balance")
    args = parser.parse_args(argv)
    try:
        if args.output_dir.resolve().is_relative_to(args.catalog_root.resolve()) or args.output_dir.exists():
            raise ValueError("Choose a new directory outside the CDN")
        document = tomlkit.parse(args.balance.read_text(encoding="utf-8-sig"))
        plan = BalancePlan.model_validate(document.unwrap())
        ids = {key for goal in plan.goals for key in goal.ids}
        if len(ids) != sum(len(goal.ids) for goal in plan.goals):
            raise ValueError("Duplicate goal in admission inventory")
        settings = Admissions.model_validate(read_profile_document(args.policy))
        policy = GatePolicy.model_validate(read_profile_document(args.access_policy))
        schema = sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig")
        records = build_records(args.apk, schema, args.catalog_root, ids, policy)
        families = {
            int(k): "rescue" if v.escort else "private_walk"
            for k, v in settings.conditions.items()
            if v.escort or v.accept_in_arrival
        }
        selected = apply_gates(policy, families, records, plan.access, manual_report_types=settings.manual_report_types)
        summary = export_plan(args.output_dir, document, records, selected)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
