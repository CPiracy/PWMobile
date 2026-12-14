"""Keep a separate army table for completed practice battles."""

from sqlite3 import IntegrityError


SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_battle_standings (
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        start_at INTEGER NOT NULL,
        first_army INTEGER NOT NULL,
        second_army INTEGER NOT NULL,
        winner INTEGER,
        PRIMARY KEY (scene_class, scene_instance, start_at),
        CHECK (first_army < second_army),
        CHECK (winner IS NULL OR winner IN (first_army, second_army))
    )
"""


def record(database, scene, battle, winner):
    """Record a final result exactly once in the settlement transaction.

    Args:
        database: Connection holding the settlement write lock.
        scene: Match scene and instance.
        battle: Authored schedule and army pair.
        winner: Winning army, or None for a draw.

    Raises:
        IntegrityError: A previous settlement conflicts or a write was ignored.
    """
    key = scene.class_id, scene.instance, battle.start_at
    first, second = sorted(army.id for army in battle.armies)
    result = first, second, winner.id if winner is not None else None
    existing = database.execute("""
        SELECT first_army, second_army, winner FROM global_battle_standings
        WHERE scene_class = ? AND scene_instance = ? AND start_at = ?
    """, key).fetchone()
    if existing is not None:
        if tuple(existing) != result:
            raise IntegrityError("Conflicting final army result")
        return
    if database.execute("""
        INSERT INTO global_battle_standings
            (scene_class, scene_instance, start_at, first_army, second_army, winner)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (*key, *result)).rowcount != 1:
        raise IntegrityError("Missing army result")


def leaders(database, *, scene_class):
    """Return all-time records for one authored mode, with shared ranks by wins."""
    return [dict(row) for row in database.execute("""
        WITH sides(army_id, winner) AS (
            SELECT first_army, winner FROM global_battle_standings WHERE scene_class = ?
            UNION ALL
            SELECT second_army, winner FROM global_battle_standings WHERE scene_class = ?
        )
        SELECT army_id, DENSE_RANK() OVER (ORDER BY COUNT(*) FILTER (WHERE winner = army_id) DESC) AS rank,
               COUNT(*) FILTER (WHERE winner = army_id) AS wins,
               COUNT(*) FILTER (WHERE winner != army_id) AS losses,
               COUNT(*) FILTER (WHERE winner IS NULL) AS draws
        FROM sides GROUP BY army_id ORDER BY rank, army_id
    """, (scene_class, scene_class))]
