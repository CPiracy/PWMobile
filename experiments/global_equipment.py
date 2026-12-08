"""Persistent movement between the Global backpack and equipment pack."""

from sqlite3 import IntegrityError

from global_inventory import Stack, load_bag
from global_wire import scalar_fields


EQUIP_ITEM = 11816
UNEQUIP_ITEM = 10657
EQUIPMENT_PACK = 1
WEAPON_SLOT = 0
MAX_EQUIPMENT_SLOT = 24
EQUIPMENT_SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS global_equipment (
        guid INTEGER PRIMARY KEY,
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        slot INTEGER NOT NULL CHECK (slot BETWEEN 0 AND {MAX_EQUIPMENT_SLOT}),
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound IN (0, 1)),
        quantity INTEGER NOT NULL CHECK (quantity = 1),
        UNIQUE (character_id, slot)
    )
"""


def equipment_guid(payload, *, equip):
    """Read an ordinary equip or unequip request without emblem transfer."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0} if equip else {1: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    guid = values.get(1, 0)
    if len(values) == len(fields) and 0 < guid < 2**63 and values.get(2, 0) == 0:
        return guid
    return None


def weapon_visual_id(profile, item_id):
    """Resolve the character weapon visual for a catalogued item."""
    rule = profile.equipment.get(item_id)
    if rule is not None and rule.slot == WEAPON_SLOT:
        return rule.visual_id
    return None


def load_equipment(database, role_id):
    """Load equipment for the initial client snapshot."""
    return {slot: Stack(item_id, guid, bool(bound), quantity)
            for slot, item_id, guid, bound, quantity in database.execute("""
                SELECT slot, item_id, guid, bound, quantity FROM global_equipment
                WHERE character_id = ? ORDER BY slot
            """, (role_id,))}


def move_equipment(database, profile, role, guid, *, equip):
    """Transfer a whole item and return any replaced weapon to its backpack slot.

    Args:
        database: Connection in the caller's write transaction.
        profile: Backpack capacity and equipment eligibility rules.
        role: Owner whose level and profession govern equipment eligibility.
        guid: Identifier of the item to transfer.
        equip: Whether to equip the item or return it to the backpack.

    Returns:
        Source slot, destination slot, moved stack, and optional replaced stack,
        or None if the transfer is refused.

    Raises:
        IntegrityError: A validated write did not affect exactly one row.
    """
    source, destination = "global_bag", "global_equipment"
    if not equip:
        source, destination = destination, source
    role_id = role["id"]
    row = database.execute(f"""
        SELECT slot, item_id, bound, quantity FROM {source} WHERE character_id = ? AND guid = ?
    """, (role_id, guid)).fetchone()
    if row is None:
        return None
    source_slot, item_id, bound, quantity = row
    replaced = None
    if equip:
        rule = profile.equipment.get(item_id)
        if (rule is None or quantity != 1 or not rule.min_level <= role["level"] <= rule.max_level
                or rule.profession not in (-1, role["profession"])):
            return None
        destination_slot = rule.slot
        replaced = load_equipment(database, role_id).get(destination_slot)
        if replaced is not None and destination_slot != WEAPON_SLOT:
            return None
    else:
        occupied = load_bag(database, role_id)
        destination_slot = next((slot for slot in range(profile.slots) if slot not in occupied), None)
        if destination_slot is None:
            return None

    removed = database.execute(f"DELETE FROM {source} WHERE character_id = ? AND guid = ?", (role_id, guid))
    if removed.rowcount != 1:
        raise IntegrityError("Could not remove the equipment transfer source item")
    if replaced is not None:
        removed = database.execute("DELETE FROM global_equipment WHERE guid = ?", (replaced.guid,))
        if removed.rowcount != 1:
            raise IntegrityError("Could not remove the replaced equipment item")
        inserted = database.execute("""
            INSERT INTO global_bag (guid, character_id, slot, item_id, bound, quantity)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (replaced.guid, role_id, source_slot, replaced.item_id, replaced.bound, replaced.quantity))
        if inserted.rowcount != 1:
            raise IntegrityError("Could not return the replaced equipment item to the backpack")
    inserted = database.execute(f"""
        INSERT INTO {destination} (guid, character_id, slot, item_id, bound, quantity)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (guid, role_id, destination_slot, item_id, bound, quantity))
    if inserted.rowcount != 1:
        raise IntegrityError("Could not store the equipment transfer destination item")
    return source_slot, destination_slot, Stack(item_id, guid, bool(bound), quantity), replaced
