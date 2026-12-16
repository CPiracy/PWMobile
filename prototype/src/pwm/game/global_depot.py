"""Persistent Depot, account and guild storage for the Global lab server."""

import csv
from dataclasses import dataclass, field
from math import dist, isfinite
from sqlite3 import IntegrityError

from pwm.game.global_inventory import KITBAG_SLOTS, Stack, load_bag, reserve_bag_guids
from pwm.game.global_item_data import read_selected_rows, require_rows
from pwm.protocol.messages import inventory_request, message_type

DepotCategories = message_type("DepotCategories")
SetDepotCategory = message_type("SetDepotCategory")
ManualDepotTransfer = message_type("ManualDepotTransfer")

PUT_DEPOT_ITEM = 10404
TAKE_DEPOT_ITEM = 12535
QUICK_DEPOT_DEPOSIT = 11541
SET_DEPOT_FLAG = 11579
SYNC_DEPOT_FLAGS = 11057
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
DEPOT_FLAGS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_depot_flags (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        group_id INTEGER NOT NULL CHECK (group_id >= 0),
        PRIMARY KEY (character_id, group_id)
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
    group_levels: dict[int, int] = field(default_factory=dict)
    item_groups: dict[int, int] = field(default_factory=dict)
    permanent_items: frozenset[int] = frozenset()

    def __post_init__(self):
        if type(self.slots) is not int or not 1 <= self.slots <= MAX_DEPOT_SLOTS:
            raise ValueError("Invalid Depot capacity")
        if self.group_levels.keys() != set(range(1, len(self.group_levels) + 1)):
            raise ValueError("Depot category IDs must start at one and be contiguous")
        if any(level < 0 for level in self.group_levels.values()) or not (
            set(self.item_groups.values()) <= self.group_levels.keys()
        ):
            raise ValueError("Invalid Depot category metadata")

    def nearby(self, npcs, position):
        return any(
            dist(position, npc.position) <= radius
            for npc in npcs
            if (radius := self.npc_radii.get(npc.data_id)) is not None
        )


def depot_from_tables(directory, bag_profile, slots=DEFAULT_DEPOT_SLOTS, *, npc_data_ids):
    """Read NPC access, storage eligibility and optional categories from Global JD tables.

    Args:
        directory: Directory containing the local JD exports.
        bag_profile: Item IDs available to this server.
        slots: Capacity of the personal Depot.
        npc_data_ids: Scene NPC templates to check for Depot access.

    Returns:
        Depot profile with categories enabled when their tables are available.
    """
    wanted = {str(item_id) for item_id in bag_profile.items}
    rows = read_selected_rows(directory, "CommonItem", ("IsCanStorage",), wanted, optional=("ExistTime",))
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
    groups, items = depot_categories_from_tables(directory, storable)
    permanent = frozenset(item_id for item_id in storable if rows[str(item_id)].get("ExistTime") == "-1")
    return DepotProfile(slots, storable, radii, groups, items, permanent if groups else frozenset())


def depot_categories_from_tables(directory, storable):
    """Read category levels and item membership from the optional JD exports.

    Args:
        directory: Directory containing the local JD exports.
        storable: Item IDs eligible for the personal Depot.

    Returns:
        Required levels by category ID and category IDs by storable item.

    Raises:
        ValueError: Category rows have unexpected columns or duplicate IDs.
    """
    groups_path = directory / "StorageItemGroup_JD.txt"
    if not groups_path.is_file() or not (directory / "StorageItem_JD.txt").is_file():
        return {}, {}
    with groups_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        if not {"Id", "LevelLimit"}.issubset(rows.fieldnames or ()):
            raise ValueError(f"{groups_path.name} has unexpected columns")
        groups = {}
        for row in rows:
            group_id = int(row["Id"])
            if group_id in groups:
                raise ValueError(f"{groups_path.name} has a duplicate ID {group_id}")
            groups[group_id] = int(row["LevelLimit"])
    rows = read_selected_rows(directory, "StorageItem", ("GroupId",), set(map(str, storable)))
    return groups, {int(item): int(row["GroupId"]) for item, row in rows.items()}


def load_depot_flags(database, role_id):
    """Load the selected categories for one role.

    Args:
        database: Connection used to read the current snapshot.
        role_id: Owner of the category preferences.

    Returns:
        Enabled category IDs, including zero for matching existing items.
    """
    return {
        group
        for (group,) in database.execute(
            "SELECT group_id FROM global_depot_flags WHERE character_id = ?",
            (role_id,),
        )
    }


def depot_flags_message(database, role_id, depot_profile):
    """Encode the role's complete category settings for delivery to the client.

    Args:
        database: Connection used to read the current snapshot.
        role_id: Owner of the category preferences.
        depot_profile: Category definitions for this server.

    Returns:
        Boolean for matching existing items and a list indexed by category ID.
    """
    enabled = load_depot_flags(database, role_id)
    flags = [False] + [group in enabled for group in range(1, len(depot_profile.group_levels) + 1)]
    return DepotCategories(same_item=0 in enabled, flags=flags).SerializeToString()


def set_depot_flag(database, role_id, depot_profile, level, payload):
    """Persist a single category change from a native request.

    Args:
        database: Connection in the caller's write transaction.
        role_id: Owner of the category preferences.
        depot_profile: Category definitions for this server.
        level: Current character level.
        payload: Encoded category ID and desired boolean.

    Returns:
        Whether the request was valid and the preference was saved.
    """
    request = inventory_request(SetDepotCategory, payload)
    if request is None or not request.HasField("group_id") or not request.HasField("enabled"):
        return False
    group, enabled = request.group_id, request.enabled
    if group != 0:
        minimum = depot_profile.group_levels.get(group)
        if minimum is None or enabled and level < minimum:
            return False
    if enabled:
        database.execute(
            """
            INSERT INTO global_depot_flags (character_id, group_id) VALUES (?, ?)
            ON CONFLICT (character_id, group_id) DO NOTHING
        """,
            (role_id, group),
        )
    else:
        database.execute("DELETE FROM global_depot_flags WHERE character_id = ? AND group_id = ?", (role_id, group))
    return True


def move_quick_depot(database, role_id, bag_profile, depot_profile, level, *, include_kitbag=False):
    """Deposit whole eligible stacks using the existing personal Depot transfer.

    Args:
        database: Connection in the caller's write transaction.
        role_id: Owner of the bag, settings and Depot.
        bag_profile: Backpack capacity and item catalogue.
        depot_profile: Personal Depot capacity, categories and eligible items.
        level: Current character level.
        include_kitbag: Whether the separate materials bag is enabled.

    Returns:
        Source bag type, source slot, Depot slot and stack for each completed move.

    Raises:
        IntegrityError: A validated write did not affect exactly one row.
    """
    enabled = load_depot_flags(database, role_id)
    categories = {
        group for group, minimum in depot_profile.group_levels.items() if group in enabled and level >= minimum
    }
    existing = set()
    if 0 in enabled:
        existing = {(stack.item_id, stack.bound) for stack in load_depot(database, role_id).values()}
    if not categories and not existing:
        return []
    moved = []
    for kitbag in (False, True) if include_kitbag else (False,):
        for stack in load_bag(database, role_id, kitbag=kitbag).values():
            item = bag_profile.items.get(stack.item_id)
            if item is None or stack.item_id not in depot_profile.storable_items or stack.quantity > item.max_stack:
                continue
            same_item = (
                stack.item_id in depot_profile.permanent_items
                and item.max_stack > 1
                and (stack.item_id, stack.bound) in existing
            )
            if depot_profile.item_groups.get(stack.item_id) in categories or same_item:
                result = move_depot(
                    database, role_id, bag_profile, depot_profile, stack.guid, deposit=True, source_kitbag=kitbag
                )
                if result is not None:
                    moved.append((kitbag, *result))
    return moved


def depot_item_guid(payload):
    """Read the GUID of a whole-stack manual Depot request."""
    request = inventory_request(ManualDepotTransfer, payload)
    if request is not None and 0 < request.item_guid < 2**63:
        return request.item_guid
    return None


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
    return {
        slot: Stack(item_id, guid, bool(bound), quantity)
        for slot, item_id, guid, bound, quantity in database.execute(
            f"""
                SELECT slot, item_id, guid, bound, quantity FROM {table}
                WHERE {owner_column} = ? ORDER BY slot
            """,
            (owner,),
        )
    }


def move_depot(
    database, role_id, bag_profile, depot_profile, guid, *, deposit, source_kitbag=False, destination_kitbag_items=None
):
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
    moved = _move_stack(
        database, source, destination, guid, capacity, eligible=lambda stack: stack.item_id in storable_items
    )
    if moved is not None and not deposit and kitbag:
        reserve_bag_guids(database)
    return moved


def guild_storage_eligible(profile, item_id):
    """Check that the guild can store and withdraw an unbound item of this type."""
    item = profile.items.get(item_id)
    return (
        item is not None
        and item_id not in profile.equipment
        and item.mount_skin is None
        and item.costume is None
        and (profile.container is None or item_id != profile.container.item_id)
    )


def store_guild_reward(database, guild_id, item_id, capacity):
    """Reserve a new stack in the original guild or leave the award pending."""
    if not capacity or not database.execute("SELECT 1 FROM local_guilds WHERE id = ?", (guild_id,)).fetchone():
        return False
    occupied = {
        row[0] for row in database.execute("SELECT slot FROM global_guild_storage WHERE guild_id = ?", (guild_id,))
    }
    slot = next((i for i in range(capacity) if i not in occupied), None)
    if slot is None:
        return False
    guids = reserve_bag_guids(database, 1)
    if guids is None:
        return False
    saved = database.execute(
        """
        INSERT INTO global_guild_storage (guid, guild_id, slot, item_id, bound, quantity)
        VALUES (?, ?, ?, ?, 0, 1)
    """,
        (next(guids), guild_id, slot, item_id),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Missing guild reward stack")
    return True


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
        return guild_storage_eligible(bag_profile, stack.item_id)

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
    row = database.execute(
        f"""
        SELECT slot, item_id, bound, quantity FROM {source_table} WHERE {source_column} = ? AND guid = ?
    """,
        (source_owner, guid),
    ).fetchone()
    if row is None:
        return None
    source_slot, item_id, bound, quantity = row
    stack = Stack(item_id, guid, bool(bound), quantity)
    if not eligible(stack):
        return None

    other_packs = database.execute(
        """
        SELECT name FROM sqlite_schema WHERE type = 'table' AND name != ?
        AND name IN ('global_bag', 'global_kitbag', 'global_depot', 'global_account_storage', 'global_guild_storage')
    """,
        (source_table,),
    ).fetchall()
    if any(database.execute(f"SELECT 1 FROM {table} WHERE guid = ?", (guid,)).fetchone() for (table,) in other_packs):
        return None

    occupied = {
        slot
        for (slot,) in database.execute(
            f"""
        SELECT slot FROM {target_table} WHERE {target_column} = ?
    """,
            (target_owner,),
        )
    }
    destination_slot = next((slot for slot in range(capacity) if slot not in occupied), None)
    if destination_slot is None:
        return None

    inserted = database.execute(
        f"""
        INSERT INTO {target_table} (guid, {target_column}, slot, item_id, bound, quantity)
        VALUES (?, ?, ?, ?, ?, ?)
    """,
        (guid, target_owner, destination_slot, item_id, bound, quantity),
    )
    if inserted.rowcount != 1:
        raise IntegrityError("Could not store the transfer destination stack")
    removed = database.execute(
        f"DELETE FROM {source_table} WHERE {source_column} = ? AND guid = ?", (source_owner, guid)
    )
    if removed.rowcount != 1:
        raise IntegrityError("Could not remove the storage transfer source stack")
    return source_slot, destination_slot, stack
