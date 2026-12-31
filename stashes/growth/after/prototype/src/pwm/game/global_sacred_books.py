"""Sacred Book activation and rank progression for authored Global profiles."""

from dataclasses import dataclass

from pwm.db import books as library
from pwm.db.books import BOOK_SCHEMA as BOOK_SCHEMA
from pwm.db.books import FIRST_SLOT_SCHEMA as FIRST_SLOT_SCHEMA
from pwm.db.books import set_first_slot as set_first_slot
from pwm.game.global_inventory import consume_item_stack, load_bag, positive_item_integer
from pwm.game.global_item_combine import CombineRecipe, combine_items
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.catalog import command_type, unsigned_arguments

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
    grants a permanent first rank and applies any configured Luck bonus.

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
            or not positive_item_integer(row["item_id"])
            or type(row["luck_bonus"]) is not int
            or not 0 <= row["luck_bonus"] < 2**31
            or row["item_id"] not in bag.items
        ):
            raise ValueError("A Sacred Book requires a configured backpack item and a nonnegative Luck bonus")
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
    library.initialize(database, first_slot=first_slot)
    for book_id, book in books.items():
        if book.max_hp_at(1) is None and book.max_hp_at(2) is None:
            continue
        for role_id, rank in library.owners_with_stats(database, book_id):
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
    return library.apply_health(database, role_id, book_id, bonus)


def book_request(payload, *, command=ACTIVATE_BOOK, decoded=None):
    """Decode the single positive ID used by activation and upgrade requests.

    Args:
        payload: Protobuf bytes without frame headers or transport encoding.
        command: Activation or upgrade opcode.
        decoded: Optional request model from the dispatcher.
    Returns:
        The requested book ID, or None for a malformed request.
    """
    args = unsigned_arguments(command, payload, 1, decoded=decoded)
    return args[0] if args and positive_item_integer(args[0]) else None


def compose_request(payload, *, decoded=None):
    """Read the book ID from a native request for a bound product."""
    args = unsigned_arguments(COMPOSE_BOOK, payload, 2, decoded=decoded)
    return args[0] if args and not args[1] and positive_item_integer(args[0]) else None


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


def first_slot_request(payload, *, decoded=None):
    """Return a requested unbound book ID, zero for removal or None for invalid input."""
    args = unsigned_arguments(SET_BOARD_SLOT, payload, 4, decoded=decoded)
    if not args:
        return None
    slot, book_id, bound, action = args
    if slot or bound:
        return None
    if action == 1 and positive_item_integer(book_id):
        return book_id
    return 0 if action == 0 and book_id == 0 else None


def resolve_equip_bonuses(database, role_id):
    """Read the installed Resolve rank for the confirmed physical profession."""
    rank = library.equipped_rank(database, role_id, RESOLVE_ID, BLADEMASTER)
    return RESOLVE_EQUIP_BONUSES[rank] if rank is not None else (0, 0)


def first_slot_snapshot(database, role_id, books):
    """Encode the saved unbound slot and the Unformed board identity."""
    saved = library.first_slot(database, role_id)
    board = command_type(BOARD_SETUP)(f4=UNFORMED_FORMATION)
    if saved is not None and saved in books:
        board.f1.append(0)
        board.f2.append(saved)
        board.f3.append(False)
    return board.SerializeToString()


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
    return library.activate(database, role_id, book_id, book.item_id)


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
    if library.rank(database, role_id, book_id) != 1:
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
    library.upgrade(database, role_id, book_id)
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
    rows = library.ranks(database, role_id)
    return tuple((book_id, rank) for book_id, rank in rows if book_id in books)


def book_master_info(entries):
    """Encode book IDs and ranks as parallel repeated scalar fields.

    Args:
        entries: Pairs of activated book ID and rank for the current role.
    Returns:
        Encoded IDs in tag 1 and one rank per ID in tag 2.
    """
    info = command_type(BOOK_MASTER_INFO)()
    for book_id, rank in entries:
        info.f1.append(book_id)
        info.f2.append(rank)
    return info.SerializeToString()
