"""Compare quest-only progression bounds for composed server profiles."""

import argparse
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path

from attach_quest_dialogues import load_profile
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import parse_missions
from quest_access_paths import plan_history, prove
from quest_progression_routes import level_capacity
from quest_reward_replay import price_history
from quest_xp_budget import live_progression_bound
from quest_xp_supply import mission_numeric_gate, xp_profile_id


def trade_budget(cycle, models):
    """Price one full rotation, keeping its admission independent of its own rewards.

    Args:
        cycle: Resolved trade schedule with exact step prices and a daily quota.
        models: Creation models with ordinary level capacity and one-time XP bounds.

    Returns:
        Configured quota, payouts per variant and ordinary progression evidence for admission.
    """
    minimum = cycle.activity.minimum_level
    entries = {}
    for model, state in models.items():
        bound = state["quest_xp_bound"]
        if bound is None:
            reason = state["reason"]
        elif state["maximum"] < minimum:
            reason = "above_current_level_cap"
        else:
            reason = "ordinary_xp_possible" if bound["level"] >= minimum else "ordinary_xp_unproven"
        entries[model] = {
            "admission": reason,
            "experience_threshold": state["experience_thresholds"].get(minimum),
            "ordinary_quest_level_bound": bound["level"] if bound is not None else None,
        }
    variants = {
        variant.root_mission_id: {
            "experience": variant.total_experience,
            "silver": variant.total_silver,
            "turn_ins": len(variant.steps),
        }
        for variant in cycle.variants
    }
    return {
        "family_id": cycle.statistics_id,
        "calendar": cycle.policy.calendar,
        "minimum_level": minimum,
        "max_daily_starts": cycle.policy.max_daily_starts,
        "max_active_chains": cycle.policy.max_active_chains,
        "start_silver": cycle.policy.start_cost_silver,
        "mission_ids": sorted(cycle.mission_ids),
        "variants": variants,
        "consecutive_completed_days": len(variants),
        "full_rotation_experience": sum(row["experience"] for row in variants.values()),
        "full_rotation_silver": sum(row["silver"] for row in variants.values()),
        "models": entries,
    }


def profile_balance(missions, settings):
    """Measure one-time XP and possible turn-ins from level one for each creation model.

    The configured progression costs and positive prerequisites constrain the
    bound. A path need not be physically playable. Separate explicit choices
    cannot share rewards, while common negative conditions remain optimistic.
    """
    capacity = level_capacity(
        settings.get("progression"),
        settings.get("level_gate"),
        settings.get("starting_stats"),
        settings.get("creation_models"),
        missions,
    )
    for model, state in capacity["models"].items():
        state["quest_xp_bound"] = None
        if state["reason"] != "starting_stats_missing":
            state["quest_xp_bound"] = live_progression_bound(
                missions,
                state["experience_thresholds"],
                int(model.split(":")[0]),
                state["unconditional_level"],
                include_candidates=True,
            )
    result = {
        "scope": "Positive quest conditions and configured level costs. Excludes outside XP, repeated awards, "
        "conditional level changes, inventory, terrain and action availability.",
        "mission_ids": sorted(missions),
        **capacity,
    }
    if (cycle := settings.get("mission_trade")) is not None:
        result["recurring_trade"] = trade_budget(cycle, capacity["models"])
    return result


def compare_profiles(previous, current):
    """Find changes in mounted IDs, optimistic XP and possible missions per creation model."""
    before_ids, after_ids = set(previous["mission_ids"]), set(current["mission_ids"])
    before_recurring = set(previous.get("recurring_trade", {}).get("mission_ids", ()))
    after_recurring = set(current.get("recurring_trade", {}).get("mission_ids", ()))
    before_all, after_all = before_ids | before_recurring, after_ids | after_recurring
    before, after = previous["models"], current["models"]
    models = {}
    for model in sorted(before.keys() | after.keys()):
        old_bound = before.get(model, {}).get("quest_xp_bound")
        new_bound = after.get(model, {}).get("quest_xp_bound")
        old = set((old_bound or {}).get("candidate_missions", ()))
        new = set((new_bound or {}).get("candidate_missions", ()))
        old_limited = (old_bound or {}).get("search_limited", False)
        new_limited = (new_bound or {}).get("search_limited", False)
        models[model] = {
            "gained_candidates": sorted(new - old) if not old_limited else None,
            "lost_candidates": sorted(old - new) if not new_limited else None,
            "experience_delta": (
                new_bound["experience"] - old_bound["experience"]
                if old_bound and new_bound and not (old_limited or new_limited)
                else None
            ),
        }
    return {
        "added_missions": sorted(after_all - before_all),
        "removed_missions": sorted(before_all - after_all),
        "moved_to_recurring": sorted((before_ids - after_ids) & after_recurring),
        "moved_to_one_time": sorted((before_recurring - after_recurring) & after_ids),
        "models": models,
    }


def profile_gates(missions, stages=None, selections=None):
    """Project ordinary, optional and saved admission routes independently."""
    gates, alternatives, variants, refused = {}, {}, {}, {}
    stages, selections = stages or {}, selections or {}
    for key, mission in missions.items():
        minimum, jobs = mission_numeric_gate(mission)
        if jobs is not None and not jobs:
            refused[key] = "profession_conflict"
            continue
        access = mission.access or MissionAccess()
        required, excluded = set(access.all_of), set(access.excluded) | set(mission.excluded_missions)
        if mission.trade_prerequisite is not None:
            required.add(mission.trade_prerequisite.mission_id)
        if mission.copy_scene is not None:
            excluded.update(mission.copy_scene.excluded_missions)
        gate = MissionAccess(
            min_level=minimum,
            professions=tuple(sorted(jobs or ())),
            any_of=mission.prerequisites,
            all_of=tuple(sorted(required)),
            excluded=tuple(sorted(excluded)),
        )
        saved = stages.get(key) in (ACCEPTED, COMPLETED)
        if saved and mission.legacy_predecessor_id is not None and stages.get(mission.prerequisite_id) is None:
            gate = replace(gate, any_of=(mission.legacy_predecessor_id,))
        if saved and mission.legacy_admission is not None and all(stages.get(parent) != TURNED_IN for parent in gate.any_of):
            legacy = mission.legacy_admission.prerequisite_id
            if stages.get(legacy) == TURNED_IN:
                gate = replace(gate, any_of=(legacy,))
        if parent := mission.choice_prerequisite:
            chosen = selections.get(parent)
            if chosen is not None and chosen != key:
                refused[key] = "choice_selected_other_branch"
                continue
            siblings = set(missions[parent].choice or ()) - {key}
            chosen_gate = replace(
                gate,
                any_of=() if mission.choice_alternative else gate.any_of,
                all_of=tuple(sorted(required | {parent})),
                excluded=tuple(sorted(excluded | siblings)),
            )
            if mission.choice_alternative and chosen is None:
                gate = replace(gate, excluded=tuple(sorted(excluded | {parent})))
                if parent not in stages:
                    variants[key] = (gate, chosen_gate)
            elif not saved or chosen == key:
                gate = chosen_gate
            else:
                gate = replace(gate, any_of=())
        if mission.merge_choices:
            paid = [parent for parent in gate.any_of if stages.get(parent) == TURNED_IN]
            if paid and (len(paid) != 1 or selections.get(paid[0]) != key):
                refused[key] = "merge_choice_not_selected"
                continue
            if saved and not paid:
                gate = replace(gate, any_of=())
        gates[key] = gate
        if access.any_of:
            alternatives[key] = (access.any_of,)
    return gates, alternatives, variants, refused


def retained_slots(bag, holdings):
    """Count the minimum stacks occupied by retained items with known limits."""
    return sum((amount - 1) // bag.items[key].max_stack + 1 for key, amount in holdings.items() if amount > 0)


def path_resources(path, profession, bag):
    """Price configured receipts in order and mark actions beyond the fixed quest rule."""
    prices, rules = {}, {}
    unpriced = {}
    for mission in path:
        key = mission.mission_id
        action = {}
        if mission.item_operation is not None:
            action["item_operation"] = mission.item_operation.model_dump(exclude_none=True)
        if mission.pay_silver is not None:
            action["pay_silver"] = mission.pay_silver
        if mission.refine_gear is not None:
            unpriced[key] = "refinement_requires_operation_evidence"
        if mission.airbus_prerequisite is not None:
            unpriced[key] = "airbus_requires_terminal_receipt"
        rules[key] = {"action": action}
        prices[key] = {
            "experience": mission.experience,
            "silver": mission.silver,
            "items": [{"item_id": item_id, "quantity": quantity} for item_id, quantity in mission.items],
            "profession_items": mission.profession_items,
        }
    report = price_history({"steps": list(prices), "profession": profession}, rules, prices, None)
    steps = report.pop("steps")
    unpriced.update(
        {step["mission_id"]: step["unpriced_item_operation"] for step in steps if "unpriced_item_operation" in step}
    )
    if bag is not None:
        used_items = set().union(
            *(step["grants"].keys() | step.get("entry_grants", {}).keys() | step["costs"].keys() for step in steps)
        )
        absent = used_items - bag.items.keys()
        if absent:
            return report | {"unpriced_actions": unpriced, "backpack": {"missing_catalog_items": sorted(absent)}}
        holdings = Counter(report["required_items"])
        peak = retained_slots(bag, holdings)
        for step in steps:
            holdings.update(step.get("entry_grants", {}))
            peak = max(peak, retained_slots(bag, holdings))
            holdings.subtract(step["costs"])
            holdings.update(step["grants"])
            peak = max(peak, retained_slots(bag, holdings))
        report["backpack"] = {"slots": bag.slots, "minimum_peak_slots_if_retained": peak}
    return report | {"unpriced_actions": unpriced}


def first_level_shortfall(steps, gates, thresholds):
    """Find the first level whose cost the preceding modeled rewards cannot cover."""
    earned = 0
    for step in steps:
        level = gates[step.mission_id].min_level
        required = thresholds[level]
        if earned < required:
            return {"mission_id": step.mission_id, "level": level, "required_xp": required, "preceding_xp": earned}
        earned += step.experience
    return None


def target_histories(missions, models, targets, bag=None, *, saved_states=None):
    """Trace serial admission witnesses at the modeled level and flag external actions."""
    histories = {}
    saved_states = saved_states or {}
    projection = None
    for model, state in models.items():
        profession = int(model.split(":")[0])
        bound = state["quest_xp_bound"]
        snapshot = saved_states.get(model)
        stages = dict(snapshot["stages"]) if snapshot else {
            key: COMPLETED if quest.complete_on_accept else ACCEPTED
            for key, quest in missions.items() if profession in quest.start_professions
        }
        if snapshot or stages or projection is None:
            gates, alternatives, variants, refused = profile_gates(missions, stages, snapshot.get("choices") if snapshot else None)
            if not snapshot and not stages:
                projection = gates, alternatives, variants, refused
        else:
            gates, alternatives, variants, refused = projection
        histories[model] = rows = {}
        for key in targets:
            if key not in missions or key in refused or bound is None:
                reason = (
                    "not_configured"
                    if key not in missions
                    else refused[key]
                    if key in refused
                    else state["reason"]
                )
                rows[key] = {"reason": reason}
                continue
            path = plan_history(
                gates, key, profession, bound["level"], additional_choices=alternatives,
                initial_stages=stages, variants=variants,
            )
            if path.reason:
                rows[key] = {"reason": path.reason, "unresolved_parents": list(path.missing)}
                continue
            steps = [missions[stage] for stage in path.steps]
            minimum = prove(
                gates, path.steps, profession, additional_choices=alternatives, initial_stages=stages, variants=variants,
            )
            thresholds = state["experience_thresholds"]
            rows[key] = {
                "minimum_level": minimum,
                "experience_threshold": thresholds[minimum],
                "turn_ins": list(path.steps),
                "scene_classes": [step.scene_class for step in steps],
                "client_accepts": {
                    step.mission_id: step.client_accept.logic_id for step in steps if step.client_accept
                },
                "automatic_follow_ups": {
                    step.mission_id: step.auto_accept_next for step in steps if step.auto_accept_next
                },
                "first_unfunded_level": first_level_shortfall(steps, gates, thresholds),
                "resource_estimate": path_resources(steps, profession, bag),
            }
    return {
        "scope": "Serial admission conditions at the optimistic level and fixed quest payouts. Real actions, XP, "
        "external costs, item binding and inventory state need independent evidence.",
        "models": histories,
    }


def read_balance(paths, targets=()):
    """Resolve launch documents exactly as loaded and identify the audited profile."""
    with redirect_stdout(sys.stderr):
        _, scene, settings = load_profile(paths)
    missions = parse_missions(settings.get("quest") or None)
    result = {"profile_id": xp_profile_id(scene, settings), **profile_balance(missions, settings)}
    if targets:
        result["target_histories"] = target_histories(
            missions, result["models"], targets, parse_bag(settings.get("bag"))
        )
    return result


@cache_catalog_reads()
def main(argv=None):
    """Print the composed profile audit and, optionally, the difference to an earlier profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, action="append", required=True, help="Current launch document in order")
    parser.add_argument("--baseline-profile", type=Path, action="append", help="Previous launch document in order")
    parser.add_argument("--target", type=int, action="append", default=[], help="Quest ID for an admission witness")
    args = parser.parse_args(argv)
    if any(key <= 0 for key in args.target):
        parser.error("--target requires a positive quest ID")
    try:
        report = read_balance(args.profile, args.target)
        if args.baseline_profile:
            baseline = read_balance(args.baseline_profile, args.target)
            report["comparison"] = {"baseline_profile_id": baseline["profile_id"], **compare_profiles(baseline, report)}
            if args.target:
                report["comparison"]["baseline_target_histories"] = baseline["target_histories"]
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
