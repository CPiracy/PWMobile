"""Store study materials separately from ordinary bag stacks."""

import sqlite3

from pwm.protocol.messages import message_type

StudyBag = message_type("StudyBag")

CATEGORY = 9
SYNC = 12092
CAPACITY = 99999
MATERIALS = {*range(9500, 9513), *range(9514, 9519), 9520, 9531, 9532, 9533}
SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS global_study_materials (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        item_id INTEGER NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND {CAPACITY}),
        PRIMARY KEY (character_id, item_id)
    )
"""


def store(database, role, item, stack):
    """Credit up to the available capacity and return how many units to debit from the bag."""
    if stack.item_id not in MATERIALS or not item.min_level <= role["level"] <= item.max_level:
        return 0
    row = database.execute(
        """
        SELECT quantity FROM global_study_materials WHERE character_id=? AND item_id=?
    """,
        (role["id"], stack.item_id),
    ).fetchone()
    available = CAPACITY - (row[0] if row else 0)
    count = min(available, stack.quantity)
    if count == 0:
        return 0
    saved = database.execute(
        """
        INSERT INTO global_study_materials (character_id, item_id, quantity) VALUES (?, ?, ?)
        ON CONFLICT (character_id, item_id) DO UPDATE SET quantity = quantity + excluded.quantity
    """,
        (role["id"], stack.item_id, count),
    )
    if saved.rowcount != 1:
        raise sqlite3.IntegrityError("Study material credit was skipped")
    return count


def snapshot(database, role_id):
    """Encode the two parallel lists in the same item order."""
    rows = database.execute(
        """
        SELECT item_id, quantity FROM global_study_materials WHERE character_id=? ORDER BY item_id
    """,
        (role_id,),
    ).fetchall()
    return StudyBag(item_ids=[row[0] for row in rows], quantities=[row[1] for row in rows]).SerializeToString()
