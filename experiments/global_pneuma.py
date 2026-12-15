"""First Snowfox card and duplicate shards in the Pneuma introduction."""

from sqlite3 import IntegrityError

from global_missions import mission_is_turned_in
from global_wire import blob, integer


MISSION = 1938
FUNCTION = 108
MIN_LEVEL = 40
SNOWFOX_ITEM = 13000
SNOWFOX_SHARD = 13012
SNOWFOX = 1
OPEN_PNEUMA = 1445
SYNC_PNEUMA = 11109
INITIAL, ACTIVATED, SHARDS_CHANGED = 0, 3, 4
DUPLICATE_SHARDS = 50
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_pneuma (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        card_id INTEGER NOT NULL,
        shards INTEGER NOT NULL CHECK (shards BETWEEN 0 AND 2147483647),
        PRIMARY KEY (character_id, card_id)
    )
"""


def enabled(missions, bag):
    """Recognize the introduction only in a profile with its reward and unlock."""
    quest = missions.get(MISSION)
    return (quest is not None and quest.unlock_function == FUNCTION
            and quest.unlock_function_min_level == MIN_LEVEL and (SNOWFOX_ITEM, 1) in quest.items
            and bag is not None and SNOWFOX_ITEM in bag.items)


def snowfox_update(database, role, *, acquire=False, add_shards=0):
    """Restore the card, activate a scroll or add shards to an owned card."""
    role_id = role["id"]
    if role["level"] < MIN_LEVEL or not mission_is_turned_in(database, role_id, MISSION):
        return None
    row = database.execute("SELECT shards FROM global_pneuma WHERE character_id = ? AND card_id = ?",
                           (role_id, SNOWFOX)).fetchone()
    kind = INITIAL
    if row is None:
        if not acquire:
            return None
        saved = database.execute("INSERT INTO global_pneuma (character_id, card_id, shards) VALUES (?, ?, 0)",
                                 (role_id, SNOWFOX))
        if saved.rowcount != 1:
            raise IntegrityError("Could not activate Snowfox")
        kind, shards = ACTIVATED, 0
    else:
        shards = row[0]
        if acquire or add_shards:
            shards += DUPLICATE_SHARDS if acquire else add_shards
            saved = database.execute("UPDATE global_pneuma SET shards = ? WHERE character_id = ? AND card_id = ?",
                                     (shards, role_id, SNOWFOX))
            if saved.rowcount != 1:
                raise IntegrityError("Could not save Snowfox shards")
            kind = SHARDS_CHANGED
    card = (integer(1, SNOWFOX) + integer(2, 1) + integer(3, 1) + integer(4, shards)
            + integer(5, 0) + integer(6, -1) + integer(7, 1) + integer(9, -1))
    return blob(1, card) + integer(3, kind)
