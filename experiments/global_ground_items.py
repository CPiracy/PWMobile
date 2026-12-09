"""Persistent personal ground items and the Global pickup wire format."""

from dataclasses import dataclass
from math import dist
from sqlite3 import IntegrityError

from global_inventory import add_items, positive_item_integer
from global_wire import integer, real, scalar_fields


PICKUP_ITEM = 10483
DROP_ITEM_INFO = 11292
PICKUP_RESULT = 12749
ITEM_DROP_TYPE = 1
PICKUP_RADIUS = 4.0
GROUND_OBJECT_FLOOR = 1 << 30
GROUND_DROP_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_ground_drops (
        obj_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (obj_id BETWEEN 1 AND 2147483647),
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound IN (0, 1)),
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        x REAL NOT NULL,
        y REAL NOT NULL,
        z REAL NOT NULL
    )
"""


@dataclass(frozen=True)
class GroundDrop:
    obj_id: int
    role_id: int
    item_id: int
    bound: bool
    quantity: int
    position: tuple[float, float, float]

    def packet(self):
        return (integer(1, self.obj_id) + integer(2, self.role_id) + integer(3, self.item_id)
                + b"".join(real(field, value) for field, value in enumerate(self.position, 4))
                + integer(7, ITEM_DROP_TYPE) + integer(8, self.quantity)
                + b"".join(real(field, value) for field, value in enumerate(self.position, 9)))


def pickup_object_id(payload):
    """Read the scene object ID from a single pickup request."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if len(fields) == 1 and positive_item_integer(obj_id := fields[0][1]):
        return obj_id
    return None


def load_ground_drops(database, role_id, scene, *, obj_id=None):
    rows = database.execute("""
        SELECT obj_id, item_id, bound, quantity, x, y, z
        FROM global_ground_drops
        WHERE character_id = ? AND scene_class = ? AND scene_instance = ?
            AND (? IS NULL OR obj_id = ?)
        ORDER BY obj_id
    """, (role_id, scene.class_id, scene.instance, obj_id, obj_id))
    return [GroundDrop(row[0], role_id, row[1], bool(row[2]), row[3], tuple(row[4:])) for row in rows]


def place_ground_drop(database, role_id, scene, item_id, bound, quantity, position):
    """Persist a personal drop in the caller's transaction.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Character that owns the drop.
        scene: Scene and instance where the drop is placed.
        item_id: Configured bag item.
        bound: Binding to apply on pickup.
        quantity: Number of items in the drop.
        position: Drop coordinates in the scene.

    Returns:
        The saved drop, or None if no positive object ID is available.

    Raises:
        IntegrityError: The drop could not be inserted.
    """
    floor = max(GROUND_OBJECT_FLOOR, role_id, max((npc.server_id for npc in scene.npcs), default=0))
    obj_id = database.execute("""
        SELECT max(?, COALESCE((SELECT seq FROM sqlite_sequence WHERE name = 'global_ground_drops'), 0)) + 1
    """, (floor,)).fetchone()[0]
    if not positive_item_integer(obj_id):
        return None
    saved = database.execute("""
        INSERT INTO global_ground_drops (obj_id, character_id, scene_class, scene_instance,
                                         item_id, bound, quantity, x, y, z)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (obj_id, role_id, scene.class_id, scene.instance, item_id, bound, quantity, *position))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the ground drop")
    return GroundDrop(obj_id, role_id, item_id, bound, quantity, position)


def claim_ground_drop(database, role_id, scene, position, profile, obj_id, *, kitbag_items=None):
    """Move a nearby drop into one of its owner's containers.

    Assign a complete drop to Knapsack when it fits, then try the Bag.
    Require removal of the source row before the caller commits the transfer.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Character that requested the pickup.
        scene: Scene and instance currently assigned to the character.
        position: Character position used to check pickup distance.
        profile: Bag capacity and item data for the current client profile.
        obj_id: Scene object identifier of the drop.
        kitbag_items: Optional set of item IDs eligible for Knapsack.

    Returns:
        The changed slots and whether they belong to Knapsack, or None when
        the drop cannot be picked up.

    Raises:
        IntegrityError: The transfer could not delete the source drop row.
    """
    drops = load_ground_drops(database, role_id, scene, obj_id=obj_id)
    if not drops:
        return None
    drop = drops[0]
    if drop.item_id not in profile.items or dist(position, drop.position) > PICKUP_RADIUS:
        return None
    slots = None
    if kitbag_items is not None and drop.item_id in kitbag_items:
        slots = add_items(database, role_id, profile, drop.item_id, drop.quantity, bound=drop.bound, kitbag=True)
    in_kitbag = slots is not None
    if not in_kitbag:
        slots = add_items(database, role_id, profile, drop.item_id, drop.quantity, bound=drop.bound)
    if slots is None:
        return None
    removed = database.execute("DELETE FROM global_ground_drops WHERE obj_id = ?", (obj_id,))
    if removed.rowcount != 1:
        raise IntegrityError("Could not remove the picked-up ground item")
    return slots, in_kitbag
