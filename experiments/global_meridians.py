"""Persist authored meridian nodes and their manual level."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from global_inventory import consume_item_stack, load_bag, positive_item_integer
from global_wire import blob, integer, scalar_fields


ACTIVATE = 12272
MANUAL_OPERATION = 12836
UPGRADE = 2
SYNC = 10236
INITIAL_SYNC = 1
MANUAL_UPDATE = 2
SLOT_COUNT = 50
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_meridian_nodes (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        manual_id INTEGER NOT NULL,
        slot_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, manual_id, slot_id)
    )
"""

MANUAL_RANK_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_meridian_manual_ranks (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        manual_id INTEGER NOT NULL,
        level INTEGER NOT NULL CHECK (level BETWEEN 2 AND 5),
        PRIMARY KEY (character_id, manual_id)
    )
"""


@dataclass(frozen=True)
class MeridianProfile:
    manual_id: int
    manual_level: int
    min_role_level: int
    material_id: int
    nodes: dict[int, tuple[int, int | None]]
    upgrade_cost: int | None = None


def parse_profile(raw, bag):
    """Validate an authored manual, its material, and its ordered node catalog.

    Dependencies must refer to an earlier node, so a prerequisite chain
    always terminates at a root.

    Args:
        raw: Profile dictionary, or None to disable the feature.
        bag: Parsed backpack catalog for the authored material.

    Returns:
        Validated meridian profile, or None when disabled.

    Raises:
        ValueError: A manual, material, node, or prerequisite is invalid.
    """
    if raw is None:
        return None
    numeric = {"manual_id", "manual_level", "min_role_level", "material_id"}
    if (not isinstance(raw, dict) or raw.keys() - {"upgrade_cost"} != numeric | {"nodes"}
            or not all(positive_item_integer(raw[key]) for key in numeric)
            or bag is None or raw["material_id"] not in bag.items
            or not isinstance(raw["nodes"], list) or not raw["nodes"]):
        raise ValueError("Meridians require a manual, levels, backpack material, and nodes")
    if "upgrade_cost" in raw and (not positive_item_integer(raw["upgrade_cost"]) or raw["manual_level"] >= 5):
        raise ValueError("A manual upgrade requires a positive cost and a starting level below five")
    nodes = {}
    for node in raw["nodes"]:
        if (not isinstance(node, dict) or node.keys() - {"requires"} != {"slot_id", "cost"}
                or not positive_item_integer(node["slot_id"]) or node["slot_id"] >= SLOT_COUNT
                or node["slot_id"] in nodes or not positive_item_integer(node["cost"])):
            raise ValueError("Invalid or duplicate meridian slot or cost")
        prerequisite = node.get("requires")
        if "requires" in node and (not positive_item_integer(prerequisite) or prerequisite not in nodes):
            raise ValueError("Meridian prerequisite must refer to an earlier slot")
        nodes[node["slot_id"]] = (node["cost"], prerequisite)
    return MeridianProfile(**(raw | {"nodes": nodes}))


def request_slot(payload, profile):
    """Read an activation request for one material-funded node in the profile.

    Args:
        payload: Protobuf body of the activation request.
        profile: Enabled authored meridian catalog.

    Returns:
        The requested slot, or None for a malformed or unsupported request.
    """
    try:
        fields = list(scalar_fields(payload, wire_types=dict.fromkeys(range(1, 6), 0)))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if (len(fields) != 5 or len(values) != 5 or values[1] != profile.manual_id
            or values[2] not in profile.nodes or values[3] != 0 or values[4] != 0 or values[5] not in (0, 1)):
        return None
    return values[2]


def requests_upgrade(payload, profile):
    """Check the manual-level operation for the configured manual.

    Args:
        payload: Protobuf body carrying the operation and manual identifier.
        profile: Enabled authored meridian catalog.

    Returns:
        True when the material-funded upgrade can be attempted.
    """
    if profile.upgrade_cost is None:
        return False
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return False
    return len(fields) == 2 and dict(fields) == {1: UPGRADE, 2: profile.manual_id}


def manual_level(database, role_id, profile):
    """Return the configured or persisted level of the selected manual.

    Args:
        database: World database in the caller's transaction.
        role_id: Selected character owning the authored manual.
        profile: Enabled authored meridian catalog.

    Returns:
        The current level, with the configured starting level as a lower bound.
    """
    if profile.upgrade_cost is None:
        return profile.manual_level
    saved = database.execute("""
        SELECT level FROM global_meridian_manual_ranks WHERE character_id = ? AND manual_id = ?
    """, (role_id, profile.manual_id)).fetchone()
    return profile.manual_level if saved is None else max(profile.manual_level, saved[0])


def active_slots(database, role_id, profile):
    """Read active slots belonging to the configured manual.

    Args:
        database: Open connection to the local world database.
        role_id: Selected character.
        profile: Enabled authored meridian catalog.

    Returns:
        Set of saved slot IDs that still belong to the configured manual.
    """
    return {slot for slot, in database.execute("""
        SELECT slot_id FROM global_meridian_nodes WHERE character_id = ? AND manual_id = ?
    """, (role_id, profile.manual_id)) if slot in profile.nodes}


def sync_payload(profile=None, slots=(), *, sync_type=INITIAL_SYNC, level=None):
    """Encode a manual and its slot flags indexed by slot ID.

    Args:
        profile: Authored manual catalog, or None for the empty entry.
        slots: Active slot IDs.
        sync_type: Message mode for initial synchronization or a manual update.
        level: Current saved level, or None to use the configured one.

    Returns:
        Protobuf body of the synchronization message.
    """
    manual_id, manual_level = (profile.manual_id, profile.manual_level) if profile is not None else (0, 0)
    if level is not None:
        manual_level = level
    flags = b"".join(integer(5, slot in slots) for slot in range(SLOT_COUNT))
    manual = integer(1, manual_id) + integer(2, manual_level) + integer(3, 0) + flags
    return integer(1, sync_type) + integer(2, 0) + blob(3, manual)


def activate_node(database, role_id, profile, slot_id):
    """Spend the material and insert the node in the caller's write transaction.

    Args:
        database: Connection in the transaction that validated role ownership and level.
        role_id: Character activating the node.
        profile: Enabled authored meridian catalog.
        slot_id: Validated requested slot.

    Returns:
        Changed backpack slots and the manual update, or None if rejected.

    Raises:
        IntegrityError: A validated write did not affect the required row.
    """
    cost, prerequisite = profile.nodes[slot_id]
    slots = active_slots(database, role_id, profile)
    if slot_id in slots or (prerequisite is not None and prerequisite not in slots):
        return None
    changed = spend_material(database, role_id, profile, cost)
    if changed is None:
        return None
    written = database.execute("""
        INSERT INTO global_meridian_nodes (character_id, manual_id, slot_id) VALUES (?, ?, ?)
    """, (role_id, profile.manual_id, slot_id))
    if written.rowcount != 1:
        raise IntegrityError("Could not save the validated meridian activation")
    slots.add(slot_id)
    level = manual_level(database, role_id, profile)
    return changed, sync_payload(profile, slots, sync_type=MANUAL_UPDATE, level=level)


def upgrade_manual(database, role_id, profile):
    """Apply one authored level increase while preserving the existing nodes.

    Args:
        database: Connection in the transaction that validated role ownership.
        role_id: Character upgrading the prepared manual.
        profile: Enabled catalog with a validated material cost.

    Returns:
        Changed backpack slots and the manual update, or None if refused.

    Raises:
        IntegrityError: A validated write did not affect the required row.
    """
    if manual_level(database, role_id, profile) != profile.manual_level:
        return None
    changed = spend_material(database, role_id, profile, profile.upgrade_cost)
    if changed is None:
        return None
    level = profile.manual_level + 1
    written = database.execute("""
        INSERT INTO global_meridian_manual_ranks (character_id, manual_id, level) VALUES (?, ?, ?)
        ON CONFLICT(character_id, manual_id) DO UPDATE SET level = excluded.level
    """, (role_id, profile.manual_id, level))
    if written.rowcount != 1:
        raise IntegrityError("Could not save the validated manual level")
    slots = active_slots(database, role_id, profile)
    return changed, sync_payload(profile, slots, sync_type=MANUAL_UPDATE, level=level)


def spend_material(database, role_id, profile, cost):
    """Spend the profile's material without committing the caller's transaction.

    Args:
        database: World database in the caller's write transaction.
        role_id: Character whose backpack is charged.
        profile: Enabled catalog containing the material identifier.
        cost: Required positive quantity.

    Returns:
        Updated backpack slots, or None if the balance is insufficient.

    Raises:
        IntegrityError: A validated material spend was not saved.
    """
    stacks = [(slot, stack) for slot, stack in load_bag(database, role_id).items()
              if stack.item_id == profile.material_id]
    if sum(stack.quantity for _, stack in stacks) < cost:
        return None
    changed = {}
    for slot, stack in stacks:
        quantity = min(cost, stack.quantity)
        changed.update(consume_item_stack(database, role_id, slot, stack, quantity))
        cost -= quantity
        if not cost:
            break
    return changed
