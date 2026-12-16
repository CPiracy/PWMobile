"""Persistent movement between the Global backpack and equipment pack."""

from sqlite3 import IntegrityError

from pwm.game.global_inventory import EQUIPPED_CONTAINER_SLOT, Stack, load_bag, owned_bag_stack, positive_item_integer
from pwm.protocol.global_wire import blob, integer, scalar_fields

EQUIP_ITEM = 11816
UNEQUIP_ITEM = 10657
START_KIT_PACK = 11690
PUT_KIT_PACK = 11498
TAKE_KIT_PACK = 11788
SYNC_KIT_PACK = 11555
KIT_PACK_SLOTS = 8
EQUIPMENT_PACK = 1
WEAPON_SLOT = 0
SACK_CLIENT_SLOT = 14
STARPLATE_SLOT = 16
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


EQUIPPED_CONTAINER_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_equipped_container (
        guid INTEGER PRIMARY KEY CHECK (guid > 0),
        container_guid INTEGER NOT NULL REFERENCES global_equipment (guid) ON DELETE CASCADE,
        slot INTEGER NOT NULL CHECK (slot >= 0),
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound IN (0, 1)),
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        UNIQUE (container_guid, slot)
    )
"""


def load_equipped_container(database, container_guid):
    """Load the stacks belonging to one equipped container instance."""
    return {
        slot: Stack(item_id, guid, bool(bound), quantity)
        for slot, item_id, guid, bound, quantity in database.execute(
            """
                SELECT slot, item_id, guid, bound, quantity FROM global_equipped_container
                WHERE container_guid = ? ORDER BY slot
            """,
            (container_guid,),
        )
    }


def move_container_stack(database, profile, role_id, container_guid, guid, *, deposit, quantity=None):
    """Move a whole stack to the first free slot in the other pack.

    A request carrying a quantity can move only the exact current stack.
    Keep the original GUID through the caller's transaction.

    Args:
        database: Connection in the caller's write transaction.
        profile: Bag capacity and equipped container rules.
        role_id: Owner of the backpack.
        container_guid: Equipped container belonging to that owner.
        guid: Source stack identifier.
        deposit: Move from the backpack into the equipped container.
        quantity: Expected current stack quantity, or None for a whole-stack action.

    Returns:
        Changed backpack slots or None when the transfer is rejected.

    Raises:
        IntegrityError: A validated item move was not saved.
    """
    contents = load_equipped_container(database, container_guid)
    if deposit:
        source = owned_bag_stack(database, role_id, guid)
        if source is None or source[1].item_id not in profile.items or source[1].item_id in profile.equipment:
            return None
        slot, stack = source
        occupied, capacity = contents, profile.container.slots
        origin = ("global_bag", "character_id", role_id)
        destination = ("global_equipped_container", "container_guid", container_guid)
    else:
        source = next(((slot, stack) for slot, stack in contents.items() if stack.guid == guid), None)
        if source is None:
            return None
        slot, stack = source
        occupied, capacity = load_bag(database, role_id), profile.slots
        origin = ("global_equipped_container", "container_guid", container_guid)
        destination = ("global_bag", "character_id", role_id)

    if quantity is not None and stack.quantity != quantity:
        return None
    free_slot = next((index for index in range(capacity) if index not in occupied), None)
    if free_slot is None:
        return None
    table, owner_column, owner_id = origin
    removed = database.execute(f"DELETE FROM {table} WHERE {owner_column} = ? AND guid = ?", (owner_id, guid))
    table, owner_column, owner_id = destination
    saved = database.execute(
        f"""
        INSERT INTO {table} (guid, {owner_column}, slot, item_id, bound, quantity)
        VALUES (?, ?, ?, ?, ?, ?)
    """,
        (guid, owner_id, free_slot, stack.item_id, stack.bound, stack.quantity),
    )
    if removed.rowcount != 1 or saved.rowcount != 1:
        raise IntegrityError("Could not move the validated container stack")
    return {slot: None} if deposit else {free_slot: stack}


def kit_pack_transfer(payload):
    """Decode the shared payload for KitPack deposit and withdrawal.

    Args:
        payload: Protobuf body carrying the stack GUID and whole-stack count.

    Returns:
        The GUID and quantity, or None if either field is absent or invalid.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == 2 and values.keys() == {1, 2} and 0 < values[1] < 2**63 and positive_item_integer(values[2]):
        return values[1], values[2]
    return None


def kit_pack_message(capacity, contents):
    """Encode a complete snapshot of the opted-in character's KitPack.

    The client stores eight positions and indexes both repeated fields by slot.
    Include empty placeholders and mark positions beyond the configured size locked.

    Args:
        capacity: Configured number of accessible positions.
        contents: Item stacks keyed by their stored slot indices.

    Returns:
        The serialized snapshot with all item and lock positions.
    """
    empty = Stack(-1, 0, False, 0)
    items = b"".join(blob(2, contents.get(slot, empty).packet()) for slot in range(KIT_PACK_SLOTS))
    locks = b"".join(integer(3, slot >= capacity) for slot in range(KIT_PACK_SLOTS))
    return integer(1, capacity) + items + locks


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
    return {
        slot: Stack(item_id, guid, bool(bound), quantity)
        for slot, item_id, guid, bound, quantity in database.execute(
            """
                SELECT slot, item_id, guid, bound, quantity FROM global_equipment
                WHERE character_id = ? ORDER BY slot
            """,
            (role_id,),
        )
    }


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
    row = database.execute(
        f"""
        SELECT slot, item_id, bound, quantity FROM {source} WHERE character_id = ? AND guid = ?
    """,
        (role_id, guid),
    ).fetchone()
    if row is None:
        return None
    source_slot, item_id, bound, quantity = row
    replaced = None
    if equip:
        rule = profile.equipment.get(item_id)
        if (
            rule is None
            or quantity != 1
            or not rule.min_level <= role["level"] <= rule.max_level
            or rule.profession not in (-1, role["profession"])
        ):
            return None
        destination_slot = rule.slot
        replaced = load_equipment(database, role_id).get(destination_slot)
        if replaced is not None and destination_slot != WEAPON_SLOT:
            return None
    else:
        if (
            source_slot == EQUIPPED_CONTAINER_SLOT
            and database.execute(
                "SELECT 1 FROM global_equipped_container WHERE container_guid = ? LIMIT 1",
                (guid,),
            ).fetchone()
        ):
            return None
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
        inserted = database.execute(
            """
            INSERT INTO global_bag (guid, character_id, slot, item_id, bound, quantity)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (replaced.guid, role_id, source_slot, replaced.item_id, replaced.bound, replaced.quantity),
        )
        if inserted.rowcount != 1:
            raise IntegrityError("Could not return the replaced equipment item to the backpack")
    inserted = database.execute(
        f"""
        INSERT INTO {destination} (guid, character_id, slot, item_id, bound, quantity)
        VALUES (?, ?, ?, ?, ?, ?)
    """,
        (guid, role_id, destination_slot, item_id, bound, quantity),
    )
    if inserted.rowcount != 1:
        raise IntegrityError("Could not store the equipment transfer destination item")
    return source_slot, destination_slot, Stack(item_id, guid, bool(bound), quantity), replaced
