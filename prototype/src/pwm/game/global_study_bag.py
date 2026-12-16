"""Store study materials separately from ordinary bag stacks."""

from pwm.db import books
from pwm.protocol.messages import message_type

StudyBag = message_type("StudyBag")

SCHEMA = books.STUDY_SCHEMA
CAPACITY = books.STUDY_CAPACITY
CATEGORY = 9
SYNC = 12092
MATERIALS = {*range(9500, 9513), *range(9514, 9519), 9520, 9531, 9532, 9533}


def store(database, role, item, stack):
    """Credit up to the available capacity and return how many units to debit from the bag."""
    if stack.item_id not in MATERIALS or not item.min_level <= role["level"] <= item.max_level:
        return 0
    return books.store_material(database, role["id"], stack.item_id, stack.quantity)


def snapshot(database, role_id):
    """Encode the two parallel lists in the same item order."""
    rows = books.materials(database, role_id)
    return StudyBag(item_ids=[row[0] for row in rows], quantities=[row[1] for row in rows]).SerializeToString()
