"""Inventory repeatable mission families against numeric sources and authored policies."""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from audit_mission_limits import fields_positive, limit_fields, load_tables, mounted_rows
from compile_quest_access import GatePolicy, compile_gate
from compile_quest_balance import BalancePlan
from pydantic import Field, model_validator

from pwm.config.base import Model, Name, read_profile_document
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
)
from pwm.config.mission_trades import read_trade_sources
from pwm.config.profile_fields import Id


class ActivityReference(Model):
    """Record the reviewed activity link and its exact numeric identity."""

    id: Id
    min_level: Id
    type_id: Id
    enter_rule_id: Annotated[int, Field(ge=-1)]
    unlock_id: Annotated[int, Field(ge=-1)] | None = None
    form: Annotated[int, Field(ge=0)] | None = None
    open_type: Annotated[int, Field(ge=-1)] | None = None


class RepeatFamily(Model):
    """Describe one reviewed repeatable family without activating its mechanics."""

    name: Name
    layout: Literal["sequence", "pool", "independent"]
    variants: Annotated[list[list[Id]], Field(min_length=1)]
    mechanics: dict[str, list[Name]]
    sequence_goals: list[Name] | None = None
    route_source: Literal["npc_exchange"] | None = None
    eligibility_source: Literal["mentor_apprentice"] | None = None
    existing_action_candidates: dict[Name, Name] = Field(default_factory=dict)
    period: Literal["daily", "seasonal", "unknown"] = "unknown"
    period_source: Literal["activity", "objective_text", "base_description", "unconfirmed"] = "unconfirmed"
    activity: ActivityReference | None = None
    quota: Id | None = None
    quota_scope: Literal["stages", "completions"] | None = None
    quota_source: Name | None = None
    selection: Literal["one_variant_per_period", "unknown"] = "unknown"
    requirements: Annotated[list[Name], Field(min_length=1)]

    @model_validator(mode="after")
    def consistent(self):
        """Reject incompatible cycle settings, repeated IDs and incoherent layouts."""
        ids = [key for group in self.variants for key in group]
        if (
            any(not group for group in self.variants)
            or len(ids) != len(set(ids))
            or not self.mechanics
            or any(not re.fullmatch(r"[1-9]\d*:[1-9]\d*", pair) or not goals for pair, goals in self.mechanics.items())
            or (self.layout == "sequence" and any(len(group) < 2 for group in self.variants))
            or (self.route_source is not None and self.layout != "sequence")
            or not self.existing_action_candidates.keys()
            <= {goal for goals in self.mechanics.values() for goal in goals}
            or (self.selection == "one_variant_per_period" and self.period != "daily")
            or (
                self.sequence_goals is not None
                and (
                    self.layout != "sequence" or any(len(group) != len(self.sequence_goals) for group in self.variants)
                )
            )
            or (self.period_source == "activity") != (self.activity is not None)
            or (self.period_source != "unconfirmed" and self.period != "daily")
            or (self.period == "daily" and self.period_source == "unconfirmed")
            or len({self.quota is None, self.quota_scope is None, self.quota_source is None}) != 1
            or (self.quota is not None and self.period != "daily")
            or (
                self.quota_scope == "stages"
                and self.selection == "one_variant_per_period"
                and (self.layout != "sequence" or any(len(group) != self.quota for group in self.variants))
            )
            or len(self.requirements) != len(set(self.requirements))
        ):
            raise ValueError(f"Inconsistent repeat family {self.name}")
        return self


class RepeatPolicy(Model):
    """Keep the policy inventory disjoint by family, variant and mission."""

    families: Annotated[list[RepeatFamily], Field(min_length=1)]

    @model_validator(mode="after")
    def distinct(self):
        """Prevent a repeatable mission from consuming two family quotas."""
        names = [family.name for family in self.families]
        ids = [key for family in self.families for group in family.variants for key in group]
        activity_ids = [family.activity.id for family in self.families if family.activity]
        if len(set(names)) != len(names) or len(set(ids)) != len(ids) or len(set(activity_ids)) != len(activity_ids):
            raise ValueError("Repeat families, missions and activity references must be distinct")
        return self


DAILY_LABELS = {
    "CN": ("每天", "凌晨4点", "全天"),
    "EN": ("Every Day", "4AM", "All Day"),
    "ES": ("Cada día", "4AM", "Todo el día"),
    "FR": ("Quotidien", "4 h", "Tte la journée"),
    "GER": ("Jeden Tag", "4 Uhr", "Ganztägig"),
    "KR": ("매일", "0.166666667", "24시간"),
    "PT": ("Todo dia", "4AM", "Dia Todo"),
}
DAILY_WORDS = {
    "CN": "每天",
    "EN": "every day",
    "ES": "todos los días",
    "FR": "journalières",
    "GER": "jeden Tag",
    "KR": "매일",
    "PT": "todo dia",
}


def selected_rows(path, ids, fields):
    """Read only complete unique selected rows from a table, without exporting their text."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        if any((reader.fieldnames or []).count(field) != 1 for field in ("Id", *fields)):
            return {}
        rows = {}
        duplicates = set()
        for row in reader:
            raw = row["Id"] or ""
            if not raw.isdecimal() or (key := int(raw)) not in ids:
                continue
            if key in rows or None in row or any(row[field] is None for field in fields):
                duplicates.add(key)
            rows[key] = row
        return {key: row for key, row in rows.items() if key not in duplicates}


def read_activity_evidence(root, policy):
    """Check every activity reference and daily schedule against all mounted locales.

    Args:
        root: Mounted numeric resource tree.
        policy: Authored family references and expected activity identity.

    Returns:
        Activity IDs mapped to diagnostic reasons, empty only on agreement.
    """
    refs = {family.activity.id: family.activity for family in policy.families if family.activity}
    if not refs:
        return {}
    result = {key: set() for key in refs}
    directory = root / "UpdateResPackage/ResData"
    languages = {path.parent.parent.name for path in directory.glob("*/Table/MisBase_JD.txt")}
    paths = {path.parent.parent.name: path for path in directory.glob("*/Table/ActivityInfo_JD.txt")}
    if not languages or set(paths) != languages:
        return {key: ["activity_locale"] for key in refs}
    basic = ("JionLevel", "Type", "ActivityEnterRuleID")
    optional = {"UnlockNewFunctionID": "unlock_id", "ActivityFormEnum": "form", "ActivityOpenType": "open_type"}
    schedule = ("ActivityOpenDate", "ActivityResetTime", "ActivityTime")
    fields = (
        *basic,
        *[field for field, attr in optional.items() if any(getattr(ref, attr) is not None for ref in refs.values())],
        *schedule,
    )
    for language, path in paths.items():
        rows = selected_rows(path, refs.keys(), fields)
        for key, ref in refs.items():
            row = rows.get(key)
            if row is None:
                result[key].add("activity_missing")
                continue
            expected = dict(zip(basic, (ref.min_level, ref.type_id, ref.enter_rule_id), strict=True))
            expected.update(
                {field: value for field, attr in optional.items() if (value := getattr(ref, attr)) is not None}
            )
            if any(row[field] != str(value) for field, value in expected.items()):
                result[key].add("activity_identity")
            if tuple(row[field].strip() for field in schedule) != DAILY_LABELS.get(language):
                result[key].add("activity_schedule")
    return {key: sorted(reasons) for key, reasons in result.items()}


def read_daily_narrative(root, policy):
    """Check generic daily wording without inferring an exact reset or exporting text."""
    directory = root / "UpdateResPackage/ResData"
    languages = {path.parent.parent.name for path in directory.glob("*/Table/MisBase_JD.txt")}
    verified = set()
    for source, table, column in (
        ("objective_text", "MisDictionary", "MainUIDec"),
        ("base_description", "MisBase", "Desc"),
    ):
        ids = {
            key
            for family in policy.families
            if family.period_source == source
            for group in family.variants
            for key in group
        }
        paths = {path.parent.parent.name: path for path in directory.glob(f"*/Table/{table}_JD.txt")}
        if not ids or not languages or paths.keys() != languages:
            continue
        for language, path in paths.items():
            word = "日常" if source == "base_description" else DAILY_WORDS.get(language, "")
            rows = selected_rows(path, ids, (column,))
            ids &= {key for key, row in rows.items() if word and word.casefold() in row[column].casefold()}
        verified.update(ids)
    return verified


def read_mentor_task_evidence(root, policy):
    """Preserve numeric teaching gates and distinguish partial locale coverage.

    Args:
        root: Mounted numeric resource tree.
        policy: Families with an explicit mentor task source.

    Returns:
        Teaching metadata by selected mission ID with diagnostic reasons.
    """
    ids = {
        key
        for family in policy.families
        if family.eligibility_source == "mentor_apprentice"
        for group in family.variants
        for key in group
    }
    if not ids:
        return {}
    directory = root / "UpdateResPackage/ResData"
    languages = {path.parent.parent.name for path in directory.glob("*/Table/MisBase_JD.txt")}
    paths = {path.parent.parent.name: path for path in directory.glob("*/Table/MentorApprenticeTask_JD.txt")}
    fields = ("UnlockTeachingLevel", "Type", "UnlockLevel")
    evidence = {key: {} for key in ids}
    for language, path in paths.items():
        for key, row in selected_rows(path, ids, fields).items():
            try:
                values = tuple(int(row[field]) for field in fields)
            except ValueError:
                continue
            if values[0] < 1 or values[1] < 0 or values[2] == 0 or values[2] < -1:
                continue
            evidence[key][language] = values
    records = {}
    for key, variants in evidence.items():
        blockers = []
        agreed = len(set(variants.values())) == 1
        if not variants:
            blockers.append("mentor_task_missing")
        elif not agreed:
            blockers.append("mentor_task_mismatch")
        if not languages or variants.keys() != languages:
            blockers.append("mentor_task_incomplete_locales")
        record = {
            "source": "MentorApprenticeTask",
            "verified": not blockers,
            "available_values_agree": agreed,
            "blocked": blockers,
            "locales": sorted(variants),
            "missing_locales": sorted(languages - variants.keys()),
        }
        if agreed:
            record.update(
                zip(("unlock_teaching_level", "task_type", "unlock_level"), next(iter(variants.values())), strict=True)
            )
        records[key] = record
    return records


def period_facts(key, family, activities, narrative, blocked):
    """Return evidenced cadence and explicitly sourced local selection rules."""
    period = {"unit": family.period, "source": family.period_source, "verified": False, "timezone": "unconfirmed"}
    if family.activity:
        activity = family.activity
        period["activity_id"] = activity.id
        period["activity_link_source"] = "quest-repeat.toml"
        reasons = activities.get(activity.id, ["activity_missing"])
        blocked.update(reasons)
        if not reasons:
            period.update(verified=True, reset_hour=4, activity_min_level=activity.min_level)
            period["activity_reference"] = activity.model_dump(exclude_none=True)
            blocked.add("reset_timezone_unverified")
    elif family.period_source in ("objective_text", "base_description"):
        period["verified"] = key in narrative
    if not period["verified"]:
        blocked.add("period_unverified")
    if "reset_hour" not in period:
        blocked.add("reset_time_unverified")
    if family.quota is None:
        blocked.add("quota_unverified")
    else:
        period.update(
            quota=family.quota,
            quota_scope=family.quota_scope,
            quota_source=family.quota_source,
            quota_provenance="local_review",
        )
    if family.selection == "unknown":
        blocked.add("selection_unverified")
    else:
        period.update(selection=family.selection, selection_source="quest-repeat.toml")
    return period


def limit_facts(limit):
    """Preserve the exact level and all positive prerequisite lists without flattening them."""
    if not limit:
        return {}
    return {
        "id": limit.get("m_Id"),
        "is_loop": limit.get("m_IsLoop"),
        "min_level": limit.get("m_LowLevel"),
        **{
            name: [key for key in limit.get(field, ()) if key > 0]
            for name, field in (
                ("any_of", "m_PreMisIDOr"),
                ("all_of", "m_PreMisIDAnd"),
                ("excluded", "m_PreMisIDNot"),
            )
        },
        "additional_conditions": {
            name: value
            for name, value in limit_fields(limit).items()
            if name not in {"LowLevel", "IsLoop", "PreMisIDOr", "PreMisIDAnd", "PreMisIDNot"}
        },
    }


def trade_route_facts(family, group, step, routes, blocked):
    """Reuse verified exchange contacts and exact receipt ordering for this variant."""
    route = routes.get(group[0], {})
    steps = route.get("steps", [])
    if (
        route.get("reason", "missing") is not None
        or [entry.get("mission_id") for entry in steps] != group
        or route.get("statistics_id", -1) <= 0
        or any(
            entry.get("receipt_input") != index
            or entry.get("receipt_output") != (index + 1 if index + 1 < len(group) else None)
            for index, entry in enumerate(steps)
        )
        or set(route.get("equivalent_roots", ())) != {variant[0] for variant in family.variants}
        or (family.activity and (route.get("activity") or {}).get("activity_id") != family.activity.id)
    ):
        blocked.add("trade_route_unverified")
        return {"source": "mission_trades", "verified": False}
    entry = steps[step]
    return {
        "source": "mission_trades",
        "verified": True,
        "statistics_id": route.get("statistics_id"),
        "receipt_source": route.get("receipt_source"),
        "receipt_input": entry.get("receipt_input"),
        "receipt_output": entry.get("receipt_output"),
        "source_price": route.get("source_price"),
        "catalog_input_candidate": entry.get("catalog_input_candidate"),
        "catalog_output_candidate": entry.get("catalog_output_candidate"),
    }


def family_facts(key, position, goal, pair, outgoing, incoming, limit, activities, narrative, routes, mentors, blocked):
    """Verify one family position, its exact dependencies and available family sources."""
    family, variant, group, step = position
    record = dict(
        family=family.name,
        layout=family.layout,
        position={"variant": variant},
        policy_source="quest-repeat.toml",
        requirements=family.requirements,
        period=period_facts(key, family, activities, narrative, blocked),
    )
    allowed = family.mechanics.get(":".join(map(str, pair or ())), ())
    if not goal or goal.kind not in allowed or (family.sequence_goals and goal.kind != family.sequence_goals[step]):
        blocked.add("mechanic_mismatch")
    predecessor = group[step - 1] if family.layout == "sequence" and step > 0 else None
    successor = group[step + 1] if family.layout == "sequence" and step + 1 < len(group) else None
    if family.layout == "sequence":
        record["position"].update(step=step + 1, terminal=successor is None)
    if (
        incoming != ({predecessor: ["NextMisID0"]} if predecessor else {})
        or outgoing != ({"NextMisID0": successor} if successor else {})
        or limit.get("any_of") != ([predecessor] if predecessor else [])
        or limit.get("all_of")
        or limit.get("excluded")
    ):
        blocked.add("dependency_mismatch")
    if family.route_source == "npc_exchange":
        record["trade_route"] = trade_route_facts(family, group, step, routes, blocked)
    if family.eligibility_source == "mentor_apprentice":
        evidence = mentors.get(key, {"verified": False, "blocked": ["mentor_task_missing"]})
        record["mentor_task"] = evidence
        blocked.update(evidence["blocked"])
    if goal and goal.kind in family.existing_action_candidates:
        record["existing_action_candidate"] = {
            "event": family.existing_action_candidates[goal.kind],
            "source": "quest-repeat.toml",
        }
    return record


def objective_facts(base, source, pair, goal, contact, count, timer, blocked):
    """Preserve mounted acceptance, objective and event semantics as numeric facts."""
    blocked.update(field for field in ("ScriptID", "EventTriggerID") if source.get(field, -1) > 0)
    if any(field not in source for field in ("ScriptID", "EventTriggerID")):
        blocked.add("action_reference_unverified")
    if any(value > 0 for value in base.get("m_LogicID", [])[1:]):
        blocked.add("secondary_logic")
    if source.get("AutoComit") != 0:
        blocked.add("automatic_commit_unverified")
    if source.get("AutoAccept") not in (0, 1):
        blocked.add("automatic_accept_unverified")
    if timer or (goal and goal.seconds):
        blocked.add("timer_unverified")
    if count is None:
        blocked.add("counter_unverified")
    elif goal and goal.counts and count != goal.counts:
        blocked.add("counter_mismatch")
    if not contact:
        blocked.add("missing_contacts")
    return dict(
        type_pair=list(pair) if pair else None,
        goal=goal.kind if goal else None,
        logic_ids=base.get("m_LogicID"),
        script_id=source.get("ScriptID"),
        event_id=source.get("EventTriggerID"),
        automatic={
            "accept": source.get("AutoAccept"),
            "commit": source.get("AutoComit"),
            "trigger": source.get("AutoAcceptTrigerType"),
        },
        counter={"mounted": count, "authored": goal.counts if goal else None},
        contacts={field: int(value) for field, value in contact.items() if "Pos" not in field or "Fly" in field},
    )


def reward_facts(base, goal, bonuses, payout_keys, blocked):
    """Report checked bonus metadata and separately authored payout candidates."""
    bonus_id = base.get("m_BonusID", -1)
    bonus = bonuses.get(bonus_id)
    reward = {
        "bonus_id": bonus_id,
        "reference_fields": sorted(fields_positive(bonus)) if bonus else [],
        "local_payout": goal.pay if goal and goal.pay in payout_keys else None,
        "local_payout_source": "quest-balance.toml",
    }
    if bonus_id > 0 and (not bonus or bonus.get("m_Id") != bonus_id):
        blocked.add("missing_bonus")
    elif not reward["reference_fields"]:
        blocked.add("reward_values_unconfirmed")
    if goal and goal.pay not in payout_keys:
        blocked.add("payout_missing")
    return reward


def inspect_repeats(
    *,
    policy,
    goals,
    payout_keys,
    bases,
    limits,
    bonuses,
    mounted,
    graph,
    contacts,
    counts,
    activities,
    narrative,
    timers=frozenset(),
    trade_routes=None,
    mentor_tasks=None,
):
    """Resolve every selected repeatable row into diagnostics, with no executable offers.

    Args:
        policy: Validated authored repeat-family settings.
        goals: Reviewed balance goals indexed by mission ID.
        payout_keys: Named local balance reward candidates.
        bases, limits, bonuses: Offline numeric tables of the matching revision.
        mounted: Localized numeric base rows.
        graph: Mounted mission links.
        contacts: Localized acceptance, target and report references.
        counts: Localized objective totals when all translations agree.
        activities: Activity reference diagnostics from the mounted snapshot.
        narrative: Mission IDs with verified daily narrative wording.
        timers: Mission IDs with a separately authored timed offer.
        trade_routes: Verified numeric exchange series by root mission ID.
        mentor_tasks: Numeric mentor task evidence including incomplete locales.

    Returns:
        All repeatable or stale-policy mission IDs and their facts and blockers.
    """
    positions = {
        key: (family, variant_index, group, step)
        for family in policy.families
        for variant_index, group in enumerate(family.variants, 1)
        for step, key in enumerate(group)
    }
    selected = {key for key in goals if limits.get(bases.get(key, {}).get("m_LimitID"), {}).get("m_IsLoop") == 1}
    selected.update(positions)
    incoming = predecessor_links(graph, selected)
    result = {}
    for key in sorted(selected):
        base = bases.get(key, {})
        limit = limits.get(base.get("m_LimitID"), {})
        goal = goals.get(key)
        pair = graph.get(key, (True, {}, None))[2]
        blocked = {"runtime_repeat_unimplemented"}
        record = {"runtime_ready": False, "reward_ready": False, "limit": limit_facts(limit)}
        gate = compile_gate(key, base, mounted.get(key), limit, graph, {}, set(incoming[key]), GatePolicy())
        blocked.update(set(gate["blocked"]) - {"IsLoop"})
        record["source_verified"] = (
            gate["blocked"] == ["IsLoop"] and limit.get("m_IsLoop") == 1 and not gate.get("duplicates")
        )
        if limit.get("m_IsLoop") != 1:
            blocked.add("not_repeatable")
        if gate.get("duplicates"):
            blocked.add("duplicate_dependency")
        if goal is None:
            blocked.add("missing_goal")
        if key not in positions:
            blocked.add("unclassified_repeat")
        else:
            record.update(
                family_facts(
                    key,
                    positions[key],
                    goal,
                    pair,
                    graph.get(key, (True, {}, None))[1],
                    incoming[key],
                    record["limit"],
                    activities,
                    narrative,
                    trade_routes or {},
                    mentor_tasks or {},
                    blocked,
                )
            )
        record.update(
            objective_facts(
                base, mounted.get(key, {}), pair, goal, contacts.get(key, {}), counts.get(key), key in timers, blocked
            )
        )
        record["reward"] = reward_facts(base, goal, bonuses, payout_keys, blocked)
        record["blocked"] = sorted(blocked)
        result[key] = record
    return result


def build_repeat_records(apk, schema, root, plan, policy):
    """Read the mounted and offline catalog once, then inspect repeatable families."""
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    if len(goals) != sum(len(goal.ids) for goal in plan.goals):
        raise ValueError("Duplicate balance goal")
    decoded = load_tables(apk, schema)
    bases, limits, bonuses = (decoded[table][0] for table in ("MisBase", "MisLimit", "MisBonus"))
    graph = read_mission_links(root)
    ids = {key for key in goals if limits.get(bases.get(key, {}).get("m_LimitID"), {}).get("m_IsLoop") == 1}
    ids.update(key for family in policy.families for group in family.variants for key in group)
    mounted = mounted_rows(root, schema, ids)
    extras = (
        localized_rows(root, "MisBase", mounted.keys(), ("AutoComit", "ScriptID"), canonical_integers=True)
        if mounted
        else {}
    )
    for key, row in extras.items():
        mounted[key].update({name: int(value) for name, value in row.items()})
    exchange_ids = {
        key
        for family in policy.families
        if family.route_source == "npc_exchange"
        for group in family.variants
        for key in group
    }
    return inspect_repeats(
        policy=policy,
        goals=goals,
        payout_keys=plan.payouts.keys(),
        bases=bases,
        limits=limits,
        bonuses=bonuses,
        mounted=mounted,
        graph=graph,
        contacts=read_mission_contacts(root, ids & mounted.keys()) if mounted else {},
        counts=progress_counts(root, ids),
        activities=read_activity_evidence(root, policy),
        narrative=read_daily_narrative(root, policy),
        timers={int(key) for key, offer in plan.offers.items() if offer.time_limit_seconds},
        trade_routes=read_trade_sources(root, exchange_ids, catalog=graph),
        mentor_tasks=read_mentor_task_evidence(root, policy),
    )


def summarize(records):
    """Count policies and refusals without treating any diagnostic as active gameplay."""
    return {
        "missions": len(records),
        "families": dict(Counter(row.get("family", "unclassified") for row in records.values())),
        "blocked": dict(Counter(reason for row in records.values() for reason in row["blocked"])),
        "source_verified": sum(row["source_verified"] for row in records.values()),
        "period_verified": sum(row.get("period", {}).get("verified", False) for row in records.values()),
        "activity_period_verified": sum("reset_hour" in row.get("period", {}) for row in records.values()),
        "trade_routes_verified": sum(row.get("trade_route", {}).get("verified", False) for row in records.values()),
        "bonus_references": sum(row["reward"]["bonus_id"] > 0 for row in records.values()),
        "nonempty_bonus_fields": sum(bool(row["reward"]["reference_fields"]) for row in records.values()),
        "runtime_ready": sum(row["runtime_ready"] for row in records.values()),
        "reward_ready": sum(row["reward_ready"] for row in records.values()),
    }


def main(argv=None):
    """Print repeat policy evidence as JSON; no game settings or database are changed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Offline comparison package")
    parser.add_argument("--schema", type=Path, required=True, help="Matching numeric declarations, or - for stdin")
    parser.add_argument("--catalog-root", type=Path, required=True, help="Mounted CDN resource root")
    parser.add_argument("--balance", type=Path, required=True, help="Authored objective and payout TOML")
    parser.add_argument("--policy", type=Path, required=True, help="Reviewed repeat-family policy TOML")
    args = parser.parse_args(argv)
    try:
        schema = sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig")
        plan = BalancePlan.model_validate(read_profile_document(args.balance))
        policy = RepeatPolicy.model_validate(read_profile_document(args.policy))
        records = build_repeat_records(args.apk, schema, args.catalog_root, plan, policy)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"summary": summarize(records), "missions": records}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
