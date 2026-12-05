"""Persistent backpack slots and item updates for the Global lab server."""

from dataclasses import dataclass
from itertools import chain

from global_wire import blob, integer


UPDATE_ITEM = 10408
RESIZE_BAG = 11606
BACKPACK = 0
MAX_ITEM_INTEGER = 2**31 - 1
BAG_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_bag (
        guid INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        slot INTEGER NOT NULL CHECK (slot >= 0),
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound IN (0, 1)),
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        UNIQUE (character_id, slot)
    )
"""


@dataclass(frozen=True)
class BagProfile:
    slots: int
    items: dict[int, tuple[int, bool]]


@dataclass(frozen=True)
class Stack:
    item_id: int
    guid: int
    bound: bool
    quantity: int

    def packet(self):
        return integer(1, self.item_id) + integer(2, self.guid) + integer(3, self.bound) + integer(4, self.quantity)


def positive_item_integer(value):
    return type(value) is int and 0 < value <= MAX_ITEM_INTEGER


def parse_bag(config):
    if config is None:
        return None
    if not isinstance(config, dict) or config.keys() != {"slots", "items"}:
        raise ValueError("A backpack profile requires slots and items")
    if not positive_item_integer(config["slots"]) or not isinstance(config["items"], dict):
        raise ValueError("Invalid backpack capacity or item catalogue")
    items = {}
    for key, entry in config["items"].items():
        if not isinstance(key, str) or not key.isascii() or not key.isdecimal():
            raise ValueError("Backpack item IDs must be positive integers")
        item_id = int(key)
        if not positive_item_integer(item_id) or str(item_id) != key:
            raise ValueError("Invalid backpack item ID")
        if not isinstance(entry, dict) or entry.keys() != {"max_stack", "bound"}:
            raise ValueError("A backpack item requires max_stack and bound")
        if not positive_item_integer(entry["max_stack"]) or type(entry["bound"]) is not bool:
            raise ValueError("Invalid backpack item stack limit or binding")
        items[item_id] = (entry["max_stack"], entry["bound"])
    return BagProfile(config["slots"], items)


def load_bag(database, role_id):
    return {slot: Stack(item_id, guid, bool(bound), quantity)
            for slot, item_id, guid, bound, quantity in database.execute("""
                SELECT slot, item_id, guid, bound, quantity FROM global_bag
                WHERE character_id = ? ORDER BY slot
            """, (role_id,))}


def resize_message(slots):
    return integer(1, 0) + integer(2, slots) + integer(3, BACKPACK)


def item_message(slot, stack):
    item = stack if stack is not None else Stack(-1, 0, False, 0)
    return integer(1, BACKPACK) + integer(2, slot) + blob(3, item.packet()) + integer(4, 0)


def add_items(database, role_id, profile, item_id, quantity):
    """Add an entire grant inside the caller's write transaction if it fits."""
    limit, bound = profile.items[item_id]
    occupied = load_bag(database, role_id)
    merges = ((slot, stack) for slot, stack in occupied.items()
              if slot < profile.slots and stack.item_id == item_id and stack.bound == bound and stack.quantity < limit)
    empty = ((slot, None) for slot in range(profile.slots) if slot not in occupied)
    pending = []
    for slot, stack in chain(merges, empty):
        current = stack.quantity if stack is not None else 0
        added = min(quantity, limit - current)
        pending.append((slot, stack, current + added))
        quantity -= added
        if not quantity:
            break
    if quantity:
        return None

    updated = {}
    for slot, stack, count in pending:
        if stack is None:
            result = database.execute("""
                INSERT INTO global_bag (character_id, slot, item_id, bound, quantity)
                VALUES (?, ?, ?, ?, ?)
            """, (role_id, slot, item_id, bound, count))
            guid = result.lastrowid
        else:
            guid = stack.guid
            database.execute("UPDATE global_bag SET quantity = ? WHERE guid = ?", (count, guid))
        updated[slot] = Stack(item_id, guid, bound, count)
    return updated
