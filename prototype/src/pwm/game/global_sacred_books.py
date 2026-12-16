"""Sacred Book activation and rank progression for authored Global profiles."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game.global_inventory import consume_item_stack, load_bag, positive_item_integer
from pwm.game.global_item_combine import CombineRecipe, combine_items
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

ACTIVATE_BOOK = 11657
UPGRADE_BOOK = 12604
BOOK_MASTER_INFO = 12638
SET_BOARD_SLOT = 12597
BOARD_SETUP = 10076
UNFORMED_FORMATION = 0
COMPOSE_BOOK = 12069
COMPOSE_RESULT = 11374
COMPOSE_MIN_LEVEL = 55
RESOLVE_ID = 1
RESOLVE_ITEM = 8000
BLADEMASTER = 4
RESOLVE_EQUIP_BONUSES = {1: (7, 53), 2: (14, 107)}
BOOK_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_sacred_books (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        book_id INTEGER NOT NULL CHECK (book_id BETWEEN 1 AND 2147483647),
        rank INTEGER NOT NULL DEFAULT 1 CHECK (rank IN (1, 2)),
        applied_max_hp INTEGER NOT NULL DEFAULT 0 CHECK (applied_max_hp BETWEEN 0 AND 2147483647),
        PRIMARY KEY (character_id, book_id)
    )
"""
FIRST_SLOT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_sacred_book_first_slot (
        character_id INTEGER PRIMARY KEY,
        book_id INTEGER NOT NULL,
        FOREIGN KEY (character_id, book_id)
            REFERENCES global_sacred_books (character_id, book_id) ON DELETE CASCADE
    )
"""


@dataclass(frozen=True)
class BookUpgrade:
    """Define the material and silver costs and the total Luck at the second rank."""

    item_id: int
    quantity: int
    luck_bonus: int
    silver_cost: int = 0
    max_hp_bonus: int | None = None


@dataclass(frozen=True)
class BookCompose:
    """Define an opt-in bound book recipe and its silver cost."""

    recipe: CombineRecipe
    silver_cost: int


@dataclass(frozen=True)
class SacredBook:
    """Map a profile's book identifier to a Bag item and an authored effect."""

    item_id: int
    luck_bonus: int
    upgrade: BookUpgrade | None = None
    compose: BookCompose | None = None
    max_hp_bonus: int | None = None

    equip_physical_bonus: bool = False

    def luck_at(self, rank):
        """Return the authored total Luck for a saved rank.

        Args:
            rank: Persisted rank of the activated book.
        Returns:
            The configured rank bonus, with the original bonus as fallback.
        """
        return self.upgrade.luck_bonus if rank == 2 and self.upgrade is not None else self.luck_bonus

    def max_hp_at(self, rank):
        """Return the rank's configured Master HP, or None when disabled."""
        if rank == 2 and self.upgrade is not None and self.upgrade.max_hp_bonus is not None:
            return self.upgrade.max_hp_bonus
        return self.max_hp_bonus


def parse_sacred_books(config, bag):
    """Parse the optional authored book definitions.

    The profile identifies a prepared Bag item for each book. Each activation
    grants a permanent first rank and adds the configured positive luck bonus.

    Args:
        config: Mapping of decimal book IDs to items, bonuses and optional upgrades.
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
        if (
            not isinstance(key, str)
            or not 1 <= len(key) <= 10
            or not key.isascii()
            or not key.isdecimal()
            or key.startswith("0")
            or not positive_item_integer(int(key))
        ):
            raise ValueError("Invalid Sacred Book ID")
        if (
            not isinstance(row, dict)
            or row.keys() - {"upgrade", "compose", "max_hp_bonus", "equip_physical_bonus"} != {"item_id", "luck_bonus"}
            or not all(positive_item_integer(row[field]) for field in ("item_id", "luck_bonus"))
            or row["item_id"] not in bag.items
        ):
            raise ValueError("A Sacred Book requires a configured backpack item and a positive luck bonus")
        if "equip_physical_bonus" in row and (
            type(row["equip_physical_bonus"]) is not bool
            or row["equip_physical_bonus"]
            and (int(key) != RESOLVE_ID or row["item_id"] != RESOLVE_ITEM)
        ):
            raise ValueError("The Physical Equip bonus is only supported for Resolve")
        max_hp_bonus = row.get("max_hp_bonus")
        if "max_hp_bonus" in row and not positive_item_integer(max_hp_bonus):
            raise ValueError("Sacred Book Master HP must be a positive int32")
        if (upgrade := row.get("upgrade")) is not None:
            if (
                not isinstance(upgrade, dict)
                or upgrade.keys() - {"silver_cost", "max_hp_bonus"} != {"item_id", "quantity", "luck_bonus"}
                or not all(positive_item_integer(upgrade[field]) for field in ("item_id", "quantity", "luck_bonus"))
                or upgrade["item_id"] not in bag.items
            ):
                raise ValueError("Sacred Book upgrade requires a configured Bag item, quantity and luck bonus")
            silver_cost = upgrade.get("silver_cost", 0)
            if type(silver_cost) is not int or not 0 <= silver_cost < 2**31:
                raise ValueError("Sacred Book upgrade silver cost must be a nonnegative int32")
            if "max_hp_bonus" in upgrade and not positive_item_integer(upgrade["max_hp_bonus"]):
                raise ValueError("Sacred Book upgrade Master HP must be a positive int32")
            upgrade = BookUpgrade(**upgrade)
        compose = None
        if "compose" in row:
            costs = row["compose"]
            if (
                not isinstance(costs, dict)
                or costs.keys() != {"item_id", "quantity", "silver_cost"}
                or not all(map(positive_item_integer, costs.values()))
                or costs["item_id"] not in bag.items
                or costs["item_id"] == row["item_id"]
            ):
                raise ValueError("Sacred Book compose requires a distinct Bag material, quantity and silver cost")
            compose = BookCompose(
                CombineRecipe(costs["item_id"], costs["quantity"], row["item_id"]), costs["silver_cost"]
            )
        books[int(key)] = SacredBook(**(row | {"upgrade": upgrade, "compose": compose}))
    return books


def initialize_books(database, books, *, first_slot=False):
    """Create the rank-aware table and preserve earlier activations as rank one.

    Args:
        database: Connection used to initialize the role's feature schemas.
        books: Configured book definitions used to apply pending Master HP.
        first_slot: Whether the authored Unformed first slot is enabled.
    """
    database.execute(BOOK_SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_sacred_books)")}
    if "rank" not in columns:
        database.execute("""
            ALTER TABLE global_sacred_books ADD COLUMN rank INTEGER NOT NULL DEFAULT 1 CHECK (rank IN (1, 2))
        """)
    if first_slot:
        database.execute(FIRST_SLOT_SCHEMA)

    if "applied_max_hp" not in columns:
        database.execute("""
            ALTER TABLE global_sacred_books ADD COLUMN applied_max_hp
            INTEGER NOT NULL DEFAULT 0 CHECK (applied_max_hp BETWEEN 0 AND 2147483647)
        """)
    for book_id, book in books.items():
        if book.max_hp_at(1) is None and book.max_hp_at(2) is None:
            continue
        roles = database.execute(
            """
            SELECT book.character_id, book.rank FROM global_sacred_books AS book
            JOIN global_role_stats AS stats ON stats.character_id = book.character_id
            WHERE book.book_id = ?
        """,
            (book_id,),
        ).fetchall()
        for role_id, rank in roles:
            apply_master_health(database, role_id, book_id, book, rank)


def apply_master_health(database, role_id, book_id, book, rank):
    """Apply the uncredited portion of Master HP without restoring health.

    Args:
        database: Connection in the transaction changing the book.
        role_id: Role whose combat health is stored.
        book_id: Activated book identifier.
        book: Authored definition supplying the Master HP for this rank.
        rank: Current persisted book rank.

    Returns:
        True if the authoritative health row changed.

    Raises:
        IntegrityError: A health or book write did not apply.
    """
    bonus = book.max_hp_at(rank)
    if bonus is None:
        return False
    (applied,) = database.execute(
        """
        SELECT applied_max_hp FROM global_sacred_books WHERE character_id = ? AND book_id = ?
    """,
        (role_id, book_id),
    ).fetchone()
    delta = bonus - applied
    if not delta:
        return False
    updated = database.execute(
        """
        UPDATE global_role_stats SET max_hp = max_hp + ?, hp = MIN(hp, max_hp + ?)
        WHERE character_id = ? AND max_hp + ? BETWEEN 1 AND 2147483647
    """,
        (delta, delta, role_id, delta),
    )
    if updated.rowcount != 1:
        raise IntegrityError("Could not save Sacred Book maximum health")
    saved = database.execute(
        """
        UPDATE global_sacred_books SET applied_max_hp = ? WHERE character_id = ? AND book_id = ?
    """,
        (bonus, role_id, book_id),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save applied Sacred Book maximum health")
    return True


def book_request(payload):
    """Decode the single positive ID used by activation and upgrade requests.

    Args:
        payload: Protobuf bytes without frame headers or transport encoding.
    Returns:
        The requested book ID, or None for a malformed request.
    """
    try:
        ((_, book_id),) = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return book_id if positive_item_integer(book_id) else None


def compose_request(payload):
    """Read the book ID from a native request for a bound product."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    book_id = values.get(1)
    if len(fields) == len(values) == 2 and values.get(2) == 0 and positive_item_integer(book_id):
        return book_id
    return None


def compose_book(database, role_id, bag, compose, default_silver):
    """Spend the book materials and silver within the caller's write transaction."""
    balance = wallet_balance(database, role_id, SILVER_COIN, default_silver)
    if balance < compose.silver_cost:
        return None
    changes = combine_items(database, role_id, bag, compose.recipe, non_bound_only=False, force_bound=True)
    if changes is None:
        return None
    remaining = balance - compose.silver_cost
    save_wallet_balance(database, role_id, SILVER_COIN, remaining)
    return changes, remaining


def first_slot_request(payload):
    """Return a requested unbound book ID, zero for removal or None for invalid input."""
    try:
        fields = sorted(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 0}))
        (slot, (tag, book_id), bound, action) = fields
    except (IndexError, ValueError):
        return None
    if slot != (1, 0) or tag != 2 or bound != (3, 0):
        return None
    if action == (4, 1) and positive_item_integer(book_id):
        return book_id
    return 0 if action == (4, 0) and book_id == 0 else None


def set_first_slot(database, role_id, book_id):
    """Assign a mastered book or clear the first slot in the caller's write transaction."""
    if not book_id:
        database.execute("DELETE FROM global_sacred_book_first_slot WHERE character_id = ?", (role_id,))
        return True
    return (
        database.execute(
            """
        INSERT INTO global_sacred_book_first_slot (character_id, book_id)
        SELECT character_id, book_id FROM global_sacred_books WHERE character_id = ? AND book_id = ?
        ON CONFLICT (character_id) DO UPDATE SET book_id = excluded.book_id
    """,
            (role_id, book_id),
        ).rowcount
        == 1
    )


def resolve_equip_bonuses(database, role_id):
    """Read the installed Resolve rank for the confirmed physical profession."""
    saved = database.execute(
        """
        SELECT book.rank
        FROM global_sacred_book_first_slot AS slot
        JOIN global_sacred_books AS book USING (character_id, book_id)
        JOIN global_roles AS role USING (character_id)
        WHERE slot.character_id = ? AND slot.book_id = ? AND role.profession = ?
    """,
        (role_id, RESOLVE_ID, BLADEMASTER),
    ).fetchone()
    return RESOLVE_EQUIP_BONUSES[saved[0]] if saved is not None else (0, 0)


def first_slot_snapshot(database, role_id, books):
    """Encode the saved unbound slot and the Unformed board identity."""
    saved = database.execute(
        """
        SELECT book_id FROM global_sacred_book_first_slot WHERE character_id = ?
    """,
        (role_id,),
    ).fetchone()
    slot = b""
    if saved is not None and saved[0] in books:
        slot = integer(1, 0) + integer(2, saved[0]) + integer(3, 0)
    return slot + integer(4, UNFORMED_FORMATION)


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
    return (
        database.execute(
            """
        INSERT INTO global_sacred_books (character_id, book_id)
        SELECT ?, ?
        WHERE EXISTS (SELECT 1 FROM global_bag WHERE character_id = ? AND item_id = ?)
        ON CONFLICT (character_id, book_id) DO NOTHING
    """,
            (role_id, book_id, role_id, book.item_id),
        ).rowcount
        == 1
    )


def upgrade_book(database, role_id, book_id, book, default_silver):
    """Spend the configured materials and silver and save the second rank.

    Args:
        database: Connection in the caller's write transaction.
        role_id: Current role whose account ownership has been checked.
        book_id: Identifier of the configured book to upgrade.
        book: Definition supplying the required materials and silver for the next rank.
        default_silver: Balance to use before the role's first wallet write.
    Returns:
        Changed Bag positions and optional new silver balance, or None on refusal.
    Raises:
        IntegrityError: A Bag or rank write failed and needs rollback.
    """
    upgrade = book.upgrade
    if upgrade is None:
        return None
    current = database.execute(
        """
        SELECT rank FROM global_sacred_books WHERE character_id = ? AND book_id = ?
    """,
        (role_id, book_id),
    ).fetchone()
    if current is None or current[0] != 1:
        return None

    materials = [
        (slot, stack) for slot, stack in load_bag(database, role_id).items() if stack.item_id == upgrade.item_id
    ]
    if sum(stack.quantity for _, stack in materials) < upgrade.quantity:
        return None
    silver = None
    if upgrade.silver_cost:
        silver = wallet_balance(database, role_id, SILVER_COIN, default_silver) - upgrade.silver_cost
        if silver < 0:
            return None
        save_wallet_balance(database, role_id, SILVER_COIN, silver)
    changes = {}
    remaining = upgrade.quantity
    for slot, stack in materials:
        amount = min(remaining, stack.quantity)
        changes.update(consume_item_stack(database, role_id, slot, stack, amount))
        remaining -= amount
        if not remaining:
            break
    saved = database.execute(
        """
        UPDATE global_sacred_books SET rank = 2 WHERE character_id = ? AND book_id = ? AND rank = 1
    """,
        (role_id, book_id),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the checked Sacred Book rank")
    return changes, silver


def active_books(database, role_id, books):
    """Load activated books supported by the current profile.

    Args:
        database: Connection to the character database.
        role_id: Current role whose account ownership has been checked.
        books: Configured book definitions by numeric ID.
    Returns:
        Active book IDs and ranks ordered by book ID.
    """
    rows = database.execute(
        """
        SELECT book_id, rank FROM global_sacred_books WHERE character_id = ? ORDER BY book_id
    """,
        (role_id,),
    )
    return tuple((book_id, rank) for book_id, rank in rows if book_id in books)


def book_master_info(entries):
    """Encode book IDs and ranks as parallel repeated scalar fields.

    Args:
        entries: Pairs of activated book ID and rank for the current role.
    Returns:
        Encoded IDs in tag 1 and one rank per ID in tag 2.
    """
    ids = b"".join(integer(1, book_id) for book_id, _ in entries)
    return ids + b"".join(integer(2, rank) for _, rank in entries)
