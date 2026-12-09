"""First-rank Sacred Book activation for authored Global profiles."""

from dataclasses import dataclass

from global_inventory import positive_item_integer
from global_wire import integer, scalar_fields


ACTIVATE_BOOK = 11657
BOOK_MASTER_INFO = 12638
BOOK_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_sacred_books (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        book_id INTEGER NOT NULL CHECK (book_id BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, book_id)
    )
"""


@dataclass(frozen=True)
class SacredBook:
    """Map a profile's book identifier to a Bag item and an authored effect."""

    item_id: int
    luck_bonus: int


def parse_sacred_books(config, bag):
    """Parse the optional authored book definitions.

    The profile identifies a prepared Bag item for each book. Each activation
    grants a permanent first rank and adds the configured positive luck bonus.

    Args:
        config: Mapping of decimal book IDs to item IDs and bonuses, or None.
        bag: Parsed backpack profile supplying the referenced items.
    Returns:
        Book definitions keyed by their numeric protocol IDs.
    Raises:
        ValueError: A definition is invalid or references an unavailable item.
    """
    if config is None:
        return {}
    if bag is None or not isinstance(config, dict) or not config:
        raise ValueError("Sacred Books require a backpack and a book profile")
    books = {}
    for key, row in config.items():
        if (not isinstance(key, str) or not 1 <= len(key) <= 10
                or not key.isascii() or not key.isdecimal() or key.startswith("0")
                or not positive_item_integer(int(key))):
            raise ValueError("Invalid Sacred Book ID")
        if (not isinstance(row, dict) or row.keys() != {"item_id", "luck_bonus"}
                or not all(map(positive_item_integer, row.values())) or row["item_id"] not in bag.items):
            raise ValueError("A Sacred Book requires a configured backpack item and a positive luck bonus")
        books[int(key)] = SacredBook(**row)
    return books


def activation_request(payload):
    """Decode a single positive book ID from the activation request.

    Args:
        payload: Protobuf bytes without frame headers or transport encoding.
    Returns:
        The requested book ID, or None for a malformed request.
    """
    try:
        (_, book_id), = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return book_id if positive_item_integer(book_id) else None


def activate_book(database, role_id, book_id, book):
    """Save a first-rank activation when an owned Bag stack is present.

    The insert checks possession and handles retries in the same statement.
    The authored profile keeps the item in the Bag after activation.

    Args:
        database: Connection in the caller's write transaction.
        role_id: Current role whose account ownership has been checked.
        book_id: Identifier of the configured book to activate.
        book: Definition supplying the required item ID.
    Returns:
        True when a first-rank activation was inserted.
    """
    return database.execute("""
        INSERT INTO global_sacred_books (character_id, book_id)
        SELECT ?, ?
        WHERE EXISTS (SELECT 1 FROM global_bag WHERE character_id = ? AND item_id = ?)
        ON CONFLICT (character_id, book_id) DO NOTHING
    """, (role_id, book_id, role_id, book.item_id)).rowcount == 1


def active_books(database, role_id, books):
    """Load activated books supported by the current profile.

    Args:
        database: Connection to the character database.
        role_id: Current role whose account ownership has been checked.
        books: Configured book definitions by numeric ID.
    Returns:
        Active book IDs in ascending order.
    """
    rows = database.execute("""
        SELECT book_id FROM global_sacred_books WHERE character_id = ? ORDER BY book_id
    """, (role_id,))
    return tuple(book_id for book_id, in rows if book_id in books)


def book_master_info(active_ids):
    """Encode the first-rank book snapshot as parallel repeated scalar fields.

    Args:
        active_ids: Activated book IDs for the current role.
    Returns:
        Encoded IDs in tag 1 and one rank per ID in tag 2.
    """
    return b"".join(integer(1, book_id) for book_id in active_ids) + integer(2, 1) * len(active_ids)
