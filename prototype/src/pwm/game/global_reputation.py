"""Persist item-earned military reputation for the local world."""

from sqlite3 import IntegrityError

from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import command_type

SYNC = 11123
DAILY_ITEM_LIMIT = 40000
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_reputation (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        total INTEGER NOT NULL CHECK (total BETWEEN 0 AND 2147483647),
        day INTEGER NOT NULL,
        items INTEGER NOT NULL CHECK (items BETWEEN 0 AND total)
    )
"""


def sync(database, role_id, now, *, credit=0):
    """Read or credit a character's item reputation inside the caller's transaction.

    Args:
        database: World connection holding a write transaction for credits.
        role_id: Character receiving the reputation.
        now: World clock in epoch seconds.
        credit: Entire stack's gain, or zero to read without mutating.

    Returns:
        Sync payload, or None for a missing snapshot or a gain beyond a limit.

    Raises:
        IntegrityError: A requested write was skipped.
    """
    day = world_day(now)
    row = database.execute(
        "SELECT total, day, items FROM global_reputation WHERE character_id=?", (role_id,)
    ).fetchone()
    if row is None and not credit:
        return None
    total = row[0] if row else 0
    items = row[2] if row and row[1] == day else 0
    if credit:
        if credit < 0 or items + credit > DAILY_ITEM_LIMIT or total + credit >= 2**31:
            return None
        total += credit
        items += credit
        saved = database.execute(
            """
            INSERT INTO global_reputation (character_id, total, day, items) VALUES (?, ?, ?, ?)
            ON CONFLICT(character_id) DO UPDATE SET total=excluded.total, day=excluded.day, items=excluded.items
        """,
            (role_id, total, day, items),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Reputation was not saved")
    return command_type(SYNC)(f1=total, f2=items, f3=0, f4=items).SerializeToString()
