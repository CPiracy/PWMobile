"""Persist one authored gem socket on an equipment GUID."""

from sqlite3 import IntegrityError

from global_inventory import consume_item_stack, owned_bag_stack
from local_rules import require


SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_item_gem_sockets (
        guid INTEGER PRIMARY KEY CHECK (guid > 0),
        item_id INTEGER NOT NULL CHECK (item_id > 0),
        gem_item_id INTEGER NOT NULL CHECK (gem_item_id > 0),
        gem_guid INTEGER NOT NULL CHECK (gem_guid > 0)
    )
"""


def gem_socket_state(database, role_id, guid, rule, gem_guid, *, equipment_slot, role_level):
    """Read or fill one socket, preserving the original order for replay.

    The target can be read in either pack. A new installation requires the
    configured equipment slot and minimum role level, and consumes one gem
    in the same transaction.

    Args:
        database: Connection in the caller's read or write transaction.
        role_id: Owner of the target and the source material.
        guid: Instance identifier of the configured target item.
        rule: Authored target item, gem and bonus.
        gem_guid: Selected source stack GUID, or None to read the socket.
        equipment_slot: Current worn slot from the target item's equipment rule.
        role_level: Saved character level read in the current transaction.
    Returns:
        The slot state and any changed backpack slot.
    Raises:
        local_rules.RuleError: The item or installation order is incompatible.
        IntegrityError: A required inventory or socket write was suppressed.
    """
    target = database.execute("""
        SELECT slot AS equipped_slot FROM global_equipment
        WHERE character_id = :role AND guid = :guid AND item_id = :item AND bound = 1 AND quantity = 1
        UNION ALL
        SELECT NULL FROM global_bag
        WHERE character_id = :role AND guid = :guid AND item_id = :item AND bound = 1 AND quantity = 1
    """, {"role": role_id, "guid": guid, "item": rule.item_id}).fetchone()
    require(target is not None, "gem_socket_item_unavailable", 404)
    saved = database.execute("""
        SELECT gem_item_id, gem_guid FROM lab_item_gem_sockets WHERE guid = ? AND item_id = ?
    """, (guid, rule.item_id)).fetchone()
    state = {"guid": guid, "item_id": rule.item_id, "gem_item_id": saved["gem_item_id"] if saved else None}
    if gem_guid is None:
        return state, {}
    if saved is not None:
        require(saved["gem_guid"] == gem_guid, "gem_socket_occupied")
        return state, {}

    require(target["equipped_slot"] == equipment_slot, "gem_socket_equipment_required")
    require(role_level >= rule.min_level, "gem_socket_level_required")
    source = owned_bag_stack(database, role_id, gem_guid)
    require(source is not None and source[1].bound and source[1].item_id == rule.gem_id,
            "gem_socket_gem_unavailable")
    slot, stack = source
    changes = consume_item_stack(database, role_id, slot, stack, 1)
    if database.execute("""
        INSERT INTO lab_item_gem_sockets (guid, item_id, gem_item_id, gem_guid) VALUES (?, ?, ?, ?)
    """, (guid, rule.item_id, rule.gem_id, gem_guid)).rowcount != 1:
        raise IntegrityError("Could not save gem socket")
    return state | {"gem_item_id": rule.gem_id}, changes


def socket_strength_bonus(database, role_id, rule, *, equipment_slot):
    """Get the configured private strength bonus from the committed equipment.

    Args:
        database: Connection used to read the role's equipment.
        role_id: Owner of the equipment.
        rule: Authored socket rule for this profile.
        equipment_slot: Current worn slot from the target item's equipment rule.
    Returns:
        The extra strength if a matching installed gem is worn, otherwise zero.
    """
    worn = database.execute("""
        SELECT 1
        FROM global_equipment AS equipment
        JOIN lab_item_gem_sockets AS socket USING (guid, item_id)
        WHERE equipment.character_id = ? AND equipment.item_id = ? AND equipment.bound = 1
              AND equipment.slot = ? AND socket.gem_item_id = ?
    """, (role_id, rule.item_id, equipment_slot, rule.gem_id)).fetchone()
    return rule.strength_bonus if worn is not None else 0
