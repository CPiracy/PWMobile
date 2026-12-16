"""Persistent ground items and the Global pickup wire format."""

from dataclasses import dataclass
from math import dist
from random import choice
from sqlite3 import IntegrityError
from time import time

from pwm.game.global_inventory import add_items, load_bag, positive_item_integer, store_items
from pwm.protocol.global_wire import integer, real, scalar_fields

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
        party_id INTEGER REFERENCES parties (id) ON DELETE CASCADE,
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound IN (0, 1)),
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        x REAL NOT NULL,
        y REAL NOT NULL,
        z REAL NOT NULL,
        expires_at REAL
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
    party_id: int | None = None
    expires_at: float | None = None

    def packet(self):
        return (
            integer(1, self.obj_id)
            + integer(2, self.role_id)
            + integer(3, self.item_id)
            + b"".join(real(field, value) for field, value in enumerate(self.position, 4))
            + integer(7, ITEM_DROP_TYPE)
            + integer(8, self.quantity)
            + b"".join(real(field, value) for field, value in enumerate(self.position, 9))
        )


def pickup_object_id(payload):
    """Read the scene object ID from a single pickup request."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if len(fields) == 1 and positive_item_integer(obj_id := fields[0][1]):
        return obj_id
    return None


def initialize_ground_drops(database):
    """Preserve old objects without changing their scope or assigning deadlines.

    Args:
        database: World database during schema initialization.
    """
    database.execute(GROUND_DROP_SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_ground_drops)")}
    if "party_id" not in columns:
        database.execute(
            "ALTER TABLE global_ground_drops ADD COLUMN party_id INTEGER REFERENCES parties (id) ON DELETE CASCADE"
        )
    if "expires_at" not in columns:
        database.execute("ALTER TABLE global_ground_drops ADD COLUMN expires_at REAL")
    database.execute(
        "CREATE INDEX IF NOT EXISTS global_ground_deadlines ON global_ground_drops (expires_at) WHERE expires_at IS NOT NULL"
    )


def expire_ground_drops(database, now):
    """Remove expired objects and report their visible recipients.

    Args:
        database: World connection.
        now: Current time in the world.

    Returns:
        Object, owner, party and room identifiers for each removed drop.
    """
    if not database.execute("SELECT 1 FROM global_ground_drops WHERE expires_at <= ? LIMIT 1", (now,)).fetchone():
        return []
    return database.execute(
        """
        DELETE FROM global_ground_drops WHERE expires_at <= ?
        RETURNING obj_id, character_id, party_id, scene_class, scene_instance
        """,
        (now,),
    ).fetchall()


def initialize_contributions(database):
    """Keep contribution totals for the current lifetime of each shared target."""
    database.execute("""
        CREATE TABLE IF NOT EXISTS global_drop_contributions (
            id INTEGER PRIMARY KEY,
            scene_class INTEGER NOT NULL,
            scene_instance INTEGER NOT NULL,
            actor_id INTEGER NOT NULL,
            generation INTEGER NOT NULL,
            character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
            party_id INTEGER REFERENCES parties (id) ON DELETE CASCADE,
            amount INTEGER NOT NULL CHECK (amount > 0),
            opening_bonus INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (scene_class, scene_instance, actor_id)
                REFERENCES global_shared_combat_spawns ON DELETE CASCADE
        )
    """)
    if not any(row[1] == "opening_bonus" for row in database.execute("PRAGMA table_info(global_drop_contributions)")):
        database.execute("ALTER TABLE global_drop_contributions ADD COLUMN opening_bonus INTEGER NOT NULL DEFAULT 0")
    database.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS global_drop_contributor
        ON global_drop_contributions (scene_class, scene_instance, actor_id, generation, character_id, IFNULL(party_id, 0))
    """)


def record_contribution(
    database, role_id, scene, actor_id, generation, amount, *, final, contributions=None, opening_hp=0
):
    """Credit effective damage to the membership held at the time of the hit.

    On defeat, combine party members and rank solo contributors separately.
    Break ties by the first effective hit. Consume the ledger in the same
    transaction as the reward so a failed grant restores the previous scores.

    Args:
        database: World connection in the combat transaction.
        role_id: Attacking character.
        scene: Active scene and instance.
        actor_id: Stable target identifier.
        generation: Current lifetime of the target.
        amount: Damage limited to remaining health.
        final: Whether this hit ended the encounter.
        contributions: Optional list for the completed damage ledger before removal.
        opening_hp: Full health on the first hit only. Solo loot receives a quarter as a bonus.

    Returns:
        Winning character and optional party on defeat, otherwise None.
    """
    key = scene.class_id, scene.instance, actor_id, generation
    saved = database.execute(
        """
        INSERT INTO global_drop_contributions
            (scene_class, scene_instance, actor_id, generation, character_id, party_id, amount, opening_bonus)
        VALUES (?, ?, ?, ?, ?, (SELECT party_id FROM party_members WHERE character_id = ?), ?, ?)
        ON CONFLICT DO UPDATE SET amount = amount + excluded.amount
    """,
        (*key, role_id, role_id, amount, opening_hp // 4),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the contribution")
    if not final:
        return None
    if contributions is not None:
        contributions.extend(
            database.execute(
                """
            SELECT character_id, party_id, amount FROM global_drop_contributions
            WHERE scene_class = ? AND scene_instance = ? AND actor_id = ? AND generation = ?
        """,
                key,
            )
        )
    winner = database.execute(
        """
        SELECT MIN(character_id), party_id FROM global_drop_contributions
        WHERE scene_class = ? AND scene_instance = ? AND actor_id = ? AND generation = ?
        GROUP BY party_id, CASE WHEN party_id IS NULL THEN character_id END
        ORDER BY SUM(amount) + CASE WHEN party_id IS NULL THEN MAX(opening_bonus) ELSE 0 END DESC, MIN(id)
        LIMIT 1
    """,
        key,
    ).fetchone()
    database.execute(
        """
        DELETE FROM global_drop_contributions
        WHERE scene_class = ? AND scene_instance = ? AND actor_id = ? AND generation = ?
    """,
        key,
    )
    return tuple(winner)


def load_ground_drops(database, role_id, scene, *, obj_id=None, party=False, now=None):
    """Read unexpired objects available to this recipient.

    Args:
        database: World connection.
        role_id: Current role.
        scene: Active scene.
        obj_id: Optional object filter.
        party: Select party drops instead of personal drops.
        now: World clock, defaulting to Unix time.

    Returns:
        Visible objects ordered by object ID.
    """
    rows = database.execute(
        """
        SELECT obj_id, item_id, bound, quantity, x, y, z, party_id, expires_at
        FROM global_ground_drops
        WHERE scene_class = :scene_class AND scene_instance = :scene_instance
            AND (:obj_id IS NULL OR obj_id = :obj_id)
            AND (expires_at IS NULL OR expires_at > :now)
            AND ((NOT :party AND party_id IS NULL AND character_id = :role_id)
                 OR (:party AND party_id = (SELECT party_id FROM party_members WHERE character_id = :role_id)))
        ORDER BY obj_id
    """,
        {
            "scene_class": scene.class_id,
            "scene_instance": scene.instance,
            "obj_id": obj_id,
            "party": party,
            "now": time() if now is None else now,
            "role_id": role_id,
        },
    )
    return [GroundDrop(row[0], role_id, row[1], bool(row[2]), row[3], tuple(row[4:7]), row[7], row[8]) for row in rows]


def place_ground_drop(database, role_id, scene, item_id, bound, quantity, position, *, party_id=None, expires_at=None):
    """Persist one personal or party drop in the caller's transaction.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Character that owns or places the drop.
        scene: Scene and instance where the drop is placed.
        item_id: Configured bag item.
        bound: Binding to apply on pickup.
        quantity: Number of items in the drop.
        position: Drop coordinates in the scene.
        party_id: Party whose current members can claim the shared drop.
        expires_at: Optional absolute deadline in world time.

    Returns:
        The saved drop, or None if no positive object ID is available.

    Raises:
        IntegrityError: The drop could not be inserted.
    """
    floor = max(GROUND_OBJECT_FLOOR, role_id, max((npc.server_id for npc in scene.npcs), default=0))
    obj_id = database.execute(
        """
        SELECT max(?, COALESCE((SELECT seq FROM sqlite_sequence WHERE name = 'global_ground_drops'), 0)) + 1
    """,
        (floor,),
    ).fetchone()[0]
    if not positive_item_integer(obj_id):
        return None
    saved = database.execute(
        """
        INSERT INTO global_ground_drops (obj_id, character_id, party_id, scene_class, scene_instance,
                                         item_id, bound, quantity, x, y, z, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """,
        (obj_id, role_id, party_id, scene.class_id, scene.instance, item_id, bound, quantity, *position, expires_at),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the ground drop")
    return GroundDrop(obj_id, role_id, item_id, bound, quantity, position, party_id, expires_at)


def select_recipient(database, drop, positions):
    """Choose one living member of the owning party near the shared item.

    Args:
        database: Connection holding the pickup transaction.
        drop: Shared ground object.
        positions: Online role positions in the same scene instance.

    Returns:
        Selected role ID or None when no member qualifies.
    """
    members = database.execute(
        """
        SELECT m.character_id FROM party_members AS m
        JOIN global_role_stats AS s ON s.character_id = m.character_id
        WHERE m.party_id = ? AND s.hp > 0
    """,
        (drop.party_id,),
    )
    eligible = [role for (role,) in members if role in positions and dist(positions[role], drop.position) < 100]
    return choice(eligible) if eligible else None


def claim_ground_drop(
    database, role_id, scene, position, profile, obj_id, *, kitbag_items=None, positions=None, now=None
):
    """Move a nearby eligible drop into the selected recipient's inventory.

    Assign a complete drop to Knapsack when it fits, then try the Bag.
    Only a shared grant can leave a private remainder. The original source
    must be removed in the same transaction so a retry cannot grant it twice.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Character that requested the pickup.
        scene: Scene and instance currently assigned to the character.
        position: Character position used to check pickup distance.
        profile: Bag capacity and item data for the current client profile.
        obj_id: Scene object identifier of the drop.
        kitbag_items: Optional set of item IDs eligible for Knapsack.
        positions: Current room positions for a party draw, or None for free pickup.
        now: World clock at pickup, defaulting to Unix time.

    Returns:
        The recipient, changed slots, whether they belong to Knapsack and whether the
        drop belongs to a party, and an optional private remainder. Return
        None when it cannot be picked up.

    Raises:
        IntegrityError: A stack, remainder or source change failed.
    """
    drops = load_ground_drops(database, role_id, scene, obj_id=obj_id, now=now)
    if not drops and scene.party_ground_loot:
        drops = load_ground_drops(database, role_id, scene, obj_id=obj_id, party=True, now=now)
    if not drops:
        return None
    drop = drops[0]
    if drop.item_id not in profile.items or dist(position, drop.position) > PICKUP_RADIUS:
        return None
    picker = role_id
    if drop.party_id is not None and scene.random_party_loot:
        if not positions or picker not in positions:
            return None
        bag = load_bag(database, picker)
        limit = profile.items[drop.item_id].max_stack
        if not any(
            (stack := bag.get(slot)) is None
            or (stack.item_id == drop.item_id and stack.bound == drop.bound and stack.quantity < limit)
            for slot in range(profile.slots)
        ):
            return None
        recipient = select_recipient(database, drop, positions)
        if recipient is None:
            return None
        role_id, position = recipient, positions[recipient]
    slots = None
    if kitbag_items is not None and drop.item_id in kitbag_items:
        slots = add_items(database, role_id, profile, drop.item_id, drop.quantity, bound=drop.bound, kitbag=True)
    in_kitbag = slots is not None
    remainder = None
    if not in_kitbag:
        result = store_items(
            database, role_id, profile, drop.item_id, drop.quantity, bound=drop.bound, partial=drop.party_id is not None
        )
        if result is None and role_id == picker:
            return None
        slots, excess = result if result is not None else ({}, drop.quantity)
        if excess:
            remainder = place_ground_drop(
                database, role_id, scene, drop.item_id, drop.bound, excess, position, expires_at=drop.expires_at
            )
            if remainder is None:
                raise IntegrityError("Could not reserve the undelivered quantity")
    removed = database.execute("DELETE FROM global_ground_drops WHERE obj_id = ?", (obj_id,))
    if removed.rowcount != 1:
        raise IntegrityError("Could not remove the picked-up ground item")
    return role_id, slots, in_kitbag, drop.party_id is not None, remainder
