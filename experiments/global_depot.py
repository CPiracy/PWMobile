"""Persistent personal Depot for the Global lab server."""

from dataclasses import dataclass
from math import dist, isfinite
from sqlite3 import IntegrityError

from global_inventory import Stack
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
    return {slot: Stack(item_id, guid, bool(bound), quantity)
            for slot, item_id, guid, bound, quantity in database.execute("""
                SELECT slot, item_id, guid, bound, quantity FROM global_depot
                WHERE character_id = ? ORDER BY slot
            """, (role_id,))}


def move_depot(database, role_id, bag_profile, depot_profile, guid, *, deposit, source_kitbag=False):
    """Move a complete stack inside the caller's write transaction."""
    if deposit:
        source = "global_kitbag" if source_kitbag else "global_bag"
        destination = "global_depot"
        capacity = depot_profile.slots
    else:
        source, destination = "global_depot", "global_bag"
        capacity = bag_profile.slots
    row = database.execute(f"""
        SELECT slot, item_id, bound, quantity FROM {source} WHERE character_id = ? AND guid = ?
    """, (role_id, guid)).fetchone()
    if row is None:
        return None
    source_slot, item_id, bound, quantity = row
    if item_id not in depot_profile.storable_items:
        return None

    other_packs = [destination]
    if source == "global_kitbag":
        other_packs.append("global_bag")
    elif database.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'global_kitbag'").fetchone():
        other_packs.append("global_kitbag")
    if any(database.execute(f"SELECT 1 FROM {pack} WHERE guid = ?", (guid,)).fetchone() for pack in other_packs):
        return None

    occupied = {slot for slot, in database.execute(f"""
        SELECT slot FROM {destination} WHERE character_id = ?
    """, (role_id,))}
    destination_slot = next((slot for slot in range(capacity) if slot not in occupied), None)
    if destination_slot is None:
        return None

    removed = database.execute(f"DELETE FROM {source} WHERE character_id = ? AND guid = ?", (role_id, guid))
    if removed.rowcount != 1:
        raise IntegrityError("Could not remove the Depot transfer source stack")
    inserted = database.execute(f"""
        INSERT INTO {destination} (guid, character_id, slot, item_id, bound, quantity)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (guid, role_id, destination_slot, item_id, bound, quantity))
    if inserted.rowcount != 1:
        raise IntegrityError("Could not store the Depot transfer destination stack")
    return source_slot, destination_slot, Stack(item_id, guid, bool(bound), quantity)
