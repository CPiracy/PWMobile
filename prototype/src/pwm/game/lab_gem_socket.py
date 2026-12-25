"""Persist one authored gem socket on an equipment GUID."""

from pwm.db import gem_sockets
from pwm.db.gem_sockets import ROLE_SCHEMA as ROLE_SCHEMA
from pwm.db.gem_sockets import SCHEMA as SCHEMA
from pwm.game.global_inventory import MAX_BAG_GUID, consume_item_stack, owned_bag_stack
from pwm.game.local_rules import require
from pwm.protocol.catalog import command_type, unsigned_arguments

OPERATE_GEM = 10163
SYNC_GEM_SLOTS = 10356
OPERATE_GEM_RESULT = 11732
OPEN_GEM = 242
GEM_MIN_LEVEL = 243
INLAY_GEM = 1
WEAPON_GEM_SLOT = 0
GEM_SLOT_COUNT = 96
BLADEMASTER = 4


def role_socket_gem_guid(payload, *, decoded=None):
    """Return a valid source GUID from a native weapon-slot inlay order.

    Args:
        payload: Encoded operation, role slot, and stone stack identifier.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested stack GUID or None for an unsupported order.
    """
    args = unsigned_arguments(OPERATE_GEM, payload, 3, decoded=decoded)
    if args and args[:2] == (INLAY_GEM, WEAPON_GEM_SLOT) and 0 < args[2] <= MAX_BAG_GUID:
        return args[2]
    return None


def role_gem_slots(database, role_id):
    """Encode the current native socket rows for one eligible role.

    Args:
        database: Connection used to read the role's socket state.
        role_id: Identifier of the owning character.

    Returns:
        The slot list containing the saved stone ID or -1 in each empty slot.
    """
    gem = gem_sockets.role_gem(database, role_id)
    slots = command_type(SYNC_GEM_SLOTS)()
    for slot in range(GEM_SLOT_COUNT):
        slots.f1.add(f1=slot, f2=gem if gem and slot == WEAPON_GEM_SLOT else -1)
    return slots.SerializeToString()


def role_socket_available(database, role, rule):
    """Check that the configured character slot can still receive a new gem.

    The character can equip an eligible weapon later.

    Args:
        database: Transaction containing current role slots.
        role: Saved character attributes.
        rule: Opt-in weapon socket profile.

    Returns:
        Whether the role meets the eligibility rules and its slot is empty.
    """
    return (
        role["profession"] == BLADEMASTER
        and role["level"] >= rule.min_level
        and gem_sockets.role_gem(database, role["id"]) is None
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
    if not role_socket_available(database, role, rule):
        return {}
    role_id = role["id"]
    if not gem_sockets.wears_item(database, role_id, rule.item_id, WEAPON_GEM_SLOT):
        return {}
    source = owned_bag_stack(database, role_id, gem_guid)
    if source is None or not source[1].bound or source[1].item_id != rule.gem_id:
        return {}
    changes = consume_item_stack(database, role_id, *source, 1)
    gem_sockets.attach_to_role(database, role_id, rule.gem_id, gem_guid)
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
    target = gem_sockets.target(database, role_id, guid, rule.item_id)
    require(target is not None, "gem_socket_item_unavailable", 404)
    saved = gem_sockets.item_gem(database, guid, rule.item_id)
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
    gem_sockets.attach_to_item(database, guid, rule.item_id, rule.gem_id, gem_guid)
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
    return gem_sockets.has_worn_gem(database, role_id, rule, equipment_slot)
