"""Announce the Normal Tower window and track authored first-floor admissions."""

from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import command_type

CHALLENGE = 12497
SYNC = 12628
OPEN_FIELD = 499
FUNCTIONS = (83, 84)
SCENE = 242
MIN_LEVEL = 27
FIRST_FLOOR = 1
DAILY_ATTEMPTS = 10

SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_heavenfall_admissions (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        day INTEGER NOT NULL,
        used INTEGER NOT NULL CHECK (used > 0),
        PRIMARY KEY (character_id, day)
    )
"""


def snapshot(database, role_id, now):
    """Encode the available floor and the role's remaining attempts for this world day."""
    row = database.execute(
        "SELECT used FROM global_heavenfall_admissions WHERE character_id=? AND day=?",
        (role_id, world_day(now)),
    ).fetchone()
    remaining = max(0, DAILY_ATTEMPTS - row[0]) if row else DAILY_ATTEMPTS
    return command_type(SYNC)(f1=FIRST_FLOOR, f2=remaining).SerializeToString()


def admit(database, role_id, now):
    """Reserve one attempt in the caller's transaction for arrival at the first floor."""
    write = database.execute(
        """
        INSERT INTO global_heavenfall_admissions (character_id, day, used) VALUES (?, ?, 1)
        ON CONFLICT(character_id, day) DO UPDATE SET used=used+1 WHERE used < ?
        """,
        (role_id, world_day(now), DAILY_ATTEMPTS),
    )
    return write.rowcount == 1
