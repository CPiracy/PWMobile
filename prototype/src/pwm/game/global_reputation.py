"""Persist item-earned military reputation for the local world."""

from pwm.db import reputation as store
from pwm.db.reputation import SCHEMA as SCHEMA
from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import command_type

SYNC = 11123
DAILY_ITEM_LIMIT = 40000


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
    row = store.counters(database, role_id)
    if row is None and not credit:
        return None
    total = row[0] if row else 0
    items = row[2] if row and row[1] == day else 0
    if credit:
        if credit < 0 or items + credit > DAILY_ITEM_LIMIT or total + credit >= 2**31:
            return None
        total += credit
        items += credit
        store.save(database, role_id, total, day, items)
    return command_type(SYNC)(f1=total, f2=items, f3=0, f4=items).SerializeToString()
