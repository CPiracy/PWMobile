"""Persist one authored gem socket on an equipment GUID."""

from sqlite3 import IntegrityError

from pwm.game.global_inventory import MAX_BAG_GUID, consume_item_stack, owned_bag_stack
from pwm.game.local_rules import require
from pwm.protocol.global_wire import blob, integer, scalar_fields

SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_item_gem_sockets (
        guid INTEGER PRIMARY KEY CHECK (guid > 0),
        item_id INTEGER NOT NULL CHECK (item_id > 0),
        gem_item_id INTEGER NOT NULL CHECK (gem_item_id > 0),
        gem_guid INTEGER NOT NULL CHECK (gem_guid > 0)
    )
"""

ROLE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_role_gem_slots (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        gem_item_id INTEGER NOT NULL CHECK (gem_item_id > 0),
        gem_guid INTEGER NOT NULL CHECK (gem_guid > 0)
    )
"""

OPERATE_GEM = 10163
SYNC_GEM_SLOTS = 10356
OPERATE_GEM_RESULT = 11732
OPEN_GEM = 242
GEM_MIN_LEVEL = 243
INLAY_GEM = 1
WEAPON_GEM_SLOT = 0
GEM_SLOT_COUNT = 96
BLADEMASTER = 4


def role_socket_gem_guid(payload):
    """Return a valid source GUID from a native weapon-slot inlay order.

    Args:
        payload: Encoded operation, role slot, and stone stack identifier.

    Returns:
        The requested stack GUID or None for an unsupported order.
    """
    try:
        fields = list(scalar_fields(payload))
    except (ValueError, IndexError):
        return None
    if sorted(tag for tag, _ in fields) != [1, 2, 3]:
        return None
    fields = dict(fields)
    guid = fields[3]
    if (fields[1], fields[2]) == (INLAY_GEM, WEAPON_GEM_SLOT) and type(guid) is int and 0 < guid <= MAX_BAG_GUID:
        return guid
    return None


def role_gem_slots(database, role_id):
    """Encode the current native socket rows for one eligible role.

    Args:
        database: Connection used to read the role's socket state.
        role_id: Identifier of the owning character.

    Returns:
        The slot list containing the saved stone ID or -1 in each empty slot.
    """
    row = database.execute("SELECT gem_item_id FROM lab_role_gem_slots WHERE character_id = ?", (role_id,)).fetchone()
    return b"".join(
        blob(1, integer(1, slot) + integer(2, row[0] if row and slot == WEAPON_GEM_SLOT else -1))
        for slot in range(GEM_SLOT_COUNT)
    )


def inlay_role_gem(database, role, rule, gem_guid):
    """Consume one bound stone and fill the character's empty weapon slot.

    Args:
        database: Connection in the caller's write transaction.
        role: Saved character attributes read in that transaction.
        rule: Opt-in weapon socket profile.
        gem_guid: Inventory stack identifier supplied by the owning role.

    Returns:
        Changed backpack slots or an empty mapping when the order is refused.

    Raises:
        IntegrityError: A required inventory or role slot write was suppressed.
    """
    if role["profession"] != BLADEMASTER or role["level"] < rule.min_level:
        return {}
    role_id = role["id"]
    if (
        database.execute("SELECT 1 FROM lab_role_gem_slots WHERE character_id = ?", (role_id,)).fetchone()
        or not database.execute(
            """
                SELECT 1 FROM global_equipment
                WHERE character_id = ? AND slot = 0 AND item_id = ? AND bound = 1
            """,
            (role_id, rule.item_id),
        ).fetchone()
    ):
        return {}
    source = owned_bag_stack(database, role_id, gem_guid)
    if source is None or not source[1].bound or source[1].item_id != rule.gem_id:
        return {}
    changes = consume_item_stack(database, role_id, *source, 1)
    if (
        database.execute(
            """
        INSERT INTO lab_role_gem_slots (character_id, gem_item_id, gem_guid) VALUES (?, ?, ?)
    """,
            (role_id, rule.gem_id, gem_guid),
        ).rowcount
        != 1
    ):
        raise IntegrityError("Could not save the role gem slot")
    return changes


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
    target = database.execute(
        """
        SELECT slot AS equipped_slot FROM global_equipment
        WHERE character_id = :role AND guid = :guid AND item_id = :item AND bound = 1 AND quantity = 1
        UNION ALL
        SELECT NULL FROM global_bag
        WHERE character_id = :role AND guid = :guid AND item_id = :item AND bound = 1 AND quantity = 1
    """,
        {"role": role_id, "guid": guid, "item": rule.item_id},
    ).fetchone()
    require(target is not None, "gem_socket_item_unavailable", 404)
    saved = database.execute(
        """
        SELECT gem_item_id, gem_guid FROM lab_item_gem_sockets WHERE guid = ? AND item_id = ?
    """,
        (guid, rule.item_id),
    ).fetchone()
    state = {"guid": guid, "item_id": rule.item_id, "gem_item_id": saved["gem_item_id"] if saved else None}
    if gem_guid is None:
        return state, {}
    if saved is not None:
        require(saved["gem_guid"] == gem_guid, "gem_socket_occupied")
        return state, {}

    require(target["equipped_slot"] == equipment_slot, "gem_socket_equipment_required")
    require(role_level >= rule.min_level, "gem_socket_level_required")
    source = owned_bag_stack(database, role_id, gem_guid)
    require(source is not None and source[1].bound and source[1].item_id == rule.gem_id, "gem_socket_gem_unavailable")
    slot, stack = source
    changes = consume_item_stack(database, role_id, slot, stack, 1)
    if (
        database.execute(
            """
        INSERT INTO lab_item_gem_sockets (guid, item_id, gem_item_id, gem_guid) VALUES (?, ?, ?, ?)
    """,
            (guid, rule.item_id, rule.gem_id, gem_guid),
        ).rowcount
        != 1
    ):
        raise IntegrityError("Could not save gem socket")
    return state | {"gem_item_id": rule.gem_id}, changes


def has_worn_gem(database, role_id, rule, *, equipment_slot):
    """Check whether the role is wearing equipment with the configured gem.

    Args:
        database: Connection used to read the role's equipment.
        role_id: Owner of the equipment.
        rule: Authored socket rule for this profile.
        equipment_slot: Current worn slot from the target item's equipment rule.
    Returns:
        Whether a matching installed gem is worn.
    """
    if rule.native_role_slot:
        return (
            database.execute(
                """
            SELECT 1 FROM global_equipment AS equipment
            JOIN lab_role_gem_slots AS socket USING (character_id)
            WHERE equipment.character_id = ? AND equipment.item_id = ? AND equipment.bound = 1
                  AND equipment.slot = ? AND socket.gem_item_id = ?
        """,
                (role_id, rule.item_id, equipment_slot, rule.gem_id),
            ).fetchone()
            is not None
        )
    worn = database.execute(
        """
        SELECT 1
        FROM global_equipment AS equipment
        JOIN lab_item_gem_sockets AS socket USING (guid, item_id)
        WHERE equipment.character_id = ? AND equipment.item_id = ? AND equipment.bound = 1
              AND equipment.slot = ? AND socket.gem_item_id = ?
    """,
        (role_id, rule.item_id, equipment_slot, rule.gem_id),
    ).fetchone()
    return worn is not None
