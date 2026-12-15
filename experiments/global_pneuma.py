"""Quest-gated Pneuma cards and low-grade shard balances."""

from sqlite3 import IntegrityError

from global_missions import mission_is_turned_in
from global_wire import blob, integer


MISSION = 1938
FUNCTION = 108
MIN_LEVEL = 40
SNOWFOX_ITEM = 13000
SNOWFOX = 1
OPEN_PNEUMA = 1445
SYNC_PNEUMA = 11109
INITIAL, ACTIVATED, SHARDS_CHANGED = 0, 3, 4
UNIVERSAL_CHANGED = 15
DUPLICATE_SHARDS = 50
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_pneuma (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        card_id INTEGER NOT NULL,
        shards INTEGER NOT NULL CHECK (shards BETWEEN 0 AND 2147483647),
        PRIMARY KEY (character_id, card_id)
    )
"""
UNIVERSAL_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_pneuma_universal (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        grade INTEGER NOT NULL CHECK (grade IN (2, 3)),
        shards INTEGER NOT NULL CHECK (shards BETWEEN 0 AND 2147483647),
        PRIMARY KEY (character_id, grade)
    )
"""


def enabled(missions, bag):
    """Recognize the introduction only in a profile with its reward and unlock."""
    quest = missions.get(MISSION)
    return (quest is not None and quest.unlock_function == FUNCTION
            and quest.unlock_function_min_level == MIN_LEVEL and (SNOWFOX_ITEM, 1) in quest.items
            and bag is not None and SNOWFOX_ITEM in bag.items)


def card_record(card_id, shards):
    """Encode an activated, unequipped one-star card."""
    return (integer(1, card_id) + integer(2, 1) + integer(3, 1) + integer(4, shards)
            + integer(5, 0) + integer(6, -1) + integer(7, 1) + integer(9, -1))


def universal_counts(database, role_id):
    """Encode the balance vector in grade order, including empty grades."""
    counts = dict(database.execute(
        "SELECT grade, shards FROM global_pneuma_universal WHERE character_id=?", (role_id,)))
    return b"".join(integer(9, counts.get(grade, 0)) for grade in range(5)) if counts else b""


def card_update(database, role, card_id=None, *, acquire=False, add_shards=0, grade=None):
    """Restore the collection or update one owned card in the caller's transaction."""
    role_id = role["id"]
    if role["level"] < MIN_LEVEL or not mission_is_turned_in(database, role_id, MISSION):
        return None
    if grade is not None:
        if grade not in (2, 3) or card_id is not None or acquire or add_shards <= 0:
            return None
        saved = database.execute("""
            INSERT INTO global_pneuma_universal (character_id, grade, shards) VALUES (?, ?, ?)
            ON CONFLICT(character_id, grade) DO UPDATE SET shards=shards+excluded.shards
        """, (role_id, grade, add_shards))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save universal Pneuma shards")
        return integer(3, UNIVERSAL_CHANGED) + universal_counts(database, role_id)
    if card_id is None:
        if acquire or add_shards:
            return None
        cards = database.execute("""
            SELECT card_id, shards FROM global_pneuma WHERE character_id=? ORDER BY card_id
        """, (role_id,))
        records = b"".join(blob(1, card_record(key, count)) for key, count in cards)
        counts = universal_counts(database, role_id)
        return records + integer(3, INITIAL) + counts if records or counts else None
    row = database.execute("SELECT shards FROM global_pneuma WHERE character_id = ? AND card_id = ?",
                           (role_id, card_id)).fetchone()
    if row is None:
        if not acquire:
            return None
        saved = database.execute("INSERT INTO global_pneuma (character_id, card_id, shards) VALUES (?, ?, 0)",
                                 (role_id, card_id))
        if saved.rowcount != 1:
            raise IntegrityError("Could not activate Pneuma card")
        kind, shards = ACTIVATED, 0
    else:
        shards = row[0] + (DUPLICATE_SHARDS if acquire else add_shards)
        saved = database.execute("UPDATE global_pneuma SET shards = ? WHERE character_id = ? AND card_id = ?",
                                 (shards, role_id, card_id))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save Pneuma card shards")
        kind = SHARDS_CHANGED
    return blob(1, card_record(card_id, shards)) + integer(3, kind)
