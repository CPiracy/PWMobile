"""Verify, persist and project native equipment-slot engraving."""

from collections import Counter

from pwm.db import engraving
from pwm.db.equipment import MAX_EQUIPMENT_SLOT
from pwm.db.errors import IntegrityError
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_equipment import load_equipment
from pwm.game.global_inventory import load_bag, spend_material
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.catalog import command_type, unsigned_arguments

REQUEST, AUTO, RESULT, SNAPSHOT = 12547, 11593, 10339, 10121
OPEN_ENGRAVING, OPEN_AUTO, MAX_RANK, OPEN_RESONANCE, OPEN_AUTO_RANK = 514, 515, 516, 723, 2020
PHYSICAL_ATTACK = (8, 9)
MAGIC_ATTACK = (11, 12)


def validate_rules(profile, bag):
    """Resolve the configured slots and materials against the running world."""
    if profile is None:
        return {}
    if bag is None:
        raise ValueError("Engraving requires a backpack catalog")
    rules = {}
    for rule in profile.rules:
        key = (rule.equipment_slot, rule.attribute_id)
        thresholds = [rank.experience for rank in rule.ranks]
        if (
            key in rules
            or rule.equipment_slot > MAX_EQUIPMENT_SLOT
            or rule.equipment_slot not in {equipment.slot for equipment in bag.equipment.values()}
            or len(rule.professions) != len(set(rule.professions))
            or thresholds != sorted(thresholds)
            or any(rank.material_id not in bag.items or rank.gain > rank.experience for rank in rule.ranks)
        ):
            raise ValueError(f"Invalid engraving rule for slot {key[0]} attribute {key[1]}")
        rules[key] = rule
    return rules


def game_config(rules):
    """Advertise native engraving controls and the highest authored rank."""
    return {
        OPEN_ENGRAVING: True,
        OPEN_AUTO: True,
        MAX_RANK: max(len(rule.ranks) for rule in rules.values()),
        OPEN_RESONANCE: False,
        OPEN_AUTO_RANK: True,
    }


def order(message, payload, decoded):
    """Accept an exact native slot and attribute, and optionally a rank increase."""
    fields = unsigned_arguments(message, payload, 2 if message == REQUEST else 3, decoded=decoded)
    if fields is None:
        return None
    if message == REQUEST:
        return (*fields, 0)
    return fields if fields[2] in (1, 2, 5, 10) else None


def result_message(slot, attribute, rank, experience, *, accepted):
    """Report a normal engraving result or the client's rejection code."""
    return command_type(RESULT)(f1=0 if accepted else -1, f2=slot, f3=attribute, f4=experience, f5=rank, f6=0)


def snapshot(database, role_id):
    """Restore progress in client equipment-slot order."""
    state = command_type(SNAPSHOT)()
    for _ in range(MAX_EQUIPMENT_SLOT + 1):
        state.f1.add()
    for (slot, attribute), (rank, experience) in engraving.slot_progress(database, role_id).items():
        state.f1[slot].f1.add(f1=attribute, f2=rank, f3=experience)
    return state


def _advance(rank, experience, ranks, levels):
    """Calculate the full price of a single application or a native auto order."""
    needed = Counter()
    silver = 0
    for rule in ranks[rank : rank + (levels or 1)]:
        remaining = rule.experience - experience
        applications = (remaining + rule.gain - 1) // rule.gain if levels else 1
        experience += applications * rule.gain
        if experience >= rule.experience:
            rank += 1
            experience -= rule.experience
        needed[rule.material_id] += applications * rule.material_count
        silver += applications * rule.silver
    return rank, experience if rank < len(ranks) else 0, needed, silver


def _material_sources(database, role_id, materials, *, kitbag):
    """Resolve available amounts in the backpack and optional materials bag."""
    sources = {}
    remaining = materials.copy()
    for is_kitbag in (False, True) if kitbag else (False,):
        quantities = Counter()
        for stack in load_bag(database, role_id, kitbag=is_kitbag).values():
            quantities[stack.item_id] += stack.quantity
        for material, amount in remaining.items():
            if count := min(quantities[material], amount):
                sources[(is_kitbag, material)] = count
                remaining[material] -= count
    return None if any(remaining.values()) else sources


def apply(database, role, rule, levels, initial_silver, *, kitbag):
    """Spend the full price and save the verified role-slot update in one transaction."""
    role_id = role["id"]
    slot, attribute = rule.equipment_slot, rule.attribute_id
    if role["profession"] not in rule.professions or slot not in load_equipment(database, role_id):
        return None
    rank, experience = engraving.slot_progress(database, role_id).get((slot, attribute), (0, 0))
    if rank + (levels or 1) > len(rule.ranks) or experience >= rule.ranks[rank].experience:
        return None
    rank, experience, materials, silver = _advance(rank, experience, rule.ranks, levels)
    balance = wallet_balance(database, role_id, SILVER_COIN, initial_silver)
    if balance < silver or (sources := _material_sources(database, role_id, materials, kitbag=kitbag)) is None:
        return None
    slots, material_slots = {}, {}
    for (is_kitbag, material), count in sources.items():
        changes = spend_material(database, role_id, material, count, kitbag=is_kitbag)
        if changes is None:
            raise IntegrityError("Could not spend the verified engraving materials")
        (material_slots if is_kitbag else slots).update(changes)
    save_wallet_balance(database, role_id, SILVER_COIN, balance - silver)
    engraving.save_progress(database, role_id, slot, attribute, rank, experience)
    return rank, experience, slots, material_slots, balance - silver


def attack_bonus(database, role_id, profession, rules, equipped, attributes):
    """Project trained values only for equipment slots the role currently wears."""
    totals = dict.fromkeys(attributes, 0)
    for key, (rank, _) in engraving.slot_progress(database, role_id).items():
        slot, attribute = key
        if (
            attribute in totals
            and slot in equipped
            and (rule := rules.get(key)) is not None
            and profession in rule.professions
            and 0 < rank <= len(rule.ranks)
        ):
            totals[attribute] += rule.ranks[rank - 1].value
    return tuple(totals.values())
