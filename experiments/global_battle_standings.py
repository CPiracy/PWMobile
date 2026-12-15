"""Keep a separate army table for completed practice battles."""

from sqlite3 import IntegrityError

from local_round import active_season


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

    Returns:
        True only when this transaction first records the match result.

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
        return False
    if database.execute("""
        INSERT INTO global_battle_standings
            (scene_class, scene_instance, start_at, first_army, second_army, winner)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (*key, *result)).rowcount != 1:
        raise IntegrityError("Missing army result")
    return True


def leaders(database, *, scene_class, seasons=None, at=None):
    """Rank recorded matches by start time in the selected season or across all time."""
    if (seasons is None) != (at is None):
        raise ValueError("Supply both a season calendar and a timestamp")
    start, end = None, None
    if seasons is not None:
        season = active_season(seasons, at)
        if season is None:
            return []
        start, end = season.starts_at, at
    return [dict(row) for row in database.execute("""
        WITH matches AS (
            SELECT first_army, second_army, winner FROM global_battle_standings
            WHERE scene_class = ?1 AND (?2 IS NULL OR start_at BETWEEN ?2 AND ?3)
        ), sides(army_id, winner) AS (
            SELECT first_army, winner FROM matches
            UNION ALL
            SELECT second_army, winner FROM matches
        )
        SELECT army_id, DENSE_RANK() OVER (ORDER BY COUNT(*) FILTER (WHERE winner = army_id) DESC) AS rank,
               COUNT(*) FILTER (WHERE winner = army_id) AS wins,
               COUNT(*) FILTER (WHERE winner != army_id) AS losses,
               COUNT(*) FILTER (WHERE winner IS NULL) AS draws
        FROM sides GROUP BY army_id ORDER BY rank, army_id
    """, (scene_class, start, end))]


def season_armies(database, seasons, at):
    """Report each active mode separately, without creating tables on a read."""
    if not database.execute("SELECT 1 FROM sqlite_schema WHERE name = 'global_battle_standings'").fetchone():
        return {}
    season = active_season(seasons, at)
    if season is None:
        return {}
    modes = database.execute("""
        SELECT DISTINCT scene_class FROM global_battle_standings
        WHERE start_at BETWEEN ? AND ? ORDER BY scene_class
    """, (season.starts_at, at))
    return {str(mode): leaders(database, scene_class=mode, seasons=seasons, at=at) for mode, in modes}
