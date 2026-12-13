"""Persistent Depot, account and guild storage for the Global lab server."""

from dataclasses import dataclass
from math import dist, isfinite
from sqlite3 import IntegrityError

from global_inventory import KITBAG_SLOTS, Stack, reserve_bag_guids
from global_item_data import read_selected_rows, require_rows
from global_wire import scalar_fields


PUT_DEPOT_ITEM = 10404
TAKE_DEPOT_ITEM = 12535
DEPOT_PACK = 3
DEPOT_DIALOG_ID = "381"
DEFAULT_DEPOT_SLOTS = 25
MAX_DEPOT_SLOTS = 500
DEPOT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_depot (
        guid INTEGER PRIMARY KEY,
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        slot INTEGER NOT NULL CHECK (slot >= 0),
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound IN (0, 1)),
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        UNIQUE (character_id, slot)
    )
"""
ACCOUNT_STORAGE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_account_storage (
        guid INTEGER PRIMARY KEY CHECK (guid > 0),
        account_id TEXT NOT NULL,
        slot INTEGER NOT NULL CHECK (slot >= 0),
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound = 0),
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        UNIQUE (account_id, slot)
    )
"""


@dataclass(frozen=True)
class DepotProfile:
    slots: int
    storable_items: frozenset[int]
    npc_radii: dict[int, float]

    def __post_init__(self):
        if type(self.slots) is not int or not 1 <= self.slots <= MAX_DEPOT_SLOTS:
            raise ValueError("Invalid Depot capacity")

    def nearby(self, npcs, position):
        return any(dist(position, npc.position) <= radius
                   for npc in npcs if (radius := self.npc_radii.get(npc.data_id)) is not None)


def depot_from_tables(directory, bag_profile, slots=DEFAULT_DEPOT_SLOTS, *, npc_data_ids):
    """Read storage eligibility and NPC access from the Global JD tables."""
    wanted = {str(item_id) for item_id in bag_profile.items}
    rows = read_selected_rows(directory, "CommonItem", ("IsCanStorage",), wanted)
    require_rows("CommonItem", rows, wanted)
    storable = frozenset(int(key) for key, row in rows.items() if row["IsCanStorage"] == "1")
    dialog = {DEPOT_DIALOG_ID}
    dialogs = read_selected_rows(directory, "NpcDialog", ("OptionText1",), dialog)
    require_rows("NpcDialog", dialogs, dialog)
    npcs = read_selected_rows(directory, "NpcAttr", ("DialogID", "DialogRadius"), set(map(str, npc_data_ids)))
    radii = {}
    for key, npc in npcs.items():
        if npc["DialogID"] == DEPOT_DIALOG_ID:
            radius = float(npc["DialogRadius"])
            if isfinite(radius) and radius > 0:
                radii[int(key)] = radius
    return DepotProfile(slots, storable, radii)


def depot_item_guid(payload):
    """Read the GUID of a whole-stack manual Depot request."""
    try:
        (tag, guid), = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return guid if tag == 1 and 0 < guid < 2**63 else None


def load_depot(database, role_id):
    """Load the role's own Depot slots for the client snapshot."""
    return _load_slots(database, "global_depot", "character_id", role_id)


def _shared_storage_owner(account_id, guild_id):
    """Select the internal storage table and owner from a verified membership."""
    if guild_id is not None:
        return "global_guild_storage", "guild_id", guild_id
    return "global_account_storage", "account_id", account_id


def load_shared_storage(database, account_id, *, guild_id=None):
    """Load shared slots owned by the account or its role's guild.

    Args:
        database: Connection used to read the current snapshot.
        account_id: Account that owns the role.
        guild_id: Verified guild ID, or None for account storage.

    Returns:
        Stored stacks keyed by slot.
    """
    return _load_slots(database, *_shared_storage_owner(account_id, guild_id))


def _load_slots(database, table, owner_column, owner):
    """Read slot-indexed stacks from an internal storage table.

    Args:
        database: Connection used to read the current snapshot.
        table: Storage table from the server code.
        owner_column: Ownership field from the server code.
        owner: Role or account key.

    Returns:
        Stored stacks keyed by slot.
    """
    return {slot: Stack(item_id, guid, bool(bound), quantity)
            for slot, item_id, guid, bound, quantity in database.execute(f"""
                SELECT slot, item_id, guid, bound, quantity FROM {table}
                WHERE {owner_column} = ? ORDER BY slot
            """, (owner,))}


def move_depot(database, role_id, bag_profile, depot_profile, guid, *, deposit, source_kitbag=False,
               destination_kitbag_items=None):
    """Move a complete stack between a role's own bag and Depot.

    Args:
        database: Connection in the caller's write transaction.
        role_id: Owner of the bag and Depot.
        bag_profile: Backpack capacity and item catalogue.
        depot_profile: Personal Depot capacity and eligible items.
        guid: Identifier of the stack to move.
        deposit: Whether to put the stack into the Depot.
        source_kitbag: Whether a deposit comes from the materials bag.
        destination_kitbag_items: Eligible item IDs for a withdrawal to Knapsack, or None for Bag.

    Returns:
        Source slot, destination slot and stack, or None if the move is refused.
    """
    kitbag = source_kitbag if deposit else destination_kitbag_items is not None
    bag = ("global_kitbag" if kitbag else "global_bag", "character_id", role_id)
    depot = ("global_depot", "character_id", role_id)
    source, destination = (bag, depot) if deposit else (depot, bag)
    bag_capacity = KITBAG_SLOTS if kitbag else bag_profile.slots
    capacity = depot_profile.slots if deposit else bag_capacity
    storable_items = depot_profile.storable_items
    if not deposit and kitbag:
        storable_items = storable_items.intersection(destination_kitbag_items)
    moved = _move_stack(database, source, destination, guid, capacity,
                        eligible=lambda stack: stack.item_id in storable_items)
    if moved is not None and not deposit and kitbag:
        reserve_bag_guids(database)
    return moved


def move_shared_storage(database, account_id, role_id, bag_profile, storage_slots, guid, *, deposit, guild_id=None):
    """Transfer an unbound stack between an owned bag and shared storage.

    Args:
        database: Connection in the caller's write transaction.
        account_id: Account that owns the selected role.
        role_id: Owned role whose bag is involved in the transfer.
        bag_profile: Backpack capacity and item catalogue.
        storage_slots: Shared storage capacity.
        guid: Identifier of the stack to move.
        deposit: Whether to put the stack into shared storage.
        guild_id: Verified guild ID, or None for account storage.

    Returns:
        Source slot, destination slot and stack, or None if the move is refused.
    """
    bag = ("global_bag", "character_id", role_id)
    storage = _shared_storage_owner(account_id, guild_id)
    source, destination = (bag, storage) if deposit else (storage, bag)
    capacity = storage_slots if deposit else bag_profile.slots

    def eligible(stack):
        """Check that the stack can be stored and returned to the backpack.

        Args:
            stack: Existing stack selected for transfer.

        Returns:
            Whether the stack is unbound and fits the current item profile.
        """
        item = bag_profile.items.get(stack.item_id)
        if stack.bound or item is None or stack.quantity > item.max_stack:
            return False
        if guild_id is None:
            return True
        return (stack.item_id not in bag_profile.equipment and item.mount_skin is None and item.costume is None
                and (bag_profile.container is None or stack.item_id != bag_profile.container.item_id))

    return _move_stack(database, source, destination, guid, capacity, eligible=eligible)


def _move_stack(database, source, destination, guid, capacity, *, eligible):
    """Move one complete stack inside a write transaction.

    Args:
        database: Connection in the caller's write transaction.
        source: Source table, ownership column and owner key.
        destination: Destination table, ownership column and owner key.
        guid: Identifier of the stack to move.
        capacity: Number of slots in the destination.
        eligible: Predicate for moving the fetched stack.

    Returns:
        Source slot, destination slot and stack, or None if the move is refused.

    Raises:
        IntegrityError: A validated write did not affect exactly one row.
    """
    source_table, source_column, source_owner = source
    target_table, target_column, target_owner = destination
    row = database.execute(f"""
        SELECT slot, item_id, bound, quantity FROM {source_table} WHERE {source_column} = ? AND guid = ?
    """, (source_owner, guid)).fetchone()
    if row is None:
        return None
    source_slot, item_id, bound, quantity = row
    stack = Stack(item_id, guid, bool(bound), quantity)
    if not eligible(stack):
        return None

    other_packs = database.execute("""
        SELECT name FROM sqlite_schema WHERE type = 'table' AND name != ?
        AND name IN ('global_bag', 'global_kitbag', 'global_depot', 'global_account_storage', 'global_guild_storage')
    """, (source_table,)).fetchall()
    if any(database.execute(f"SELECT 1 FROM {table} WHERE guid = ?", (guid,)).fetchone() for table, in other_packs):
        return None

    occupied = {slot for slot, in database.execute(f"""
        SELECT slot FROM {target_table} WHERE {target_column} = ?
    """, (target_owner,))}
    destination_slot = next((slot for slot in range(capacity) if slot not in occupied), None)
    if destination_slot is None:
        return None

    removed = database.execute(f"DELETE FROM {source_table} WHERE {source_column} = ? AND guid = ?",
                               (source_owner, guid))
    if removed.rowcount != 1:
        raise IntegrityError("Could not remove the storage transfer source stack")
    inserted = database.execute(f"""
        INSERT INTO {target_table} (guid, {target_column}, slot, item_id, bound, quantity)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (guid, target_owner, destination_slot, item_id, bound, quantity))
    if inserted.rowcount != 1:
        raise IntegrityError("Could not store the transfer destination stack")
    return source_slot, destination_slot, stack
