"""Validate, price and apply an additional equipment attribute."""

from random import randint

from pwm.db import recast as store
from pwm.db.errors import IntegrityError
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_equipment import EQUIPMENT_PACK, load_equipment
from pwm.game.global_inventory import BACKPACK, load_bag, owned_bag_stack, spend_material
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.catalog import command_type, single_values

ROLL, REPLACE, QUERY, PREVIEW = 11794, 11830, 12404, 12900
EXTRA_ATTRIBUTE_TYPE = 1


def validate_rules(profile, bag):
    """Ensure every opted-in equipment and material has a live item definition."""
    if profile is None:
        return {}
    rules = {}
    for rule in profile.rules:
        if (
            bag is None
            or rule.item_id in rules
            or rule.item_id not in bag.equipment
            or rule.material_id not in bag.items
            or rule.material_id in bag.equipment
            or rule.min_value >= rule.max_value
        ):
            raise ValueError(f"Invalid recast rule for equipment {rule.item_id}")
        rules[rule.item_id] = rule
    return rules


def order(message, payload, decoded):
    """Decode a native single-roll or first-entry replacement order."""
    values = single_values(message, payload, decoded=decoded)
    if values is None or not {1, 2} <= values.keys():
        return None
    pack, guid = values[1], values[2]
    selected = values.get(3, 1)
    if pack not in (BACKPACK, EQUIPMENT_PACK) or not 0 < guid < 2**63:
        return None
    return (pack, guid) if selected == (1 if message == ROLL else 0) else None


def target(database, role_id, pack, guid):
    """Resolve the equipment only from the selected role's requested pack."""
    if pack == BACKPACK:
        return owned_bag_stack(database, role_id, guid)
    return next(
        ((slot, stack) for slot, stack in load_equipment(database, role_id).items() if stack.guid == guid), None
    )


def roll(database, role_id, guid, rule, initial_silver, *, kitbag):
    """Charge once for a persistent candidate and leave the installed attribute intact."""
    if (pending := store.pending(database, role_id)) is not None and pending.guid == guid:
        return pending, {}, {}, None
    balance = wallet_balance(database, role_id, SILVER_COIN, initial_silver)
    if balance < rule.silver:
        return None
    in_bag = sum(stack.quantity for stack in load_bag(database, role_id).values() if stack.item_id == rule.material_id)
    bag_count = min(in_bag, rule.material_count)
    kit_count = rule.material_count - bag_count
    if kit_count and (
        not kitbag
        or sum(
            stack.quantity
            for stack in load_bag(database, role_id, kitbag=True).values()
            if stack.item_id == rule.material_id
        )
        < kit_count
    ):
        return None
    slots = spend_material(database, role_id, rule.material_id, bag_count) if bag_count else {}
    materials = spend_material(database, role_id, rule.material_id, kit_count, kitbag=True) if kit_count else {}
    if slots is None or materials is None:
        raise IntegrityError("Could not spend the verified recast materials")
    previous = store.attributes(database, [guid]).get(guid)
    same_attribute = (
        previous is not None and previous[0] == rule.attribute and rule.min_value <= previous[1] <= rule.max_value
    )
    value = randint(rule.min_value, rule.max_value - int(same_attribute))
    if same_attribute and value >= previous[1]:
        value += 1
    save_wallet_balance(database, role_id, SILVER_COIN, balance - rule.silver)
    candidate = (guid, rule.attribute, value)
    store.save_preview(database, role_id, *candidate)
    return candidate, slots, materials, balance - rule.silver


def preview_message(candidate):
    """Encode the one offered native equipment attribute."""
    guid, attribute, value = candidate
    return command_type(PREVIEW)(f1=guid, f2=[attribute], f3=[value], f4=[EXTRA_ATTRIBUTE_TYPE])


def attack_bonus(database, equipment, rules):
    """Read the flat physical and magical values on currently worn equipment."""
    physical = magical = 0
    applied = store.attributes(database, [stack.guid for stack in equipment.values() if stack.item_id in rules])
    for attribute, value in applied.values():
        if attribute == 7:
            physical += value
        elif attribute == 10:
            magical += value
    return physical, magical
