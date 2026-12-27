"""Audit one-time authored and raw experience budgets without opening a game database."""

import argparse
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

from audit_mission_limits import (
    compare_base,
    fields_positive,
    load_tables,
    mounted_rows,
)
from build_global_quest_reward_profile import fixed_rewards
from compile_quest_access import GatePolicy, compile_gate, load_races
from compile_quest_balance import BalancePlan
from quest_progression_routes import level_capacity
from quest_xp_supply import (
    level_costs,
    mission_numeric_gate,
    read_xp_witnesses,
    verify_xp_supply,
)

from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import predecessor_links, read_mission_links
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db.missions import TURNED_IN
from pwm.game.global_missions import parse_missions

CAPS = (4, 59, 120, 165, 260, 599, 799)
MAX_QUEST_BRANCH_STATES = 1024


def level_for_budget(amount, costs):
    """Translate an optimistic once-only XP amount into its raw catalog upper bound."""
    if type(amount) is not int or amount < 0:
        raise ValueError("Expected a nonnegative experience budget")
    level = max(key for key, total in costs.items() if total <= amount)
    return {"level": level, "remainder": amount - costs[level], "catalog_ceiling": level == max(costs)}


def budget_inputs(mission):
    """List positive receipt dependencies used by the one-time XP projection.

    Args:
        mission: Mounted rule whose admission may involve another assignment.

    Returns:
        IDs tested by the projected admission, including menu and trade parents.
    """
    required = set(mission.prerequisites)
    if mission.access is not None:
        required.update(mission.access.all_of, mission.access.any_of)
    if mission.choice_prerequisite is not None:
        required.add(mission.choice_prerequisite)
    if mission.trade_prerequisite is not None:
        required.add(mission.trade_prerequisite.mission_id)
    return required


def budget_choices(eligible):
    """Find branches that can affect this profession's modeled progression.

    When two terminal alternatives have identical gates, completing the more
    valuable one preserves every downstream opportunity in the XP model. The
    other still belongs to the union of possible quests once either is reached.
    A choice with ordinary routes reserves a separate option for skipping the
    choice and keeping those routes available.

    Args:
        eligible: Profession-compatible mission and minimum level pairs by ID.

    Returns:
        Forced selections, remaining branches and the equivalent terminal candidates.
    """
    used = set()
    for mission, _ in eligible.values():
        used.update(budget_inputs(mission))
    selected, branches, equivalents = {}, {}, {}
    for key, (mission, _) in eligible.items():
        if not mission.choice:
            continue
        options = tuple(dict.fromkeys(child for child in mission.choice if child in eligible))
        if any(eligible[child][0].choice_alternative for child in options):
            branches[key] = (None, *options)
        elif len(options) == 1:
            selected[key] = options[0]
        elif len(options) == 2:
            left_id, right_id = options
            left, left_level = eligible[left_id]
            right, right_level = eligible[right_id]
            if not used.intersection(options) and (
                left_level == right_level
                and left.ready_for_ascension == right.ready_for_ascension
                and left.prerequisites == right.prerequisites
                and left.access == right.access
                and left.trade_prerequisite == right.trade_prerequisite
            ):
                chosen = max(options, key=lambda child: eligible[child][0].experience)
                selected[key] = chosen
                equivalents[chosen] = right_id if chosen == left_id else left_id
            else:
                branches[key] = options
    return selected, branches, equivalents


def settle_budget(eligible, chosen, branches, costs, profession, ceiling, *, prefix=None, relax=False):
    """Apply positive quest conditions until another reachable choice is needed.

    Until a group with ordinary routes has a decision, defer both the menu and
    its ordinary successors. Each resulting history can then use one menu
    answer or the ordinary routes without combining their rewards.

    Args:
        eligible: Profession-compatible mission and minimum level pairs by ID.
        chosen: Already selected branches keyed by the choice mission ID.
        branches: Unresolved branches and their compatible alternatives.
        costs: Cumulative XP thresholds by level.
        profession: Fixed profession of the modeled character.
        ceiling: Highest level allowed in this comparison.
        prefix: Settled parent history before resolving the next menu. Each
            child starts with a separate copy of the earned receipts.
        relax: Permit every menu answer and ignore exact ascension timing only
            to identify an upper set of possible dependencies.

    Returns:
        The saturated budget and the first choice that could advance this state.
    """
    optional_choices = {key for key, options in branches.items() if None in options}
    experience = prefix["experience"] if prefix else 0
    stages = dict.fromkeys(prefix["missions"], TURNED_IN) if prefix else {}
    while True:
        level = min(ceiling, level_for_budget(experience, costs)["level"])
        role = {"profession": profession, "level": level}
        ready, decision = [], None
        for key, (mission, minimum) in eligible.items():
            if key in stages or minimum > level:
                continue
            if (
                not relax
                and (boundary := mission.ready_for_ascension) is not None
                and (level != boundary or boundary + 1 not in costs or experience < costs[boundary + 1])
            ):
                continue
            if key in optional_choices and key in chosen and chosen[key] is None:
                continue
            owner = mission.choice_prerequisite
            selected_alternative = mission.choice_alternative and (
                owner in stages if relax else chosen.get(owner) is not None
            )
            ordinary_route = mission.choice_alternative and not selected_alternative
            if (
                owner is not None
                and not ordinary_route
                and (owner not in stages or (owner in chosen and chosen[owner] != key))
            ):
                continue
            if (
                not selected_alternative
                and mission.prerequisites
                and not any(parent in stages for parent in mission.prerequisites)
            ):
                continue
            if mission.trade_prerequisite is not None and mission.trade_prerequisite.mission_id not in stages:
                continue
            if mission.access and set(mission.access.reasons(role, stages)) - {"excluded"}:
                continue
            optional_choice = key if key in optional_choices else owner
            if (
                optional_choice in optional_choices
                and optional_choice not in chosen
                and (optional_choice in eligible or optional_choice in stages)
            ):
                if decision is None:
                    decision = optional_choice
            elif relax or owner is None or owner in chosen or ordinary_route:
                ready.append(key)
            elif owner in branches and decision is None:
                decision = owner
        if not ready:
            return {"experience": experience, "missions": list(stages), "level": level}, decision
        stages.update(dict.fromkeys(ready, TURNED_IN))
        experience += sum(eligible[key][0].experience for key in ready)


def independent_budgets(eligible, branches, costs, profession, ceiling, prefix):
    """Split menu histories only after proving that XP cannot couple the groups.

    Allowing every answer gives a superset for nonnegative awards. Never spend
    that projected XP. If a level or ascension check could still change, keep
    the joint search. Otherwise each remaining group depends only on its own
    receipts and the prefix already earned by every history.

    Args:
        eligible: Ordered mission and minimum level pairs for one profession.
        branches: Explicit menus whose outcomes have not been selected.
        costs: Cumulative XP thresholds by level.
        profession: The role's profession.
        ceiling: Last level available without a conditional change.
        prefix: Common history settled before the first decision.

    Returns:
        Ordered groups of missions whose possible payouts can be optimized separately.
    """
    if len(branches) < 2:
        return [eligible]
    upper, _ = settle_budget(eligible, {}, {}, costs, profession, ceiling, prefix=prefix, relax=True)
    possible = set(upper["missions"])
    remaining = possible.difference(prefix["missions"])
    if not remaining or any(
        eligible[key][1] > prefix["level"] or eligible[key][0].ready_for_ascension is not None for key in remaining
    ):
        return [eligible]

    edges = {key: set() for key in remaining}
    for key in remaining:
        for parent in budget_inputs(eligible[key][0]):
            if parent in remaining or (parent in branches and parent in possible):
                edges[key].add(parent)
                edges.setdefault(parent, set()).add(key)
    groups = []
    for key in sorted(remaining):
        if key not in edges:
            continue
        pending, group = [key], set()
        while pending:
            current = pending.pop()
            if current in edges:
                group.add(current)
                pending.extend(edges.pop(current))
        groups.append({item: eligible[item] for item in sorted(group & remaining)})
    return groups


def search_budgets(eligible, selected, branches, costs, profession, ceiling, candidates):
    """Find a one-time history using one shared state budget over independent menus.

    Args:
        eligible: Available missions with minimum levels.
        selected: Forced or safely merged selections.
        branches: Undecided choices with their allowed alternatives.
        costs: Cumulative XP per level.
        profession: Starting profession.
        ceiling: Maximum level allowed in this comparison.
        candidates: Set to receive visited IDs, or None to skip this accounting.

    Returns:
        The highest-paying history found, marked when exploration ran out of states.
    """
    prefix, owner = settle_budget(eligible, selected, branches, costs, profession, ceiling)
    if candidates is not None:
        candidates.update(prefix["missions"])
    if owner is None:
        return prefix
    remaining = MAX_QUEST_BRANCH_STATES
    for group in independent_budgets(eligible, branches, costs, profession, ceiling, prefix):
        pending = [(selected, prefix)]
        best = None
        while pending and remaining:
            remaining -= 1
            chosen, parent = pending.pop()
            result, owner = settle_budget(group, chosen, branches, costs, profession, ceiling, prefix=parent)
            if candidates is not None:
                candidates.update(result["missions"])
            if owner is not None:
                pending.extend((chosen | {owner: child}, result) for child in reversed(branches[owner]))
            elif best is None or result["experience"] > best["experience"]:
                best = result
        if pending:
            return {**(best or result), "search_limited": True}
        prefix = best
    return prefix


def live_progression_bound(missions, costs, profession, ceiling, *, include_candidates=False, include_order=False):
    """Bound one profession's quest XP without crediting its next level in advance.

    Every round starts with XP from earlier rounds. Explore explicit choices
    when at least one branch can proceed, with other alternatives still
    available for analysis. Ignore other negative constraints, inventory,
    terrain and actions as in the one-time positive projection.

    Args:
        missions: Current loaded mission profiles by ID.
        costs: Cumulative reference thresholds indexed by level.
        profession: Fixed profession of a new level-one role.
        ceiling: Maximum level allowed in this comparison.
        include_candidates: Include the union of possible IDs across the choices.
        include_order: Retain the winning branch in settlement order for replay.

    Returns:
        Highest modeled XP, its candidate IDs and level. If search_limited is
        present, the result covers only the visited choice states.
    """
    eligible = {}
    for key, mission in sorted(missions.items()):
        minimum, jobs = mission_numeric_gate(mission)
        if minimum <= ceiling and (jobs is None or profession in jobs):
            eligible[key] = mission, minimum
    selected, branches, equivalents = budget_choices(eligible)
    candidates = set() if include_candidates else None
    best = search_budgets(eligible, selected, branches, costs, profession, ceiling, candidates)
    if include_order:
        best["ordered_turn_ins"] = best["missions"]
    best["missions"] = sorted(best["missions"])
    if include_candidates:
        best["candidate_missions"] = sorted(candidates | {equivalents[key] for key in candidates & equivalents.keys()})
    return best


def partition_missions(baseline, live, pending):
    """Partition the union once, requiring the batch to describe all inactive baseline IDs.

    Args:
        baseline: Mission IDs in the authored balance.
        live: IDs parsed from the selected runtime profile.
        pending: Batch diagnostics keyed by canonical mission ID.

    Returns:
        Four disjoint sets: active baseline, draft, remaining baseline and external live.
    """
    baseline, live = set(baseline), set(live)
    inactive = baseline - live
    if set(pending) != {str(key) for key in inactive}:
        raise ValueError("Batch pending scope disagrees with balance and live profile")
    if any(
        not isinstance(row, dict) or "offer" not in row or not isinstance(row["offer"], (dict, type(None)))
        for row in pending.values()
    ):
        raise ValueError("Missing draft offer diagnostics")
    draft = {key for key in inactive if pending[str(key)]["offer"]}
    return {
        "baseline_active": baseline & live,
        "baseline_draft": draft,
        "baseline_other": inactive - draft,
        "live_outside_baseline": live - baseline,
    }


def authored_projections(planned, live):
    """Prefer the configured award for overlapping live IDs and keep the plan reference."""
    if any(type(x) is not int or x < 0 for x in (*planned.values(), *live.values())):
        raise ValueError("Invalid author experience projection")
    return {
        key: {
            "planned_xp": planned.get(key),
            "configured_xp": live.get(key),
            "author_once_xp": live[key] if key in live else planned[key],
        }
        for key in sorted(planned.keys() | live.keys())
    }


def reward_evidence(base, mounted, branches, bonus, kind):
    """Keep a matched raw reward reference separately from a fixed-reward candidate.

    Args:
        base: Decoded local MisBase numeric row.
        mounted: Localized numeric fields from the active CDN.
        branches: Mounted successor fields for the same mission.
        bonus: Referenced decoded MisBonus numeric row.
        kind: Author-defined objective family, if present.

    Returns:
        Numeric raw XP, provenance and an independent fixed-shape classification.
    """
    result = {
        "raw_xp": None,
        "fixed_candidate": False,
        "bonus_id": None,
        "source_verified": False,
        "reason": "source_mismatch",
    }
    if not base or not mounted or branches is None or compare_base(base, mounted, branches):
        return result
    bonus_id = base.get("m_BonusID")
    result.update(bonus_id=bonus_id, source_verified=True)
    if type(bonus_id) is int and bonus_id <= 0:
        return result | {"reason": "bonus_unreferenced"}
    if not bonus or bonus.get("m_Id") != bonus_id or type(bonus.get("m_Exp")) is not int:
        return result | {"reason": "bonus_unresolved"}
    result.update(raw_xp=bonus["m_Exp"], reason=None)
    if kind in ("reach_level", "cultivation_rank"):
        return result | {"reason": "milestone_no_advancement"}
    if any(bonus.get(f"m_{field}", 0) < 0 for field in ("Exp", "Money", "SkillSoul")):
        return result | {"reason": "negative_currency"}
    try:
        fixed_rewards(bonus_id, bonus)
    except (ValueError, KeyError):
        return result | {"reason": "conditional_or_invalid_reward"}
    if fields_positive(bonus) & {"BindYuanBao", "Sense", "TitleID"}:
        return result | {"reason": "additional_reward_fields"}
    return result | {"fixed_candidate": True}


def summarize(ids, records):
    """Count unique mission IDs, keeping raw, authored and fixed-candidate sums distinct."""
    rows = [records[key] for key in set(ids)]
    raw = [row["reward"]["raw_xp"] for row in rows if row["reward"]["raw_xp"] is not None]
    unreferenced = sum(row["reward"].get("reason") == "bonus_unreferenced" for row in rows)
    fixed = [
        row["reward"]["raw_xp"] for row in rows if row["reward"]["fixed_candidate"] and row["reward"]["raw_xp"] > 0
    ]
    return {
        "missions": len(rows),
        "configured_missions": sum(row["configured_xp"] is not None for row in rows),
        "configured_xp": sum(row["configured_xp"] or 0 for row in rows),
        "unconfigured_plan_xp": sum(row["author_once_xp"] for row in rows if row["configured_xp"] is None),
        "planned_reference_xp": sum(row["planned_xp"] or 0 for row in rows),
        "author_once_xp": sum(row["author_once_xp"] for row in rows),
        "raw_positive": sum(value > 0 for value in raw),
        "raw_zero": raw.count(0),
        "raw_negative": sum(value < 0 for value in raw),
        "base_sources_verified": sum(row["reward"].get("source_verified", False) for row in rows),
        "raw_unreferenced": unreferenced,
        "raw_unverified": len(rows) - len(raw) - unreferenced,
        "raw_reward_reasons": dict(
            Counter(
                row["reward"].get("reason") or ("fixed_candidate" if row["reward"]["fixed_candidate"] else "unresolved")
                for row in rows
            )
        ),
        "raw_positive_xp": sum(value for value in raw if value > 0),
        "raw_max": max(raw, default=None),
        "raw_fixed_positive_candidates": len(fixed),
        "raw_fixed_positive_candidate_xp": sum(fixed),
    }


def cohort(ids, records, cap, models, *, gate_name="admission"):
    """Bound the one-time funds after numeric level and profession filters only.

    History, mutually exclusive routes, cooldowns and real XP earning remain
    independent conditions. The union counts a mission once across all models.
    """
    models = sorted(models)
    permitted = {
        key: set(records[key][gate_name]["access"].get("professions", ()))
        for key in set(ids)
        if records[key][gate_name].get("verified")
        and not records[key][gate_name].get("blocked")
        and records[key][gate_name]["access"]["min_level"] <= cap
    }
    eligible = {
        f"{job}:{sex}": {key for key, jobs in permitted.items() if not jobs or job in jobs} for job, sex in models
    }
    union = set().union(*eligible.values())
    total = summarize(union, records)
    total["local_review_missions"] = sum(bool(records[key][gate_name].get("local")) for key in union)
    return {"any_model": total, "models": {key: summarize(values, records) for key, values in eligible.items()}}


def admission_evidence(key, base, mounted, limit, catalog, races, incoming, policy, audit):
    """Recompute an existing admission review against the same numeric source."""
    if not audit:
        return {"verified": False, "blocked": ["admission_audit_missing"]}
    review = compile_gate(key, base, mounted, limit, catalog, races, incoming, policy)
    fields = ("limit_id", "relation", "blocked", "local", "duplicates", "access")
    if any(review.get(field) != audit.get(field) for field in fields):
        return {"verified": False, "blocked": ["admission_audit_mismatch"]}
    return {"verified": True, **{field: review[field] for field in fields if field in review}}


def runtime_gate(mission):
    """Record configured role and level filters independently of the source audit."""
    minimum, eligible = mission_numeric_gate(mission)
    if eligible is not None and not eligible:
        return {"verified": False, "blocked": ["profession_conflict"]}
    return {
        "verified": True,
        "blocked": [],
        "access": {
            "min_level": minimum,
            "professions": sorted(eligible or ()),
        },
    }


def build_records(root, plan, live, decoded, schema, policy, checks):
    """Read unique mission records and compare their mounted references and actual awards."""
    goals, planned = {}, {}
    for goal in plan.goals:
        for key in goal.ids:
            if key in goals:
                raise ValueError(f"Duplicate authored goal {key}")
            goals[key] = goal.kind
            planned[key] = plan.payouts[goal.pay].experience
    amounts = authored_projections(planned, {key: mission.experience for key, mission in live.items()})
    bases, limits, bonuses = (decoded[table][0] for table in ("MisBase", "MisLimit", "MisBonus"))
    catalog = read_mission_links(root)
    incoming, races = predecessor_links(catalog, amounts.keys()), load_races(root)
    mounted = mounted_rows(root, schema, amounts.keys())
    records = {}
    for key, author in amounts.items():
        base, row = bases.get(key, {}), mounted.get(key)
        branches = catalog[key][1] if key in catalog else None
        kind = goals.get(key)
        if kind is None and key in live and live[key].reach_level is not None:
            kind = "reach_level"
        reward = reward_evidence(base, row, branches, bonuses.get(base.get("m_BonusID")), kind)
        admission = admission_evidence(
            key,
            base,
            row,
            limits.get(base.get("m_LimitID")),
            catalog,
            races,
            incoming[key],
            policy,
            checks.get(str(key)),
        )
        runtime = runtime_gate(live[key]) if key in live else {"verified": False}
        records[key] = author | {
            "goal": goals.get(key),
            "reward": reward,
            "admission": admission,
            "runtime_gate": runtime,
        }
    return planned, records


def objective_cohort(report, cap, baseline, records):
    """Summarize previously verified rank and level threshold evidence at the selected cap."""
    if report is None:
        return None
    ranks, levels = report["rank_routes"], report["level_routes"]
    expected_ranks = {str(key) for key in baseline if records[key]["goal"] == "cultivation_rank"}
    expected_levels = {str(key) for key in baseline if records[key]["goal"] == "reach_level"}
    if set(ranks) != expected_ranks or set(levels) != expected_levels:
        raise ValueError("Progression report scope disagrees with the authored rank and level objectives")
    rank = [
        row
        for row in ranks.values()
        if row.get("required_role_level") is not None and row["required_role_level"] <= cap
    ]
    level = [
        row
        for row in levels.values()
        if row.get("reason") is None
        and row.get("role_progression", {}).get("target") is not None
        and row["role_progression"]["target"] <= cap
    ]
    return {
        "rank_missions": len(rank),
        "rank_author_routes": sum(bool(row["author_mode"]) for row in rank),
        "level_missions": len(level),
        "level_queued": sum(bool(row.get("queued_offer")) for row in level),
    }


def economy_report(plan, live, records, pending, level_rows, settings, *, progression=None):
    """Combine disjoint XP funds, independent cap costs and role-specific projections."""
    groups = partition_missions(plan, live, pending)
    baseline, active = set(plan), set(live)
    union = baseline | active
    if set(records) != union:
        raise ValueError("Experience records do not cover the complete union")
    costs = level_costs(level_rows)
    if not set(CAPS) <= costs.keys():
        raise ValueError("LevelUp catalog lacks required comparison levels")
    totals = {name: summarize(keys, records) for name, keys in groups.items()}
    totals.update(
        baseline_total=summarize(baseline, records),
        live_total=summarize(active, records),
        union_total=summarize(union, records),
    )
    for row in totals.values():
        row["author_once_upper_level"] = level_for_budget(row["author_once_xp"], costs)
        row["raw_positive_upper_level"] = level_for_budget(row["raw_positive_xp"], costs)
    capacity = level_capacity(
        settings.get("progression"),
        settings.get("level_gate"),
        settings.get("starting_stats"),
        settings.get("creation_models"),
        live,
    )
    models = {tuple(map(int, key.split(":"))) for key in capacity["models"]}
    caps = {}
    for cap in CAPS:
        source_cohort = cohort(baseline, records, cap, models)
        live_cohort = cohort(active, records, cap, models, gate_name="runtime_gate")
        for scope in (source_cohort, live_cohort):
            for row in scope["models"].values():
                row["author_once_upper_level"] = level_for_budget(row["author_once_xp"], costs)
                row["raw_positive_upper_level"] = level_for_budget(row["raw_positive_xp"], costs)
        budgets = {
            "live_configured": totals["live_total"]["configured_xp"],
            "union_author": totals["union_total"]["author_once_xp"],
            "baseline_raw": totals["baseline_total"]["raw_positive_xp"],
            "baseline_level_and_profession_raw": source_cohort["any_model"]["raw_positive_xp"],
            "baseline_level_and_profession_author": source_cohort["any_model"]["author_once_xp"],
        }
        caps[cap] = {
            "raw_total_xp_to_level": costs[cap],
            "raw_xp_next_transition": level_rows[cap]["m_ExpNeed"],
            "baseline_admission_only": source_cohort,
            "live_runtime_level_only": live_cohort,
            "objectives": objective_cohort(progression, cap, baseline, records),
            "xp_shortfalls": {name: max(0, costs[cap] - budget) for name, budget in budgets.items()},
        }
    combat = (settings.get("combat") or {}).get("targets", ())
    admission_records = [records[key]["admission"] for key in baseline]
    source_milestones = [
        records[key]["reward"]["raw_xp"]
        for key in baseline
        if records[key]["goal"] in ("reach_level", "cultivation_rank")
    ]
    return {
        "scope": "Independent one-time upper bounds. History, repeatability, conflicts and earned XP remain unverified.",
        "level_source": {
            "table": "LevelUp.JD",
            "rows": len(level_rows),
            "maximum_catalog_level": max(costs),
            "minimum_transition_xp": min(row["m_ExpNeed"] for row in level_rows.values()),
            "maximum_transition_xp": max(row["m_ExpNeed"] for row in level_rows.values()),
        },
        "totals": totals,
        "membership": {name: sorted(keys) for name, keys in groups.items()},
        "caps": caps,
        "configured_capacity": capacity,
        "admission_review": {
            "verified": sum(bool(row.get("verified")) for row in admission_records),
            "clear": sum(bool(row.get("verified")) and not row.get("blocked") for row in admission_records),
            "local_review": sum(bool(row.get("local")) for row in admission_records),
            "clear_local_review": sum(
                bool(row.get("local")) and bool(row.get("verified")) and not row.get("blocked")
                for row in admission_records
            ),
            "blockers": dict(Counter(reason for row in admission_records for reason in row.get("blocked", ()))),
        },
        "raw_positive_milestones": {
            "missions": sum(value is not None and value > 0 for value in source_milestones),
            "xp": sum(value for value in source_milestones if value is not None and value > 0),
        },
        "combat": {
            "targets": len(combat),
            "positive_targets": sum(row.get("experience", 0) > 0 for row in combat),
            "one_kill_each_xp": sum(row.get("experience", 0) for row in combat),
        },
        "missions": records,
    }


def main(argv=None):
    """Print a reproducible catalog and author XP review as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Matching offline reference package")
    parser.add_argument("--schema", type=Path, required=True, help="Matching numeric declarations, or - for stdin")
    parser.add_argument("--balance", type=Path, required=True, help="Authored balance TOML")
    parser.add_argument("--batch", type=Path, required=True, help="Batch pending diagnostics JSON")
    parser.add_argument("--admission-checks", type=Path, required=True, help="Existing admission audit JSON")
    parser.add_argument("--admission-policy", type=Path, required=True, help="Matching local admission review policy")
    parser.add_argument(
        "--profile", type=Path, required=True, action="append", help="Resolved game profile in load order"
    )
    parser.add_argument("--progression-report", type=Path, help="Optional independent rank and level route diagnostics")
    parser.add_argument(
        "--xp-witness-log", type=Path, action="append", default=[], help="Natural career acceptance logs"
    )
    args = parser.parse_args(argv)
    try:
        schema = sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig")
        plan = BalancePlan.model_validate(read_profile_document(args.balance))
        policy = GatePolicy.model_validate(read_profile_document(args.admission_policy))
        with redirect_stdout(sys.stderr):
            _, options = parse_options(
                [],
                database=":memory:",
                api_port=0,
                game_port=0,
                allow_registration=False,
                require_game=True,
                scenario=resolve_scenario(ConfigFiles.load(args.profile)),
            )
            root = options.game_profession_cdn_root
            if root is None:
                raise ValueError("Missing mounted progression catalog")
            primary, settings = game_options(options)
            missions = parse_missions(settings.get("quest") or None)
            decoded = load_tables(args.apk, schema, ("MisBase", "MisLimit", "MisBonus", "LevelUp"))
            planned, records = build_records(
                root, plan, missions, decoded, schema, policy, read_json_profile(args.admission_checks)["missions"]
            )
            report = economy_report(
                planned,
                missions,
                records,
                read_json_profile(args.batch)["pending"],
                decoded["LevelUp"][0],
                settings,
                progression=read_json_profile(args.progression_report) if args.progression_report else None,
            )
            if args.xp_witness_log:
                report["live_verified_supply"] = verify_xp_supply(
                    primary, settings, decoded["LevelUp"][0], read_xp_witnesses(args.xp_witness_log)
                )
            costs = level_costs(decoded["LevelUp"][0])
            report["live_positive_bound"] = {
                "scope": "Quest XP only, using reference level costs. Excludes outside XP, repeated awards and paid progression. Ignores negative side conditions, items, geography and actions.",
                "models": {
                    model: {
                        "profile_cap": live_progression_bound(
                            missions, costs, int(model.split(":")[0]), state["maximum"]
                        ),
                        "catalog_cap": live_progression_bound(missions, costs, int(model.split(":")[0]), max(costs)),
                    }
                    for model, state in report["configured_capacity"]["models"].items()
                    if state["reason"] != "starting_stats_missing"
                },
            }
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
