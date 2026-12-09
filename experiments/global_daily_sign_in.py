"""One authored first-day Daily Sign-In reward for the Global lab."""

import sqlite3

from global_inventory import add_items
from global_wire import integer


OPEN_DAILY_SIGN_IN = 49
CLAIM_DAILY_SIGN_IN = 11934
SYNC_DAILY_SIGN_IN = 11823
FIRST_REWARD = 807
FIRST_DAY = 1
NOT_SIGNED = 1
SIGNED = 2
DAILY_SIGN_IN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_first_daily_sign_in (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE
    )
"""


def first_sign_in_claimed(database, role_id):
    """Return whether the role claimed the authored first-day reward."""
    return database.execute("SELECT 1 FROM global_first_daily_sign_in WHERE character_id = ?",
                            (role_id,)).fetchone() is not None


def first_sign_in_message(claimed):
    """Report the one-day lab calendar and its recorded claim."""
    fields = {
        2: FIRST_DAY, 3: SIGNED if claimed else NOT_SIGNED,
        5: 0, 6: 0, 7: 0, 9: 0, 10: FIRST_REWARD, 11: 1, 12: 0, 13: 0, 14: 100,
        15: FIRST_DAY, 16: 1, 17: FIRST_DAY, 18: int(claimed), 19: int(claimed),
        20: 0, 21: 0, 22: 1, 23: 1, 24: 0,
    }
    return b"".join(integer(tag, value) for tag, value in fields.items())


def grant_first_sign_in(database, role_id, bag):
    """Write the reward and claim marker together inside the caller's transaction."""
    if first_sign_in_claimed(database, role_id):
        return {}, True
    slots = add_items(database, role_id, bag, FIRST_REWARD, 1, bound=True)
    if slots is None:
        return {}, False
    if database.execute("INSERT INTO global_first_daily_sign_in (character_id) VALUES (?)",
                        (role_id,)).rowcount != 1:
        raise sqlite3.IntegrityError("Daily sign-in claim marker was not inserted")
    return slots, True
