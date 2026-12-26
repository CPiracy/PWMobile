"""Install and reclaim gems in authored equipment and native role slots."""

from pwm.db import gem_sockets
from pwm.db.gem_sockets import ROLE_SCHEMA as ROLE_SCHEMA
from pwm.db.gem_sockets import SCHEMA as SCHEMA
from pwm.game.global_equipment import WEAPON_SLOT
from pwm.game.global_inventory import MAX_BAG_GUID, add_items, consume_item_stack, load_bag, owned_bag_stack
from pwm.game.local_rules import require
from pwm.protocol.catalog import command_type, single_values, unsigned_arguments

OPERATE_GEM = 10163
SYNC_GEM_SLOTS = 10356
OPERATE_GEM_RESULT = 11732
OPEN_GEM = 242
GEM_MIN_LEVEL = 243
INLAY_GEM = 1
REMOVE_GEM = 2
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


def training_socket_order(payload, *, decoded=None):
    """Decode insertion or withdrawal from the native training slot.

    Args:
        payload: Encoded operation, role slot, and optional source GUID.
        decoded: Optional request model from the dispatcher.

    Returns:
        An operation and its source GUID, or None for an unsupported order.
    """
    if gem_guid := role_socket_gem_guid(payload, decoded=decoded):
        return INLAY_GEM, gem_guid
    fields = single_values(OPERATE_GEM, payload, decoded=decoded)
    withdrawal = {1: REMOVE_GEM, 2: WEAPON_GEM_SLOT}
    if fields in (withdrawal, withdrawal | {3: 2**64 - 1}):
        return REMOVE_GEM, None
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
    if gem_sockets.worn_item_guid(database, role_id, rule.item_id, WEAPON_SLOT) is None:
        return {}
    return _inlay_bound_gem(database, role_id, rule.gem_id, gem_guid)


def _inlay_bound_gem(database, role_id, gem_id, gem_guid):
    """Spend one owned bound stone and save a previously verified empty slot.

    Args:
        database: Caller-owned write transaction.
        role_id: Owner of the empty slot and the stone.
        gem_id: Stone accepted by the selected loadout.
        gem_guid: Inventory stack selected by the player.

    Returns:
        The changed backpack slots, or an empty mapping for an invalid stone.

    Raises:
        IntegrityError: A required inventory or role slot write was suppressed.
    """
    source = owned_bag_stack(database, role_id, gem_guid)
    if source is None or not source[1].bound or source[1].item_id != gem_id:
        return {}
    changes = consume_item_stack(database, role_id, *source, 1)
    gem_sockets.attach_to_role(database, role_id, gem_id, gem_guid)
    return changes


def training_loadout(role, training):
    """Select the lesson requirements for a profession and minimum level.

    Args:
        role: Current character attributes.
        training: Authored native socket lessons.

    Returns:
        The eligible loadout, or None if the training is unavailable.
    """
    if role["level"] >= training.min_level:
        return training.loadouts.get(str(role["profession"]))
    return None


def validate_training_socket(bag):
    """Verify that every configured role can equip the supplied weapon and use its stone.

    Args:
        bag: The active backpack, with equipment metadata resolved.

    Raises:
        ValueError: A loadout lacks bound materials or a weapon available at the training level.
    """
    training = bag.training_socket
    for profession, loadout in training.loadouts.items():
        weapon = bag.items.get(loadout.item_id)
        equipment = bag.equipment.get(loadout.item_id)
        stone = bag.items.get(loadout.gem_id)
        if (
            weapon is None
            or not weapon.bound
            or weapon.max_stack != 1
            or equipment is None
            or equipment.slot != WEAPON_SLOT
            or equipment.profession not in (-1, int(profession))
            or not equipment.min_level <= training.min_level <= equipment.max_level
            or stone is None
            or not stone.bound
            or loadout.gem_id in bag.equipment
        ):
            raise ValueError(f"Training socket loadout {profession} requires a bound weapon and a compatible bound gem")


def training_attack_bonus(database, role_id, training, weapon):
    """Look up the configured physical attack for the installed gem and worn weapon.

    Args:
        database: Transaction containing current role slots.
        role_id: Equipment owner.
        training: Authored weapon and gem pairs.
        weapon: Character's worn weapon stack.

    Returns:
        The flat physical attack bonus, or zero without a matching pair.
    """
    gem_id = gem_sockets.role_gem(database, role_id)
    if gem_id is None or not weapon.bound:
        return 0
    return next(
        (
            loadout.physical_attack_bonus
            for loadout in training.loadouts.values()
            if (loadout.item_id, loadout.gem_id) == (weapon.item_id, gem_id)
        ),
        0,
    )


def issue_training_kit(database, role_id, bag, loadout):
    """Supply the eligible weapon and gem if the role lacks them.

    A worn weapon or installed matching gem already satisfies supply. The
    caller rolls back the acceptance and both grants if either one cannot fit.

    Args:
        database: Transaction recording quest acceptance.
        role_id: Character receiving their training materials.
        bag: Backpack catalog and capacity.
        loadout: Profession's required weapon and gem.

    Returns:
        Updated slots, or None when the required grant cannot fit.

    Raises:
        IntegrityError: A required grant write was suppressed.
    """
    owned = {stack.item_id for stack in load_bag(database, role_id).values() if stack.bound}
    if gem_sockets.worn_item_guid(database, role_id, loadout.item_id, WEAPON_SLOT) is not None:
        owned.add(loadout.item_id)
    if gem_sockets.role_gem(database, role_id) == loadout.gem_id:
        owned.add(loadout.gem_id)
    changes = {}
    for item_id in (loadout.item_id, loadout.gem_id):
        if item_id not in owned:
            grant = add_items(database, role_id, bag, item_id, 1)
            if grant is None:
                return None
            changes.update(grant)
    return changes


def inlay_training_gem(database, role_id, loadout, gem_guid):
    """Inlay in the role's free weapon slot with verified worn equipment.

    Args:
        database: Transaction containing the slot and inventory changes.
        role_id: Character performing the lesson.
        loadout: Authored weapon and compatible gem.
        gem_guid: Source stack selected in the native client.

    Returns:
        The changed slots and actual weapon GUID, or None for a refused order.

    Raises:
        IntegrityError: A required inventory or socket write was suppressed.
    """
    if gem_sockets.role_gem(database, role_id) is not None:
        return None
    weapon_guid = gem_sockets.worn_item_guid(database, role_id, loadout.item_id, WEAPON_SLOT)
    if weapon_guid is not None and (changes := _inlay_bound_gem(database, role_id, loadout.gem_id, gem_guid)):
        return changes, weapon_guid
    return None


def remove_training_gem(database, role_id, bag):
    """Clear the native slot and return one existing bound gem to the backpack.

    Args:
        database: Transaction containing both the inventory and the slot.
        role_id: Owner of the native slot.
        bag: Backpack catalog and capacity.

    Returns:
        The changed slots, or None for an empty slot or an unavailable grant.

    Raises:
        IntegrityError: A required inventory or socket write was suppressed.
    """
    gem_id = gem_sockets.role_gem(database, role_id)
    item = bag.items.get(gem_id)
    if item is None or not item.bound:
        return None
    changes = add_items(database, role_id, bag, gem_id, 1)
    if changes is not None:
        gem_sockets.detach_from_role(database, role_id, gem_id)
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
