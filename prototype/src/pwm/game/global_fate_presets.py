"""Persist the active preset of the local Fate Chart profile."""

from pwm.db import fate
from pwm.db.fate import SCHEMA as SCHEMA
from pwm.db.fate import active_preset as active_preset
from pwm.db.fate import create_slot_schema as create_slot_schema
from pwm.db.fate import create_upgrade_schema as create_upgrade_schema
from pwm.db.roles import role_exists
from pwm.db.transaction import savepoint
from pwm.game.global_inventory import spend_material
from pwm.protocol.catalog import command_type, unsigned_arguments

OPEN_FATE_CHART = 2135
SELECT_PRESET = 12723
SYNC_FATE = 10525


def requested_preset(payload, *, decoded=None):
    """Decode the selected preset after checking the three client slot indices.

    Args:
        payload: Encoded body of the preset selection request.
        decoded: Optional request model from the dispatcher.

    Returns:
        The selected index, or None for a malformed or unknown selection.
    """
    args = unsigned_arguments(SELECT_PRESET, payload, 1, decoded=decoded)
    return args[0] if args and args[0] in range(3) else None


def snapshot(database, role_id, *, selected=None):
    """Read the authoritative preset after an optional selection.

    This profile has no Fate Chip or cultivation stage. The client refresh
    consumes these values together with the active index.

    Args:
        database: World database in the caller's transaction.
        role_id: Selected character that owns the preset.
        selected: New preset index, or None for a read-only snapshot.

    Returns:
        The encoded Fate Chart snapshot.

    Raises:
        pwm.db.errors.Error: SQLite could not record or read the state.
    """
    preset = fate.select_preset(database, role_id, selected)
    return command_type(SYNC_FATE)(f1=0, f2=0, f3=0, f5=preset).SerializeToString()


def slots(database, role_id, *, allowed_slots):
    """Read valid item GUIDs for the selected preset.

    Recheck ownership and compatibility against the current backpack so stale
    rows can never restore an item that is no longer available to the role.

    Args:
        database: World database in the caller's transaction.
        role_id: Character whose selected preset is requested.
        allowed_slots: Mapping of slot IDs to compatible item ID collections.

    Returns:
        A mapping from valid slot IDs to backpack GUIDs.
    """
    preset_id = active_preset(database, role_id)
    return {slot: guid for slot, guid, _ in compatible_slots(database, role_id, preset_id, allowed_slots=allowed_slots)}


def compatible_slots(database, role_id, preset_id, *, allowed_slots):
    """Yield the owned items that still meet the selected preset's slot rules.

    Args:
        database: World database in the caller's transaction.
        role_id: Character who owns the items.
        preset_id: Preset index, or None when no role was found.
        allowed_slots: Mapping of slot IDs to compatible item ID collections.

    Yields:
        The slot ID, backpack GUID and item ID for each compatible item.
    """
    if preset_id is not None:
        for slot, guid, item in fate.equipped(database, role_id, preset_id):
            if item in allowed_slots.get(slot, ()):
                yield slot, guid, item


def update_slot(database, role_id, preset_id, slot_id, item_guid, *, allowed_slots):
    """Set or clear one item in the selected Fate preset.

    Args:
        database: World database in the caller's transaction.
        role_id: Character whose preset is being changed.
        preset_id: Preset index selected by the character.
        slot_id: Configured Fate Chart slot.
        item_guid: Unique backpack GUID, or None to clear this slot.
        allowed_slots: Mapping of slot IDs to compatible item ID collections.

    Returns:
        Whether the requested slot update was accepted.

    Raises:
        IntegrityError: A valid change did not reach storage.
    """
    if (
        type(preset_id) is not int
        or preset_id not in range(3)
        or type(slot_id) is not int
        or not 0 <= slot_id < 2**31
        or active_preset(database, role_id) != preset_id
    ):
        return False
    if item_guid is None:
        return fate.clear_slot(database, role_id, preset_id, slot_id) or slot_id in allowed_slots
    if slot_id not in allowed_slots:
        return False
    if type(item_guid) is not int or not 0 < item_guid <= 2**63 - 1:
        return False
    item_id = fate.single_item(database, role_id, item_guid)
    if item_id is None or item_id not in allowed_slots[slot_id]:
        return False
    return fate.set_slot(database, role_id, preset_id, slot_id, item_guid)


def upgrade(database, role_id, guid, *, item_ids, material_id, quantity, selected=None):
    """Upgrade one eligible owned item and spend its material atomically.

    Args:
        database: World database in the caller's write transaction.
        role_id: Character that owns the item and pays the material.
        guid: Unique GUID of the eligible single backpack item.
        item_ids: Item IDs eligible for this authored upgrade.
        material_id: Item ID required for the upgrade.
        quantity: Positive quantity of material required.
        selected: Optional exact backpack GUID and amount pairs supplied by the client.

    Returns:
        Changed backpack slots, or None when the upgrade was refused.
    """
    if (
        type(guid) is not int
        or not 0 < guid <= 2**63 - 1
        or type(material_id) is not int
        or material_id <= 0
        or type(quantity) is not int
        or quantity <= 0
        or material_id in item_ids
    ):
        return None
    if not role_exists(database, role_id):
        return None
    item = fate.single_item(database, role_id, guid)
    if item is None or item not in item_ids or fate.has_upgrade(database, guid):
        return None
    with savepoint(database) as rollback:
        changes = spend_material(database, role_id, material_id, quantity, selected=selected)
        if changes is None or not fate.add_upgrade(database, guid):
            rollback()
            return None
        return changes


def upgraded(database, guid):
    """Check whether an existing backpack item owns the authored upgrade.

    Args:
        database: World database in the caller's transaction.
        guid: Unique GUID of the backpack item.

    Returns:
        Whether the still-existing item has the upgrade.
    """
    if type(guid) is not int or not 0 < guid <= 2**63 - 1:
        return False
    return fate.has_upgrade(database, guid, in_bag=True)
