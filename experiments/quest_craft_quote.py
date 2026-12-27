"""Estimate one manual production route without granting quest credit."""

from quest_purchase_quote import quote_purchase


def action_budget(rule, actions, snapshot, counter, limit, prior_vigor=0):
    """Check a life skill, its independent quota and the combined vigor budget.

    Args:
        rule: Validated gathering source or recipe.
        actions: Successful actions required with this rule.
        snapshot: Supplied balances and life skill ranks, possibly incomplete.
        counter: Name of the matching usage counter in the snapshot.
        limit: Maximum permitted usage, or None for an unrestricted action.
        prior_vigor: Vigor reserved for the other action in the same quote.

    Returns:
        Requirements and nullable checks. An absent balance has no assumed value.
    """
    used = snapshot.get(counter)
    vigor = snapshot.get("vigor")
    rank = snapshot.get("life_skill_ranks", {}).get(rule.skill_type)
    cost = actions * rule.vigor
    return {
        "skill": {
            "type": rule.skill_type,
            "required_rank": rule.skill_level,
            "rank": rank,
            "rank_sufficient": None if rank is None else rank >= rule.skill_level,
        },
        "limit": limit,
        "used": used,
        "quota_sufficient": limit is None or (None if used is None else used + actions <= limit),
        "vigor": cost,
        "total_vigor": prior_vigor + cost,
        "vigor_sufficient": None if vigor is None else vigor >= prior_vigor + cost,
    }


def gather_quotes(craft, item_id, missing, snapshot, production_vigor):
    """Quote each matching gathering group as a separate source of unbound ingredients.

    Args:
        craft: Active life skill profile with all configured sources.
        item_id: Material consumed by the selected recipe.
        missing: Number of additional units still required.
        snapshot: Modeled balances before the delivery.
        production_vigor: Vigor that must remain available for production.

    Yields:
        One alternative per source assuming its first node is currently available.
    """
    for source in craft.sources:
        if source.item_id != item_id:
            continue
        actions = (missing + source.quantity - 1) // source.quantity
        renewable = actions == 1 or source.respawn_seconds is not None
        yield {
            "scene_class": source.scene_class,
            "pos_id": source.pos_id,
            "index": source.index,
            "position": source.position,
            "radius": source.radius,
            "actions": actions,
            "units_received": actions * source.quantity,
            "repeat_supported": renewable,
            "minimum_wait_seconds": (actions - 1) * (source.respawn_seconds or 0) if renewable else None,
            **action_budget(source, actions, snapshot, "gathered", craft.gather_limit, production_vigor),
        }


def quote_craft(craft, bag, deficit, inventory, profession, snapshot, silver, purchase_context):
    """Price a manual production option at the first unmet delivery.

    Count complete batches and guaranteed output only. Inventory counts do not
    distinguish individual bindings, so the estimate requires usable materials.
    No source, supplier, production or quest receipt is applied to the ledger.

    Args:
        craft: Validated server crafting profile with bag delivery.
        bag: Item catalog defining the binding of newly produced stacks.
        deficit: Shortage of a finished product for an ordinary delivery.
        inventory: Stock held after the preceding modeled transactions.
        profession: Role profession used for filtering shop offers.
        snapshot: Initial role state, including optional life skill balances.
        silver: Silver available before the delivery reward.
        purchase_context: Optional configured vendor for raw materials.

    Returns:
        Recipe requirements and independent supply alternatives, or None if absent.
    """
    recipe = next((row for row in craft.recipes if row.item_id == deficit["item_id"]), None)
    if recipe is None or bag is None or recipe.material_id not in bag.items or bag.items[recipe.material_id].bound:
        return None
    shortage = deficit["need"] - deficit["available"]
    batches = (shortage + recipe.quantity - 1) // recipe.quantity
    material = {
        "item_id": recipe.material_id,
        "need": batches * recipe.material_quantity,
        "available": inventory.get(recipe.material_id, 0),
        "requires_unbound": True,
    }
    level = snapshot.get("level")
    result = {
        "mission_id": deficit["mission_id"],
        "item_id": recipe.item_id,
        "shortage": shortage,
        "batches": batches,
        "units_received": batches * recipe.quantity,
        "minimum_role_level": craft.min_role_level,
        "level_sufficient_at_start": None if level is None else level >= craft.min_role_level,
        "material": material,
        "gathering": [],
        **action_budget(recipe, batches, snapshot, "made", craft.make_limit),
    }
    missing = material["need"] - material["available"]
    if missing > 0:
        alternatives = gather_quotes(craft, recipe.material_id, missing, snapshot, result["vigor"])
        result["gathering"] = list(alternatives)
        if purchase_context is not None:
            demand = {"mission_id": deficit["mission_id"], **material}
            supply = quote_purchase(purchase_context, bag, demand, profession, snapshot, silver)
            if supply is not None:
                result["material_purchase"] = supply
    return result
