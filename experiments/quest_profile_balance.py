"""Compare quest-only progression bounds for composed server profiles."""

import argparse
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from acceptance_navigation import cache_route_searches
from attach_quest_dialogues import load_profile
from quest_access_paths import plan_history, prove
from quest_craft_quote import quote_craft
from quest_profile_funding import funded_history
from quest_profile_routes import (
    changed_rules,
    combat_by_mission,
    dependent_missions,
    guild_base_route,
    saved_admission,
    trace_route,
)
from quest_progression_routes import level_capacity
from quest_purchase_quote import PurchaseContext, quote_purchase
from quest_reward_replay import price_history
from quest_xp_budget import live_progression_bound
from quest_xp_supply import mission_numeric_gate, profile_digest, xp_profile_id

from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.craft import complete_craft
from pwm.config.documents import ConfigFiles
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.config.mission_trade_cycle import TradeHistory, entry_offer
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_craft import parse_craft, starting_skill_levels
from pwm.game.global_game import starting_routes, valid_position
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import parse_missions
from pwm.game.global_shop import MAX_BALANCE, parse_shop
from pwm.game.global_world_time import DAY_SECONDS, calendar, day_offset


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


def profile_balance(missions, settings, *, include_order=False, selected_models=()):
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
    if selected_models:
        capacity["models"] = {key: model for key, model in capacity["models"].items() if key in selected_models}
    computed = {}
    for model, state in capacity["models"].items():
        state["quest_xp_bound"] = None
        if state["reason"] != "starting_stats_missing":
            profession = int(model.split(":")[0])
            thresholds = state["experience_thresholds"]
            level = state["unconditional_level"]
            index = profession, level, tuple(thresholds.items())
            if index not in computed:
                computed[index] = live_progression_bound(
                    missions, thresholds, profession, level, include_candidates=True, include_order=include_order,
                )
            state["quest_xp_bound"] = computed[index]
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


def profile_gates(missions, stages=None, selections=None, *, paid_trade_steps=(), blocked_offers=None):
    """Project ordinary, optional and saved admission routes independently.

    An unavailable offer prevents new acceptance and leaves saved payouts
    available as evidence for later assignments.

    Args:
        missions: Mounted assignments by ID.
        stages: Stored ordinary quest stages.
        selections: Stored branch decisions by parent ID.
        paid_trade_steps: Pairs of Trade family and paid mission.
        blocked_offers: Closed or unresolved offers mapped to their reason.

    Returns:
        The primary gates, additional requirements, variants and refusal reasons.
    """
    gates, alternatives, variants, refused = {}, {}, {}, {}
    stages, selections = stages or {}, selections or {}
    blocked_offers = blocked_offers or {}
    for key, mission in missions.items():
        if key in blocked_offers and stages.get(key) != TURNED_IN:
            refused[key] = blocked_offers[key]
            continue
        minimum, jobs = mission_numeric_gate(mission)
        if jobs is not None and not jobs:
            refused[key] = "profession_conflict"
            continue
        access = mission.access or MissionAccess()
        required, excluded = set(access.all_of), set(access.excluded) | set(mission.excluded_missions)
        if (trade := mission.trade_prerequisite) is not None and (trade.family_id, trade.mission_id) not in paid_trade_steps:
            required.add(trade.mission_id)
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
        if prior := saved_admission(mission, stages):
            gate = replace(gate, any_of=(prior.prerequisite_id,))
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


def item_flows(step):
    """Replay the configured inventory mutation at each stage of the receipt."""
    debits = step.get("silver_debits", {})
    for flow in step.get("pickup_before_acceptance", ()):
        yield "pickup", 0, flow["costs"], flow["grants"]
    yield "acceptance", debits.get("acceptance", 0), step.get("entry_costs", {}), step.get("entry_grants", {})
    for flow in step.get("pickup_at_objective", ()):
        yield "pickup", 0, flow["costs"], flow["grants"]
    yield "activity", debits.get("activity", 0), step.get("event_costs", {}), step.get("event_grants", {})
    yield "turn_in", debits.get("turn_in", 0), step["costs"], step["grants"]


def settlement_ledger(steps, silver):
    """Describe each modeled payout from this starting wallet and its preceding XP."""
    experience = 0
    ledger = []
    for step in steps:
        ledger.append(step | {"experience_before": experience, "silver_before": silver})
        experience += step["experience"]
        if silver is not None:
            silver += step["silver"] - step["fee"]
    return ledger


def first_resource_shortfall(steps, snapshot, bag):
    """Find the first blocked payment or inventory action and preserve its opening stock.

    Check room for a native silver reward only after earlier debits and before
    the mission's turn-in inventory mutations.

    Args:
        steps: Ordered admission, action and payout records.
        snapshot: Initial items and optional silver balance.
        bag: Optional catalog for stack capacity checks.

    Returns:
        Deficit and phase, both None on success, plus remaining silver and stock.
    """
    silver = snapshot.get("silver")
    inventory = Counter(snapshot.get("items", {}))
    for step in steps:
        key = step["mission_id"]
        for phase, fee, costs, grants in item_flows(step):
            if silver is not None:
                if silver < fee:
                    return {"mission_id": key, "kind": "silver", "need": fee, "available": silver}, phase, silver, inventory
                silver -= fee
                if phase == "turn_in" and step["silver"] > MAX_BALANCE - silver:
                    return {
                        "mission_id": key, "kind": "silver_capacity",
                        "need": step["silver"], "available": MAX_BALANCE - silver,
                    }, phase, silver, inventory
            for item, amount in sorted(costs.items()):
                if inventory[item] < amount:
                    return {
                        "mission_id": key, "kind": "item", "item_id": item, "need": amount, "available": inventory[item],
                    }, phase, silver, inventory
            inventory.subtract(costs)
            inventory.update(grants)
            if bag is not None and not (set(+inventory) - bag.items.keys()):
                needed = retained_slots(bag, inventory)
                if needed > bag.slots:
                    return {"mission_id": key, "kind": "retained_backpack", "need": needed, "available": bag.slots}, phase, silver, inventory
        if silver is not None:
            silver += step["silver"]
    return None, None, silver, inventory


def pickup_flows(mission, stage, receipts):
    """Describe the configured inventory mutation after each completed pickup stage."""
    phases = {}
    for pickup in mission.pickup_steps:
        owned = mission.owns_pickup_step and pickup.pickup_mission_id == mission.mission_id
        already_completed = stage == COMPLETED if owned else stage in (ACCEPTED, COMPLETED)
        if already_completed or pickup.pickup_mission_id in receipts:
            continue
        grant, debit = pickup.grant_item, pickup.consume_item
        if grant is None and debit is None:
            continue
        field = "pickup_at_objective" if owned else "pickup_before_acceptance"
        phases.setdefault(field, []).append({
            "mission_id": pickup.pickup_mission_id,
            "costs": {debit.item_id: debit.quantity} if debit is not None and grant is None else {},
            "grants": {grant.item_id: grant.quantity} if grant is not None else {},
        })
    return phases


def path_resources(
    path, profession, bag, *, snapshot=None, test_rewards=(), include_ledger=False, purchase_context=None, craft=None,
):
    """Price configured receipts and keep external supply options separate.

    Manual actions can explain a shortfall but cannot pay it without a receipt.
    A mandatory first rank on a specific issued item always starts at zero.
    Higher ranks or freely chosen equipment need an observed starting rank.

    Args:
        path: Distinct ordinary mission profiles in expected settlement order.
        profession: Character profession for rewards and merchant restrictions.
        bag: Optional item catalog and slot budget.
        snapshot: Initial balances, completed actions, saved stages and copy event indices.
        test_rewards: Missions with locally authored test amounts.
        include_ledger: Include the ordered debits and credits in the result.
        purchase_context: Optional supplier for manual silver purchases.
        craft: Optional validated gathering and production profile.

    Returns:
        Cost and reward estimates, first shortfall and applicable manual alternatives.

    Raises:
        ValueError: The path repeats a fixed receipt or contains an invalid saved copy phase.
    """
    prices, rules = {}, {}
    unpriced, provenance = {}, {}
    stages = snapshot.get("stages", {}) if snapshot is not None else {}
    prior_operations = set(snapshot.get("item_operation_receipts", ())) if snapshot is not None else set()
    prior_pickups = set(snapshot.get("pickup_receipts", ())) if snapshot is not None else set()
    copy_phases = snapshot.get("copy_event_phases", {}) if snapshot is not None else {}
    for mission in path:
        key = mission.mission_id
        if key in rules:
            raise ValueError(f"Duplicate fixed receipt {key}")
        action = pickup_flows(mission, stages.get(key), prior_pickups)
        if (operation := mission.item_operation) is not None:
            action["item_operation"] = operation.model_dump(exclude_none=True)
            recipe = operation.use_recipe or operation.forge_recipe
            if recipe and key not in prior_operations and stages.get(key) != COMPLETED:
                action["event_costs"] = {item.item_id: item.quantity for item in recipe.materials}
                action["event_grants"] = {operation.item_id: 1}
                if operation.forge_recipe is not None:
                    action["event_fee_silver"] = operation.forge_recipe.silver
        if mission.pay_silver is not None:
            action["pay_silver"] = mission.pay_silver
        if (upgrade := mission.refine_gear) is not None and stages.get(key) != COMPLETED:
            rule = bag.refinement if bag is not None else None
            if (
                rule is not None
                and upgrade.require_inputs
                and upgrade.grant_mission_id is not None
                and upgrade.level == 1
                and set(upgrade.item_ids) <= set(rule.eligible_item_ids)
            ):
                action["event_costs"] = {rule.material_id: rule.material_quantity}
            else:
                unpriced[key] = "refinement_requires_operation_evidence"
        if mission.airbus_prerequisite is not None:
            unpriced[key] = "airbus_requires_terminal_receipt"
        if mission.entry_cost:
            action["entry_costs"] = dict(mission.entry_cost)
        if mission.entry_items:
            action["entry_grants"] = dict(mission.entry_items)
        copy = mission.copy_scene
        phase = copy_phases.get(key, 0)
        if key in copy_phases and (
            stages.get(key) != ACCEPTED or copy is None or not copy.events
            or type(phase) is not int or not 0 <= phase < len(copy.events) + bool(copy.defeat_targets)
        ):
            raise ValueError(f"Invalid saved copy phase for mission {key}")
        if copy is not None and stages.get(key) != COMPLETED:
            if (recipe := copy.production) is not None:
                action["event_costs"] = dict(recipe.ingredients)
                action["event_grants"] = {recipe.product: 1}
            elif copy.events:
                materials = Counter()
                for event in copy.events[phase:]:
                    if event.consume_item is not None:
                        materials[event.consume_item.item_id] += event.consume_item.quantity
                if materials:
                    action["event_costs"] = dict(materials)
        has_reward = any((
            mission.experience, mission.silver, mission.skill_soul, mission.items,
            mission.profession_items, mission.title_id,
        ))
        provenance[key] = ("local_test_policy" if key in test_rewards else "configured") if has_reward else "none"
        rules[key] = {"action": action}
        prices[key] = {
            "experience": mission.experience,
            "silver": mission.silver,
            "items": [{"item_id": item_id, "quantity": quantity} for item_id, quantity in mission.items],
            "profession_items": mission.profession_items,
        }
    history = {"steps": list(prices), "profession": profession}
    if stages:
        history["saved_accepts"] = [key for key, stage in stages.items() if stage in (ACCEPTED, COMPLETED) and key in prices]
    report = price_history(history, rules, prices, None)
    steps = report.pop("steps")
    report["reward_provenance"] = provenance
    if include_ledger:
        report["ledger"] = settlement_ledger(steps, snapshot.get("silver") if snapshot is not None else None)
    if snapshot is not None:
        deficit, phase, silver, inventory = first_resource_shortfall(steps, snapshot, bag)
        report["first_unfunded_operation"] = deficit
        if (
            phase == "turn_in"
            and deficit["kind"] == "item"
            and (operation := rules[deficit["mission_id"]]["action"].get("item_operation"))
            and operation["kind"] == "deliver"
            and operation["item_id"] == deficit["item_id"]
            and not any(operation.get(field) for field in ("payment", "use_recipe", "forge_recipe"))
        ):
            if purchase_context is not None:
                offer = quote_purchase(purchase_context, bag, deficit, profession, snapshot, silver)
                if offer is not None:
                    report["purchase_offer"] = offer
            if craft is not None:
                production = quote_craft(craft, bag, deficit, inventory, profession, snapshot, silver, purchase_context)
                if production is not None:
                    report["craft_offer"] = production
    unpriced.update(
        {step["mission_id"]: step["unpriced_item_operation"] for step in steps if "unpriced_item_operation" in step}
    )
    if bag is not None:
        used_items = {
            item for step in steps for _, _, costs, grants in item_flows(step) for flow in (costs, grants) for item in flow
        }
        absent = used_items - bag.items.keys()
        if absent:
            return report | {"unpriced_actions": unpriced, "backpack": {"missing_catalog_items": sorted(absent)}}
        holdings = Counter(report["required_items"])
        peak = retained_slots(bag, holdings)
        for step in steps:
            for _, _, costs, grants in item_flows(step):
                holdings.subtract(costs)
                holdings.update(grants)
                peak = max(peak, retained_slots(bag, holdings))
        report["backpack"] = {"slots": bag.slots, "minimum_peak_slots_if_retained": peak}
    return report | {"unpriced_actions": unpriced}


def first_level_shortfall(
    steps, gates, thresholds, *, starting_level=1, starting_experience=0, ascension_gates=None, initial_stages=None,
):
    """Find the first missing XP payment or mandatory manual advancement.

    Args:
        steps: Ordered unclaimed missions for one history.
        gates: Level requirements by mission.
        thresholds: Cumulative XP spent to reach each raw level.
        starting_level: Raw saved level, or one for a fresh career.
        starting_experience: Unspent XP on that level.
        ascension_gates: Manual crossings indexed by the locked level.
        initial_stages: Stored mission receipts before the route.

    Returns:
        The first unsupported transition or None when this history can cover the costs.
    """
    earned = thresholds.get(starting_level, 0) + starting_experience
    ascensions = ascension_gates or {}
    pending = min((gate for gate in ascensions if gate >= starting_level), default=None)
    paid = {key for key, stage in (initial_stages or {}).items() if stage == TURNED_IN}
    for step in steps:
        level = gates[step.mission_id].min_level
        readiness = step.ready_for_ascension
        details = {"mission_id": step.mission_id, "level": level}
        if pending is not None and level > pending:
            gate = ascensions[pending]
            return details | {
                "reason": "manual_ascension_required", "boundary": pending,
                "gate_mission": gate, "gate_paid": gate in paid,
            }
        if readiness is not None and (readiness != pending or ascensions[readiness] in paid):
            return details | {"reason": "ascension_not_pending"}
        target = readiness + 1 if readiness is not None else level
        if target > starting_level:
            if target not in thresholds or starting_level not in thresholds:
                return details | {"reason": "level_cost_unavailable"}
            if earned < thresholds[target]:
                return details | {"required_xp": thresholds[target], "preceding_xp": earned}
        earned += step.experience
        paid.add(step.mission_id)
    return None


def daily_availability(key, stage, snapshot, *, hunt_pool=()):
    """Describe a personal or shared daily quota at the saved world day.

    Args:
        key: Target mission ID.
        stage: Target's saved stage, if any.
        snapshot: Current role's stages, payout days and world day.
        hunt_pool: All hunt IDs sharing this target's quota, if applicable.

    Returns:
        The eligible action or the saved receipts blocking it.
    """
    day = snapshot.get("world_day")
    payouts = snapshot.get("daily_payout_days", {})
    paid = payouts.get(key)
    details = {"world_day": day, "last_payout_day": paid}
    if stage in (ACCEPTED, COMPLETED):
        return details | {"kind": "resume"}
    stages = snapshot.get("stages", {})
    active = sorted(member for member in hunt_pool if member != key and stages.get(member) in (ACCEPTED, COMPLETED))
    if active:
        return details | {"kind": "pool_active", "blocking_mission_ids": active}
    if day is None:
        return details | {"kind": "calendar_unverified"}
    pool_payouts = sorted(member for member in hunt_pool if member != key and payouts.get(member, -1) >= day)
    if pool_payouts:
        return details | {"kind": "pool_paid", "blocking_mission_ids": pool_payouts}
    if key in snapshot.get("daily_attempts", ()) or paid is not None and paid >= day:
        return details | {"kind": "used"}
    if stage == TURNED_IN:
        return details | {"kind": "reopen" if paid is not None else "undated_payout"}
    if paid is not None:
        return details | {"kind": "attempt_state_unverified"}
    return details | {"kind": "start"}


def snapshot_world_day(snapshot, reset_offset):
    """Derive the saved quota day from an exact timestamp and mounted reset.

    Args:
        snapshot: Current role state, if supplied.
        reset_offset: Seconds between UTC midnight and the world's reset.

    Returns:
        The unchanged snapshot or a copy with its derived world day.

    Raises:
        ValueError: The explicitly supplied day disagrees with the timestamp.
    """
    if snapshot is None or "world_time" not in snapshot:
        return snapshot
    day = (snapshot["world_time"] - reset_offset) // DAY_SECONDS
    if snapshot.get("world_day", day) != day:
        raise ValueError("Saved world_time and world_day disagree")
    return snapshot | {"world_day": day}


def seasonal_availability(mission, stage, snapshot, reset_offset):
    """Evaluate the native offer from exact seconds or a whole possible world day.

    Args:
        mission: Mounted assignment with a configured interval.
        stage: Its saved progress, if any.
        snapshot: Current role state after resolving the world day, if supplied.
        reset_offset: Seconds between UTC midnight and the world's reset.

    Returns:
        The offer status and inclusive opening and exclusive closing timestamps.
    """
    window = mission.offer_window
    details = {"starts_at": window.starts_at, "ends_at": window.ends_at}
    if stage in (ACCEPTED, COMPLETED):
        return details | {"kind": "resume"}
    if stage == TURNED_IN and not mission.repeat_daily:
        return details | {"kind": "settled"}
    if snapshot is None:
        return details | {"kind": "time_unverified"}
    earliest = latest = snapshot.get("world_time")
    if earliest is None and (day := snapshot.get("world_day")) is not None:
        earliest = day * DAY_SECONDS + reset_offset
        latest = earliest + DAY_SECONDS - 1
    if earliest is None:
        return details | {"kind": "time_unverified"}
    if latest < window.starts_at:
        return details | {"kind": "not_open_yet"}
    if earliest >= window.ends_at:
        return details | {"kind": "closed"}
    if window.starts_at <= earliest and latest < window.ends_at:
        return details | {"kind": "open"}
    return details | {"kind": "time_unverified"}


def target_histories(
    missions, models, targets, bag=None, *, saved_states=None, mounted=None,
    state_limit=4096, terrain_limit=0, trade_cycle=None, include_ledger=False,
):
    """Trace serial admission witnesses at the modeled level and flag external actions.

    A scheduled delivery is not an ordinary receipt. Keep its quota and path visible
    until a matching role and family payment has actually been supplied.

    Args:
        missions: Resolved ordinary quests.
        models: Creation models with progression thresholds and experience bounds.
        targets: IDs to trace independently for each model.
        bag: Optional inventory template for slot and spending checks.
        saved_states: Model-specific stages, balances, choices and period receipts.
        mounted: Optional scene and settings for tracing the actual world.
        state_limit: Maximum admission search states per target.
        terrain_limit: Maximum positions per approach, or zero to skip walking.
        trade_cycle: Resolved recurring delivery policy, if configured.
        include_ledger: Include exact debits and credits in the detailed report.

    Returns:
        One witness or obstruction for each target, grouped by model.
    """
    histories = {}
    saved_states = saved_states or {}
    projection = None
    scenarios = {} if mounted is None else mounted_scene_context(missions, *mounted)
    defaults = None if mounted is None else {"silver": starting_silver(mounted[1]), "items": {}, "level": 1}
    guild = None
    purchase_context = None
    craft = None
    treasure_hunts = {}
    reset_offset = day_offset()
    if mounted is not None:
        settings = mounted[1]
        treasure_hunts = settings.get("treasure_hunts", {})
        reset_offset = settings.get("world_day_offset", reset_offset)
        guild = guild_base_route(scenarios[2], missions, scene_players=settings.get("scene_players"))
        economy = settings.get("purchase_economy")
        if economy is None or economy.delivery.get("craft", "bag") == "bag":
            craft = parse_craft(settings.get("craft"), bag)
        shop = parse_shop(settings.get("shop"), bag, offers=economy.shop if economy is not None else None)
        if shop is not None:
            shop.validate_vendor(scenarios[2])
            delivery = economy.delivery.get("purchase", "bag") if economy is not None else "bag"
            purchase_context = PurchaseContext(shop, scenarios[2], delivery)
    reward_kinds = nominal_reward_matches(missions) if mounted is not None else set()
    recurring = recurring_paths(trade_cycle)
    windowed = {key: quest for key, quest in missions.items() if quest.offer_window is not None}
    scheduled_parents = {
        trade.mission_id: recurring[trade.mission_id]
        for quest in missions.values()
        if (trade := quest.trade_prerequisite) is not None
        and recurring.get(trade.mission_id, {}).get("family_id") == trade.family_id
    }
    routes, witnesses, repeated = {}, {}, {}
    for model, state in models.items():
        profession = int(model.split(":")[0])
        bound = state["quest_xp_bound"]
        snapshot = snapshot_world_day(saved_states.get(model), reset_offset)
        context = (
            profession, id(bound), state.get("maximum"), state.get("unconditional_level"), state.get("reason"),
            tuple(sorted(state.get("experience_thresholds", {}).items())),
            tuple(sorted(state.get("ascension_gates", {}).items())),
        )
        if snapshot is None and context in repeated:
            histories[model] = repeated[context]
            continue
        model_stages = dict(snapshot["stages"]) if snapshot else {
            key: COMPLETED if quest.complete_on_accept else ACCEPTED
            for key, quest in missions.items() if profession in quest.start_professions
        }
        offers = {
            key: seasonal_availability(quest, model_stages.get(key), snapshot, reset_offset)
            for key, quest in windowed.items()
        }
        blocked_offers = {
            key: "offer_" + offer["kind"] for key, offer in offers.items()
            if snapshot is not None and offer["kind"] not in {"open", "resume", "settled"}
        }
        selections = snapshot.get("choices") if snapshot else None
        paid_trade_steps = {tuple(payment) for payment in snapshot.get("paid_trade_steps", ())} if snapshot else set()
        if snapshot or model_stages or projection is None:
            model_projection = profile_gates(
                missions, model_stages, selections, paid_trade_steps=paid_trade_steps, blocked_offers=blocked_offers,
            )
            if not snapshot and not model_stages:
                projection = model_projection
        else:
            model_projection = projection
        histories[model] = rows = {}
        if snapshot is None:
            repeated[context] = rows
        for key in targets:
            stages = model_stages
            gates, alternatives, variants, refused = model_projection
            daily = None
            if key in recurring:
                schedule = recurring[key]
                offer = recurring_offer(trade_cycle, schedule, snapshot, bound, reset_offset=reset_offset)
                rows[key] = {"reason": "recurring_schedule", "schedule": schedule, "offer": offer}
                continue
            seasonal_offer = offers.get(key)
            offer_block = blocked_offers.get(key)
            if (
                offer_block in (None, "offer_time_unverified")
                and snapshot and key in missions and missions[key].repeat_daily
            ):
                daily = daily_availability(
                    key, stages.get(key), snapshot, hunt_pool=treasure_hunts if key in treasure_hunts else (),
                )
                if key in treasure_hunts:
                    daily["treasure_map_item_id"] = treasure_hunts[key]
                if daily["kind"] in {"used", "undated_payout", "attempt_state_unverified", "pool_active", "pool_paid"}:
                    rows[key] = {"reason": "daily_" + daily["kind"], "daily": daily}
                    if seasonal_offer is not None:
                        rows[key]["offer"] = seasonal_offer
                    continue
                if daily["kind"] == "reopen" and offer_block is None:
                    stages = {saved_key: stage for saved_key, stage in stages.items() if saved_key != key}
                    gates, alternatives, variants, refused = profile_gates(
                        missions, stages, selections, paid_trade_steps=paid_trade_steps, blocked_offers=blocked_offers,
                    )
            if offer_block is not None:
                rows[key] = {"reason": offer_block, "offer": seasonal_offer}
                continue
            if key not in missions or key in refused or bound is None:
                reason = (
                    "not_configured"
                    if key not in missions
                    else refused[key]
                    if key in refused
                    else state["reason"]
                )
                rows[key] = {"reason": reason}
                if seasonal_offer is not None:
                    rows[key]["offer"] = seasonal_offer
                continue
            level = max(bound["level"], snapshot.get("level", 1) if snapshot else 1)
            search_level = max(level, state.get("maximum", level)) if scenarios else level
            witness_key = key, profession, search_level
            path = witnesses.get(witness_key) if snapshot is None else None
            if path is None:
                path = plan_history(
                    gates, key, profession, search_level, additional_choices=alternatives,
                    initial_stages=stages, variants=variants, limit=state_limit,
                )
                if snapshot is None:
                    witnesses[witness_key] = path
            if path.reason:
                rows[key] = {"reason": path.reason, "unresolved_parents": list(path.missing)}
                if seasonal_offer is not None:
                    rows[key]["offer"] = seasonal_offer
                if path.level_blockers:
                    rows[key]["level_blockers"] = [
                        {"mission_id": mission_id, "minimum_level": minimum, "search_level": search_level}
                        for mission_id, minimum in path.level_blockers
                    ]
                if path.order_conflicts:
                    rows[key]["order_conflicts"] = [
                        {"at_mission": step, "required": parent, "why": reason}
                        for step, parent, reason in path.order_conflicts
                    ]
                if path.profession_blockers:
                    rows[key]["profession_blockers"] = [
                        {"mission_id": mission_id, "allowed_professions": list(jobs)}
                        for mission_id, jobs in path.profession_blockers
                    ]
                if unavailable := {parent: refused[parent] for parent in path.missing if parent in refused}:
                    rows[key]["unavailable_predecessors"] = unavailable
                if trade_paths := {parent: scheduled_parents[parent] for parent in path.missing if parent in scheduled_parents}:
                    rows[key]["recurring_predecessors"] = trade_paths
                    if path.reason == "unresolved_parent":
                        unknown = [parent for parent in path.missing if parent not in trade_paths]
                        rows[key]["unresolved_parents"] = unknown
                        if not unknown:
                            rows[key]["reason"] = "recurring_receipt_required"
                continue
            chosen = path.steps
            thresholds = state["experience_thresholds"]
            balance = defaults if snapshot is None else snapshot
            if defaults is not None or snapshot is not None:
                balance = {**(defaults or {}), **(snapshot or {}), "stages": stages}
                if snapshot is None and craft is not None:
                    balance.update(vigor=craft.starting_vigor, made=0, gathered=0, life_skill_ranks=starting_skill_levels(craft))
                if purchase_context is not None and snapshot is not None and "silver" not in snapshot:
                    balance["purchase_starting_silver"] = None
            initial_level = snapshot.get("level", 1) if snapshot else 1
            initial_experience = snapshot.get("experience", 0) if snapshot else 0
            start_xp = {"starting_level": initial_level, "starting_experience": initial_experience}
            steps = [missions[stage] for stage in chosen]
            ascensions = state.get("ascension_gates", {})
            history = dict(start_xp, initial_stages=stages, ascension_gates=ascensions)
            shortfall = first_level_shortfall(steps, gates, thresholds, **history)
            if scenarios and shortfall and "required_xp" in shortfall:
                support = bound["ordered_turn_ins"]
                ceiling = min(
                    (gate for gate in ascensions if gate >= initial_level),
                    default=state.get("maximum" if ascensions else "unconditional_level"),
                )
                funded = funded_history(
                    missions, gates, chosen, support,
                    profession, thresholds, initial_stages=stages, alternatives=alternatives,
                    variants=variants, level_ceiling=ceiling, **start_xp,
                )
                if funded:
                    chosen = funded
                    steps = [missions[stage] for stage in funded]
                    shortfall = first_level_shortfall(steps, gates, thresholds, **history)
            minimum = prove(
                gates, chosen, profession, additional_choices=alternatives, initial_stages=stages, variants=variants,
            )
            rows[key] = {
                "minimum_level": minimum,
                "experience_threshold": thresholds.get(minimum),
                "turn_ins": list(chosen),
                "scene_classes": [step.scene_class for step in steps],
                "client_accepts": {
                    step.mission_id: step.client_accept.logic_id for step in steps if step.client_accept
                },
                "automatic_follow_ups": {
                    step.mission_id: step.auto_accept_next for step in steps if step.auto_accept_next
                },
                "first_unfunded_level": shortfall,
                "resource_estimate": path_resources(
                    steps, profession, bag, snapshot=balance, test_rewards=reward_kinds, include_ledger=include_ledger,
                    purchase_context=purchase_context, craft=craft,
                ),
            }
            if daily is not None:
                rows[key]["daily"] = daily
            if seasonal_offer is not None:
                rows[key]["offer"] = seasonal_offer
            pending_offers = {
                step: offers[step] for step in chosen if step in offers and offers[step]["kind"] == "time_unverified"
            }
            if pending_offers:
                rows[key]["pending_offer_windows"] = pending_offers
            if chosen != path.steps:
                rows[key]["supporting_turn_ins"] = [step for step in chosen if step not in path.steps]
            if scenarios:
                scene, starts, scenes = scenarios
                origin = starts.get(profession, scene).class_id
                if snapshot:
                    origin = snapshot.get("scene_class", origin)
                rows[key]["scene_route"] = trace_route(
                    missions, scenes, chosen, origin, stages, profession=profession, level=level, routes=routes,
                    selections=selections, paid_trade_steps=paid_trade_steps,
                    day=snapshot.get("world_day") if snapshot else None,
                    daily_attempts=snapshot.get("daily_attempts", ()) if snapshot else (),
                    terrain_limit=terrain_limit, position=tuple(snapshot["position"]) if snapshot and "position" in snapshot else None,
                    home_class_id=getattr(mounted[1].get("home_scene"), "class_id", None), guild=guild,
                    primary_class_id=scene.class_id,
                    copy_event_phases=snapshot.get("copy_event_phases") if snapshot else None,
                )
    return {
        "scope": "Serial admission conditions at the optimistic level and fixed quest payouts. Real actions, XP, "
        "external costs, item binding and inventory state need independent evidence.",
        "models": histories,
    }


def starting_silver(settings):
    """Read the authored initial silver amount from the mounted wallet providers."""
    sources = (
        (settings.get("shop") or {}).get("starting_balances", {}).get("0"),
        (settings.get("common_limit_shop") or {}).get("starting_silver"),
        (settings.get("market") or {}).get("starting_balances", {}).get("0"),
        (settings.get("auction") or {}).get("starting_silver"),
    )
    amounts = {value for value in sources if value is not None}
    if len(amounts) > 1:
        raise ValueError(f"Conflicting starting silver amounts: {sorted(amounts)}")
    return next(iter(amounts), 0)


def nominal_reward_matches(missions):
    """Identify exact matches to authored local payout tiers without changing rewards."""
    policy = read_profile_document(Path(__file__).resolve().parents[1] / "prototype/config/acceptance/quest-balance.toml")
    result = set()
    for goal in policy["goals"]:
        payout = policy["payouts"][goal["pay"]]
        for key in goal["ids"]:
            mission = missions.get(key)
            if mission is None:
                continue
            authored = {
                "experience": mission.experience, "silver": mission.silver, "skill_soul": mission.skill_soul,
                "items": [{"item_id": item, "quantity": quantity} for item, quantity in mission.items],
                "profession_items": mission.profession_items,
            }
            if {field: value for field, value in authored.items() if value} == {
                field: value for field, value in payout.items() if value
            }:
                result.add(key)
    return result


def mounted_scene_context(missions, primary, settings):
    """Use the same per-profession start selection as the mounted server."""
    scenes = {scene.class_id: scene for scene in (primary, *settings.get("extra_scenes", ()))}
    home = settings.get("home_scene")
    starts = starting_routes(primary, scenes, missions, home_scene=home)
    if home is not None:
        scenes[home.class_id] = home
    return primary, starts, scenes


def read_inputs(paths):
    """Load one physical profile once for all model and route comparisons.

    Resolve life skill outputs from the same optional supplements as the server.

    Args:
        paths: Ordered inputs to the server configuration loader.

    Returns:
        The primary scene, resolved settings and ordinary mission profiles.

    Raises:
        ValueError: The configuration or its supplemental outputs are inconsistent.
    """
    with redirect_stdout(sys.stderr):
        files = ConfigFiles.load(paths)
        _, scene, settings = load_profile(files)
    craft, _ = complete_craft(files.model.craft, settings.get("craft"), settings.get("item_combine"))
    treasure_hunts = {int(key): site.item_id for site in files.model.game.treasure_maps for key in site.hunts}
    with calendar(files.model.game):
        reset_offset = day_offset()
    resolved = settings | {
        "purchase_economy": files.model.economy, "craft": craft,
        "treasure_hunts": treasure_hunts, "world_day_offset": reset_offset,
    }
    return scene, resolved, parse_missions(settings.get("quest") or None)


def recurring_paths(cycle):
    """Preserve the steps, unlock level and quota of each recurring trade path."""
    if cycle is None:
        return {}
    result = {}
    for variant in cycle.variants:
        path = [step.mission_id for step in variant.steps]
        for index, key in enumerate(path):
            steps = variant.steps[:index + 1]
            result[key] = {
                "family_id": cycle.statistics_id,
                "variant_root": variant.root_mission_id,
                "turn_ins": path[:index + 1],
                "minimum_level": cycle.activity.minimum_level,
                "calendar": cycle.policy.calendar,
                "epoch": cycle.policy.epoch_utc.isoformat(),
                "max_daily_starts": cycle.policy.max_daily_starts,
                "max_active_chains": cycle.policy.max_active_chains,
                "start_silver": variant.start_cost_silver,
                "start_grant": variant.start_grant.model_dump(),
                "experience_before_goal": sum(step.experience for step in steps[:-1]),
                "silver_before_goal": sum(step.silver for step in steps[:-1]),
                "operations": [
                    {
                        "mission_id": step.mission_id,
                        "from_scene": step.giver.scene_id,
                        "to_scene": step.recipient.scene_id,
                        "debit": step.debit.model_dump(),
                        "grant": step.grant.model_dump() if step.grant else None,
                        "experience": step.experience,
                        "silver": step.silver,
                    }
                    for step in steps
                ],
            }
    return result


def recurring_offer(cycle, schedule, snapshot, bound, *, reset_offset=0):
    """Check a saved trade receipt without reissuing a token or merging another day.

    Args:
        cycle: Mounted Trade schedule and calendar.
        schedule: Requested target's steps and variant root.
        snapshot: Current role time, level and saved trade receipt, if supplied.
        bound: Fresh career level projection when no state is available.
        reset_offset: World reset in seconds relative to UTC midnight.

    Returns:
        The active Trade offer and the target's remaining steps when known.
    """
    snapshot = snapshot_world_day(snapshot, reset_offset)
    minimum = cycle.activity.minimum_level
    level = snapshot.get("level", 1) if snapshot else (bound or {}).get("level", 1)
    if not snapshot or "world_day" not in snapshot:
        return {"kind": "calendar_unverified" if level >= minimum else "level_unproven", "level": level}
    timestamp = snapshot.get("world_time")
    day = date(1970, 1, 1) + timedelta(days=snapshot["world_day"])
    now = datetime.combine(day, time(), tzinfo=UTC) if timestamp is None else datetime.fromtimestamp(timestamp, UTC)
    first_day = last_day = day
    if cycle.policy.calendar == "utc_midnight":
        if timestamp is None:
            reset = now + timedelta(seconds=reset_offset)
            first_day, last_day = reset.date(), (reset + timedelta(seconds=DAY_SECONDS - 1)).date()
        else:
            first_day = last_day = now.date()
    receipts = snapshot.get("trade")
    receipt = None
    if receipts:
        receipt = TradeHistory.model_validate({
            **receipts, "role_id": 1, "start_day": date.fromisoformat(receipts["start_day"]),
        })
    uncertain = {"kind": "calendar_unverified", "level": level}
    if receipt is not None and first_day < receipt.start_day <= last_day:
        return uncertain
    offer = entry_offer(cycle, 1, level, now, receipt, day=first_day)
    if last_day != first_day and offer != entry_offer(cycle, 1, level, now, receipt, day=last_day):
        return uncertain
    result = offer.model_dump(exclude_none=True)
    if offer.kind == "resume" and offer.root_mission_id == schedule["variant_root"]:
        steps = schedule["turn_ins"]
        if offer.next_mission_id in steps:
            result["remaining_turn_ins"] = steps[steps.index(offer.next_mission_id):]
        else:
            result["remaining_turn_ins"] = []
    return result


@cache_route_searches()
def balance_profile_id(primary, settings):
    """Bind audit files to the routes and resources used for affordability.

    XP-only receipts retain their original scope. A profession report must
    also distinguish landings, shared access, initial funds and suppliers.

    Args:
        primary: Mounted main scene.
        settings: Resolved settings including supplementary offers and recipes.

    Returns:
        Stable identity of the complete set of admission and spending inputs.
    """
    scenes = [primary, *settings.get("extra_scenes", ())]
    home = settings.get("home_scene")
    if home is not None:
        scenes.append(home)
    economy = settings.get("purchase_economy")
    return profile_digest(
        {
            "career": xp_profile_id(primary, settings),
            "starting_silver": starting_silver(settings),
            "shop": settings.get("shop"),
            "offers": economy.shop if economy is not None else None,
            "delivery": economy.delivery if economy is not None else None,
            "craft": settings.get("craft"),
            "treasure_hunts": settings.get("treasure_hunts", {}),
            "world_day_offset": settings.get("world_day_offset", day_offset()),
            "shared": bool(settings.get("scene_players")),
            "home": home.class_id if home is not None else None,
            "travel": [
                (scene.class_id, scene.allow_pole_swim, scene.feitian_routes)
                for scene in sorted(scenes, key=lambda rule: rule.class_id)
            ],
        }
    )


def read_balance(
    paths, targets=(), *, inputs=None, saved_states=None, state_limit=4096, terrain_limit=0, include_ledger=False,
    selected_models=(),
):
    """Resolve launch documents exactly as loaded and identify the audited profile."""
    scene, settings, missions = inputs if inputs is not None else read_inputs(paths)
    capacity = profile_balance(missions, settings, include_order=bool(targets), selected_models=selected_models)
    result = {"profile_id": balance_profile_id(scene, settings), **capacity}
    if targets:
        result["target_histories"] = target_histories(
            missions, result["models"], targets, parse_bag(settings.get("bag")),
            saved_states=saved_states, mounted=(scene, settings), state_limit=state_limit,
            terrain_limit=terrain_limit, trade_cycle=settings.get("mission_trade"), include_ledger=include_ledger,
        )
    return result


def route_classification(row):
    """Distinguish a missing configuration from a projection without enough evidence."""
    if not row:
        return "model_unavailable"
    if reason := row.get("reason"):
        return reason
    if row.get("pending_offer_windows"):
        return "offer_time_unverified"
    if shortfall := row.get("first_unfunded_level"):
        return shortfall.get("reason", "example_needs_experience")
    if row.get("scene_route", {}).get("first_unverified") is not None:
        return "scene_route_unverified"
    if row.get("resource_estimate", {}).get("first_unfunded_operation") is not None:
        return "example_needs_resources"
    return "admission_witness"


def compare_histories(before, after):
    """Compare only witnessed routes, leaving partial searches and external actions open."""
    result = {}
    old, new = before["models"], after["models"]
    for model in sorted(old.keys() | new.keys()):
        previous, current = old.get(model, {}), new.get(model, {})
        changes, lost = {}, []
        for key in previous.keys() | current.keys():
            prior, found = previous.get(key, {}), current.get(key, {})
            old_status, new_status = route_classification(prior), route_classification(found)
            if old_status != new_status or prior.get("turn_ins") != found.get("turn_ins"):
                changes[key] = {"before": old_status, "after": new_status}
            if model in old and model in new and old_status == "admission_witness" and new_status in (
                "not_configured", "profession", "profession_conflict", "choice_selected_other_branch", "saved_exclusion",
            ):
                lost.append(key)
        result[model] = {"changed_paths": changes, "lost_witnesses": sorted(lost)}
    return result


def read_saved_states(path):
    """Read independent numeric role snapshots keyed by creation model.

    Optional life skill ranks, energy and action counters describe the current
    role. Missing balances stay unknown for manual production estimates.
    Copy event phases are the zero-based indices of the next interaction in
    active personal stories. An exact world clock is provided as Unix seconds.

    Args:
        path: JSON document containing role states by profession and gender.

    Returns:
        Validated snapshots with integer IDs for keyed balances and receipts.

    Raises:
        ValueError: A role or a saved action is malformed.
    """
    states = read_json_profile(path)
    permitted = {
        "stages", "choices", "level", "scene_class", "position", "scene_acknowledged",
        "experience", "silver", "items", "world_day", "world_time", "daily_attempts", "daily_payout_days", "trade",
        "item_operation_receipts",
        "paid_trade_steps", "pickup_receipts", "vigor", "made", "gathered", "life_skill_ranks", "copy_event_phases",
    }
    for model, snapshot in states.items():
        numbers = {"level", "scene_class", "experience", "silver", "world_day", "world_time", "vigor", "made", "gathered"}
        if (
            not isinstance(snapshot, dict)
            or snapshot.keys() - permitted
            or len(parts := model.split(":")) != 2 or not all(part.isdecimal() for part in parts)
            or not isinstance(snapshot.get("stages"), dict)
            or any(type(snapshot[field]) is not int or snapshot[field] < 0 for field in snapshot.keys() & numbers)
            or snapshot.get("silver", 0) > MAX_BALANCE
            or any(snapshot.get(field, 1) == 0 for field in ("level", "scene_class"))
            or "position" in snapshot and not valid_position(snapshot["position"])
            or "scene_acknowledged" in snapshot and type(snapshot["scene_acknowledged"]) is not bool
            or "trade" in snapshot and not isinstance(snapshot["trade"], dict)
        ):
            raise ValueError(f"Invalid saved role {model}")
        payments = snapshot.get("paid_trade_steps", [])
        if not isinstance(payments, list) or any(
            not isinstance(pair, list) or len(pair) != 2 or any(type(value) is not int or value < 1 for value in pair)
            for pair in payments
        ):
            raise ValueError(f"Invalid saved Trade receipts for {model}")
        for field in ("daily_attempts", "item_operation_receipts", "pickup_receipts"):
            if field in snapshot and (
                not isinstance(snapshot[field], list)
                or any(type(key) is not int or key <= 0 for key in snapshot[field])
                or len(set(snapshot[field])) != len(snapshot[field])
            ):
                raise ValueError(f"Invalid saved {field} for {model}")
        for field in ("stages", "choices", "items", "daily_payout_days", "life_skill_ranks"):
            values = snapshot.get(field, {})
            if (
                not isinstance(values, dict)
                or any(not key.isdecimal() or int(key) <= 0 or type(value) is not int or value < 0 for key, value in values.items())
            ):
                raise ValueError(f"Invalid saved {field} for {model}")
            snapshot[field] = {int(key): value for key, value in values.items()}
        if set(snapshot["stages"].values()) - {ACCEPTED, COMPLETED, TURNED_IN} or any(
            snapshot["stages"].get(parent) != TURNED_IN or choice <= 0 for parent, choice in snapshot["choices"].items()
        ):
            raise ValueError(f"Invalid saved mission stage or selected branch for {model}")
        phases = snapshot.get("copy_event_phases", {})
        if not isinstance(phases, dict) or any(
            not key.isdecimal() or key != str(int(key)) or snapshot["stages"].get(int(key)) != ACCEPTED
            or type(phase) is not int or phase < 0
            for key, phase in phases.items()
        ):
            raise ValueError(f"Invalid saved copy_event_phases for {model}")
        if "copy_event_phases" in snapshot:
            snapshot["copy_event_phases"] = {int(key): phase for key, phase in phases.items()}
    return states


def build_comparison(args, current, baseline, options, changes, affected):
    """Build matching detailed reports for one group of character models.

    Args:
        args: Command options with source paths and change reporting flags.
        current: Resolved current scene, settings and mission registry.
        baseline: Optional resolved earlier profile.
        options: Shared inputs to each balance calculation.
        changes: Direct changes, including recurring schedules.
        affected: Descendants of those changes in either mounted profile.

    Returns:
        The current report with the optional earlier histories and differences.

    Raises:
        ValueError: A requested model is absent from both mounted profiles.
    """
    report = read_balance(args.profile, inputs=current, **options)
    available_models = set(report["models"])
    if baseline:
        preceding = read_balance(args.baseline_profile, inputs=baseline, **options)
        available_models.update(preceding["models"])
        report["comparison"] = {"baseline_profile_id": preceding["profile_id"], **compare_profiles(preceding, report)}
        if args.changed:
            report["comparison"]["changed_rules"] = changes
            report["comparison"]["dependent_missions"] = sorted(affected)
        if options["targets"]:
            old, new = preceding["target_histories"], report["target_histories"]
            report["comparison"]["baseline_target_histories"] = old
            report["comparison"]["route_changes"] = compare_histories(old, new)
    if missing_models := options["selected_models"] - available_models:
        raise ValueError(f"No mounted creation model for {sorted(missing_models)}")
    return report


def write_professions(directory, profiles, selected, calculate, formatting):
    """Write one complete comparison at a time without retaining earlier route histories.

    Args:
        directory: Output directory for new JSON files.
        profiles: Resolved inputs on the two sides of the comparison.
        selected: Requested models, or an empty set for all available models.
        calculate: Calculate one report for the given models.
        formatting: JSON output options.

    Returns:
        Profile identifiers and a map from profession to its output file.

    Raises:
        ValueError: No matching models are mounted or the requested selection is incomplete.
        OSError: An output exists or could not be written.
    """
    models = set()
    for _, settings, missions in profiles:
        capacity = level_capacity(
            settings.get("progression"),
            settings.get("level_gate"),
            settings.get("starting_stats"),
            settings.get("creation_models"),
            missions,
        )
        models.update(capacity["models"])
    if missing := selected - models:
        raise ValueError(f"No mounted creation model for {sorted(missing)}")
    if not models:
        raise ValueError("No character models in either profile")
    jobs = {}
    for model in sorted(selected or models):
        jobs.setdefault(int(model.split(":")[0]), set()).add(model)
    directory.mkdir(parents=True, exist_ok=True)
    files = {job: f"profession-{job:02}.json" for job in jobs}
    for name in files.values():
        if (directory / name).exists():
            raise FileExistsError(f"Existing profession report: {directory / name}")
    manifest = {"files": files}
    for job, group in jobs.items():
        report = calculate(group)
        manifest["profile_id"] = report["profile_id"]
        if "comparison" in report:
            manifest["baseline_profile_id"] = report["comparison"]["baseline_profile_id"]
        with (directory / files[job]).open("x", encoding="utf-8") as stream:
            json.dump(report, stream, **formatting)
        del report
    return manifest


@cache_catalog_reads()
def main(argv=None):
    """Print a composed profile audit and, optionally, the difference to an earlier profile.

    Args:
        argv: Optional override for the command line arguments.

    Raises:
        SystemExit: The request is invalid or a profile or report file is unavailable.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, action="append", required=True, help="Current launch document in order")
    parser.add_argument("--baseline-profile", type=Path, action="append", help="Previous launch document in order")
    parser.add_argument("--model", action="append", default=[], help="Creation model as profession:sex, repeatable")
    parser.add_argument(
        "--all-targets", action="store_true", help="Trace every ordinary and recurring ID in either world"
    )
    parser.add_argument("--by-profession", type=Path, help="Write one report per profession here and print a manifest")
    parser.add_argument("--target", type=int, action="append", default=[], help="Quest ID for an admission witness")
    parser.add_argument(
        "--changed",
        "--affected",
        action="store_true",
        help="Trace changed mission rules and their dependent routes",
    )
    parser.add_argument("--saved-state", type=Path, help="JSON snapshot by profession and creation model")
    parser.add_argument("--state-limit", type=int, default=4096, help="Search state limit per target and role")
    parser.add_argument("--compact", action="store_true", help="Write full machine-readable output without indentation")
    parser.add_argument("--ledger", action="store_true", help="Include each fixed receipt and its preceding balance")
    parser.add_argument(
        "--terrain-limit", type=int, default=0, help="Walking search budget per checked contact (zero skips)"
    )
    args = parser.parse_args(argv)
    if any(key <= 0 for key in args.target) or args.state_limit < 1 or args.terrain_limit < 0:
        parser.error("Quest IDs and the search limit must be positive, terrain limit must be nonnegative")
    if args.changed and not args.baseline_profile:
        parser.error("--changed and --affected require a --baseline-profile")
    formatting = {"separators": (",", ":")} if args.compact else {"indent": 2}
    try:
        current = read_inputs(args.profile)
        baseline = read_inputs(args.baseline_profile) if args.baseline_profile else None
        profiles = (current, baseline) if baseline else (current,)
        targets = set(args.target)
        if args.all_targets:
            for _, settings, missions in profiles:
                targets.update(missions)
                targets.update(recurring_paths(settings.get("mission_trade")))
        changes = {}
        affected = set()
        if args.changed:
            changes = changed_rules(
                baseline[2],
                current[2],
                before_targets=combat_by_mission(baseline[1].get("combat")),
                after_targets=combat_by_mission(current[1].get("combat")),
            )
            previous_trade = recurring_paths(baseline[1].get("mission_trade"))
            current_trade = recurring_paths(current[1].get("mission_trade"))
            for key in previous_trade.keys() | current_trade.keys():
                if previous_trade.get(key) != current_trade.get(key):
                    changes.setdefault(key, []).append("recurring_schedule")
            affected = dependent_missions((baseline[2], current[2]), changes)
            targets.update(changes)
            targets.update(affected)
        saved = read_saved_states(args.saved_state) if args.saved_state else None
        options = {
            "targets": sorted(targets),
            "saved_states": saved,
            "state_limit": args.state_limit,
            "terrain_limit": args.terrain_limit,
            "include_ledger": args.ledger,
            "selected_models": set(args.model),
        }
        if args.by_profession is None:
            report = build_comparison(args, current, baseline, options, changes, affected)
        else:
            report = write_professions(
                args.by_profession,
                profiles,
                options["selected_models"],
                lambda models: build_comparison(
                    args,
                    current,
                    baseline,
                    options | {"selected_models": models},
                    changes,
                    affected,
                ),
                formatting,
            )
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(report, **formatting))


if __name__ == "__main__":
    main()
