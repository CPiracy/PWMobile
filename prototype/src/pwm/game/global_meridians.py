"""Persist authored meridian nodes and their manual level."""

from dataclasses import dataclass, field
from sqlite3 import IntegrityError

from pwm.game.global_inventory import AUTO_USE_RANK_ONE, positive_item_integer, spend_material
from pwm.protocol.global_wire import blob, integer, scalar_fields

ACTIVATE = 12272
MANUAL_OPERATION = 12836
MANUAL_OPERATION_RESULT = 11963
LEARN = 1
UPGRADE = 2
SYNC = 10236
INITIAL_SYNC = 1
MANUAL_UPDATE = 2
PAGE_COSTS = (30, 30, 60, 90, 90)
PAGE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_manual_points (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        manual_id INTEGER NOT NULL,
        points INTEGER NOT NULL CHECK (points BETWEEN 0 AND 300),
        PRIMARY KEY (character_id, manual_id)
    )
"""
SLOT_COUNT = 50
OPEN_MANUAL = 1824
OPEN_MERIDIANS = 2185
OPEN_MERIDIAN_OPERATION = 2186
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
MANUAL_LEARNING_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_meridian_manual_learned (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        manual_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, manual_id)
    )
"""


@dataclass(frozen=True)
class RankOneSalvage:
    book_id: int
    reserve: int
    reward_id: int


@dataclass(frozen=True)
class MeridianProfile:
    manual_id: int
    manual_level: int
    min_role_level: int
    material_id: int
    nodes: dict[int, tuple[int, tuple[int, ...]]]
    upgrade_cost: int | None = None
    learn_material_id: int | None = None
    page_item_id: int | None = None
    page_salvage: tuple[int, int] | None = None
    rank_one_salvage: RankOneSalvage | None = None
    node_luck_bonuses: dict[int, int] = field(default_factory=dict)
    node_critical_bonuses: dict[int, int] = field(default_factory=dict)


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
    optional = {"upgrade_cost", "learn_material_id", "page_item_id", "page_salvage", "rank_one_salvage"}
    if (
        not isinstance(raw, dict)
        or raw.keys() - optional != numeric | {"nodes"}
        or not all(positive_item_integer(raw[key]) for key in numeric)
        or bag is None
        or raw["material_id"] not in bag.items
        or not isinstance(raw["nodes"], list)
        or not raw["nodes"]
    ):
        raise ValueError("Meridians require a manual, levels, backpack material, and nodes")
    if "page_item_id" in raw:
        page = raw["page_item_id"]
        if (
            not positive_item_integer(page)
            or page not in bag.items
            or page == raw["material_id"]
            or raw["manual_level"] != 1
            or {"upgrade_cost", "learn_material_id"} & raw.keys()
        ):
            raise ValueError("Manual pages require a distinct item and replace the old learning and upgrade costs")
    if "rank_one_salvage" in raw:
        rule = raw["rank_one_salvage"]
        if (
            not isinstance(rule, dict)
            or rule.keys() != {"book_id", "reserve", "reward_id"}
            or not all(map(positive_item_integer, rule.values()))
        ):
            raise ValueError("Rank one salvage needs a book, reserve and reward")
        salvage = RankOneSalvage(**rule)
        book = bag.items.get(salvage.book_id)
        if (
            book is None
            or book.max_stack != 1
            or book.auto_use_category not in (None, AUTO_USE_RANK_ONE)
            or salvage.reward_id not in bag.items
            or salvage.reward_id == salvage.book_id
            or {salvage.book_id, salvage.reward_id}
            & {raw["material_id"], raw.get("page_item_id"), raw.get("learn_material_id")}
        ):
            raise ValueError("Rank one salvage requires distinct book and reward items")
        raw = raw | {"rank_one_salvage": salvage}
    if "page_salvage" in raw:
        reward = raw["page_salvage"]
        if (
            "page_item_id" not in raw
            or not isinstance(reward, dict)
            or reward.keys() != {"item_id", "quantity"}
            or not all(map(positive_item_integer, reward.values()))
            or reward["item_id"] not in bag.items
            or reward["item_id"] == raw["page_item_id"]
        ):
            raise ValueError("Manual page salvage requires a distinct configured reward")
        raw = raw | {"page_salvage": (reward["item_id"], reward["quantity"])}
    if "upgrade_cost" in raw and (not positive_item_integer(raw["upgrade_cost"]) or raw["manual_level"] >= 5):
        raise ValueError("A manual upgrade requires a positive cost and a starting level below five")
    if "learn_material_id" in raw:
        material = raw["learn_material_id"]
        if (
            not positive_item_integer(material)
            or material not in bag.items
            or material == raw["material_id"]
            or raw["manual_level"] != 1
        ):
            raise ValueError("Learning a manual requires a distinct backpack material and starting level one")
    nodes = {}
    luck_bonuses = {}
    critical_bonuses = {}
    optional_node_fields = {"requires", "requires_any", "luck_bonus", "critical_bonus"}
    for node in raw["nodes"]:
        if (
            not isinstance(node, dict)
            or node.keys() - optional_node_fields != {"slot_id", "cost"}
            or not positive_item_integer(node["slot_id"])
            or node["slot_id"] >= SLOT_COUNT
            or node["slot_id"] in nodes
            or not positive_item_integer(node["cost"])
        ):
            raise ValueError("Invalid or duplicate meridian slot or cost")
        if "luck_bonus" in node:
            if not positive_item_integer(node["luck_bonus"]):
                raise ValueError("Meridian luck bonus must be a positive integer")
            luck_bonuses[node["slot_id"]] = node["luck_bonus"]
        if "critical_bonus" in node:
            if not positive_item_integer(node["critical_bonus"]):
                raise ValueError("Meridian critical bonus must be a positive integer")
            critical_bonuses[node["slot_id"]] = node["critical_bonus"]
        prerequisites = [node["requires"]] if "requires" in node else []
        if "requires_any" in node:
            if "requires" in node or not isinstance(node["requires_any"], list) or not node["requires_any"]:
                raise ValueError("Meridian alternatives require a nonempty list without a separate prerequisite")
            prerequisites = node["requires_any"]
        if any(not positive_item_integer(slot) or slot not in nodes for slot in prerequisites):
            raise ValueError("Meridian prerequisites must refer to earlier slots")
        nodes[node["slot_id"]] = (node["cost"], tuple(prerequisites))
    return MeridianProfile(
        **(raw | {"nodes": nodes, "node_luck_bonuses": luck_bonuses, "node_critical_bonuses": critical_bonuses})
    )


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
    if (
        len(fields) != 5
        or len(values) != 5
        or values[1] != profile.manual_id
        or values[2] not in profile.nodes
        or values[3] != 0
        or values[4] != 0
        or values[5] not in (0, 1)
    ):
        return None
    return values[2]


def request_manual_operation(payload, profile):
    """Read an enabled operation for the configured manual.

    Args:
        payload: Protobuf body carrying the operation and manual identifier.
        profile: Enabled authored meridian catalog.

    Returns:
        The requested operation, or None when unsupported.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) != 2 or values.get(2) != profile.manual_id:
        return None
    operation = values.get(1)
    if profile.page_item_id is not None and operation in (LEARN, UPGRADE):
        return operation
    if operation == LEARN and profile.learn_material_id is not None:
        return LEARN
    if operation == UPGRADE and profile.upgrade_cost is not None:
        return UPGRADE
    return None


def manual_level(database, role_id, profile):
    """Return the configured or persisted level of the selected manual.

    Args:
        database: World database in the caller's transaction.
        role_id: Selected character owning the authored manual.
        profile: Enabled authored meridian catalog.

    Returns:
        The current level, or zero when a manual that requires learning is absent.
    """
    if profile.page_item_id is None and profile.upgrade_cost is None and profile.learn_material_id is None:
        return profile.manual_level
    saved = database.execute(
        """
        SELECT level FROM global_meridian_manual_ranks WHERE character_id = ? AND manual_id = ?
    """,
        (role_id, profile.manual_id),
    ).fetchone()
    if saved is not None:
        return max(profile.manual_level, saved[0])
    if profile.learn_material_id is None and profile.page_item_id is None:
        return profile.manual_level
    learned = database.execute(
        """
        SELECT 1 FROM global_meridian_manual_learned WHERE character_id = ? AND manual_id = ?
        UNION ALL
        SELECT 1 FROM global_meridian_nodes WHERE character_id = ? AND manual_id = ?
        LIMIT 1
    """,
        (role_id, profile.manual_id, role_id, profile.manual_id),
    ).fetchone()
    return profile.manual_level if learned is not None else 0


def active_slots(database, role_id, profile):
    """Read active slots belonging to the configured manual.

    Args:
        database: Open connection to the local world database.
        role_id: Selected character.
        profile: Enabled authored meridian catalog.

    Returns:
        Set of saved slot IDs that still belong to the configured manual.
    """
    return {
        slot
        for (slot,) in database.execute(
            """
        SELECT slot_id FROM global_meridian_nodes WHERE character_id = ? AND manual_id = ?
    """,
            (role_id, profile.manual_id),
        )
        if slot in profile.nodes
    }


def points_for(database, role_id, profile):
    """Read the unspent points for the selected manual."""
    if profile.page_item_id is None:
        return 0
    row = database.execute(
        """
        SELECT points FROM global_manual_points WHERE character_id=? AND manual_id=?
    """,
        (role_id, profile.manual_id),
    ).fetchone()
    return row[0] if row else 0


def collect_pages(database, role, profile, item, count):
    """Credit only the pages still needed for the remaining levels."""
    if role["level"] < profile.min_role_level or not item.min_level <= role["level"] <= item.max_level:
        return 0
    role_id = role["id"]
    level = manual_level(database, role_id, profile)
    remaining = sum(PAGE_COSTS[level:]) - points_for(database, role_id, profile)
    if remaining <= 0:
        return 0
    used = min(remaining, count)
    saved = database.execute(
        """
        INSERT INTO global_manual_points (character_id, manual_id, points) VALUES (?, ?, ?)
        ON CONFLICT (character_id, manual_id) DO UPDATE SET points=points+excluded.points
    """,
        (role_id, profile.manual_id, used),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Manual point credit was skipped")
    return used


def manual_snapshot(database, role_id, profile, *, sync_type=MANUAL_UPDATE):
    """Include saved points even before the first archive operation."""
    level = manual_level(database, role_id, profile)
    points = points_for(database, role_id, profile)
    if not level and not points:
        return sync_payload(sync_type=sync_type)
    return sync_payload(
        profile, active_slots(database, role_id, profile), sync_type=sync_type, level=level, points=points
    )


def _spend_points(database, role_id, profile, level):
    cost = PAGE_COSTS[level]
    return (
        database.execute(
            """
        UPDATE global_manual_points SET points=points-?
        WHERE character_id=? AND manual_id=? AND points>=?
    """,
            (cost, role_id, profile.manual_id, cost),
        ).rowcount
        == 1
    )


def sync_payload(profile=None, slots=(), *, sync_type=INITIAL_SYNC, level=None, points=0):
    """Encode a manual and its slot flags indexed by slot ID.

    Args:
        profile: Authored manual catalog, or None for the empty entry.
        slots: Active slot IDs.
        sync_type: Message mode for initial synchronization or a manual update.
        level: Current saved level, or None to use the configured one.
        points: Unspent collection points.

    Returns:
        Protobuf body of the synchronization message.
    """
    manual_id, manual_level = (profile.manual_id, profile.manual_level) if profile is not None else (0, 0)
    if level is not None:
        manual_level = level
    flags = b"".join(integer(5, slot in slots) for slot in range(SLOT_COUNT))
    manual = integer(1, manual_id) + integer(2, manual_level) + integer(3, points) + flags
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
    cost, prerequisites = profile.nodes[slot_id]
    level = manual_level(database, role_id, profile)
    if not level:
        return None
    slots = active_slots(database, role_id, profile)
    if slot_id in slots or (prerequisites and slots.isdisjoint(prerequisites)):
        return None
    changed = spend_material(database, role_id, profile.material_id, cost)
    if changed is None:
        return None
    written = database.execute(
        """
        INSERT INTO global_meridian_nodes (character_id, manual_id, slot_id) VALUES (?, ?, ?)
    """,
        (role_id, profile.manual_id, slot_id),
    )
    if written.rowcount != 1:
        raise IntegrityError("Could not save the validated meridian activation")
    slots.add(slot_id)
    return changed, manual_snapshot(database, role_id, profile)


def learn_manual(database, role_id, profile):
    """Spend teaching material or collection points and save the learned manual.

    Args:
        database: Connection in the transaction that validated role ownership.
        role_id: Character learning a manual for the first time.
        profile: Enabled catalog with a distinct teaching material.

    Returns:
        Changed backpack slots and the new manual update, or None if refused.

    Raises:
        IntegrityError: A validated write did not affect the required row.
    """
    if manual_level(database, role_id, profile):
        return None
    if profile.page_item_id is not None:
        if not _spend_points(database, role_id, profile, 0):
            return None
        changed = {}
    else:
        changed = spend_material(database, role_id, profile.learn_material_id, 1)
        if changed is None:
            return None
    written = database.execute(
        """
        INSERT INTO global_meridian_manual_learned (character_id, manual_id) VALUES (?, ?)
    """,
        (role_id, profile.manual_id),
    )
    if written.rowcount != 1:
        raise IntegrityError("Could not save the learned meridian manual")
    return changed, manual_snapshot(database, role_id, profile)


def upgrade_manual(database, role_id, profile):
    """Apply a level increase while preserving the existing nodes.

    Args:
        database: Connection in the transaction that validated role ownership.
        role_id: Character upgrading the prepared manual.
        profile: Enabled catalog with a validated material cost.

    Returns:
        Changed backpack slots and the manual update, or None if refused.

    Raises:
        IntegrityError: A validated write did not affect the required row.
    """
    current = manual_level(database, role_id, profile)
    if profile.page_item_id is not None:
        if not 0 < current < len(PAGE_COSTS) or not _spend_points(database, role_id, profile, current):
            return None
        changed = {}
    else:
        if current != profile.manual_level:
            return None
        changed = spend_material(database, role_id, profile.material_id, profile.upgrade_cost)
        if changed is None:
            return None
    level = current + 1
    written = database.execute(
        """
        INSERT INTO global_meridian_manual_ranks (character_id, manual_id, level) VALUES (?, ?, ?)
        ON CONFLICT(character_id, manual_id) DO UPDATE SET level = excluded.level
    """,
        (role_id, profile.manual_id, level),
    )
    if written.rowcount != 1:
        raise IntegrityError("Could not save the validated manual level")
    return changed, manual_snapshot(database, role_id, profile)
