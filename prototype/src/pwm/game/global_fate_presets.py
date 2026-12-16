"""Persist the active preset of the local Fate Chart profile."""

from sqlite3 import IntegrityError

from pwm.db.transaction import has_transaction
from pwm.game.global_inventory import spend_material
from pwm.protocol.global_wire import integer, scalar_fields

OPEN_FATE_CHART = 2135
SELECT_PRESET = 12723
SYNC_FATE = 10525
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_fate_presets (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        preset_id INTEGER NOT NULL CHECK (preset_id BETWEEN 0 AND 2)
    )
"""
SLOT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_fate_preset_slots (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        preset_id INTEGER NOT NULL CHECK (preset_id BETWEEN 0 AND 2),
        slot_id INTEGER NOT NULL CHECK (slot_id >= 0),
        guid INTEGER NOT NULL,
        PRIMARY KEY (character_id, preset_id, slot_id),
        UNIQUE (character_id, preset_id, guid)
    )
"""
DELETE_SLOT_ON_ITEM_DELETE = """
    CREATE TRIGGER IF NOT EXISTS delete_fate_preset_slot_on_item_delete
    AFTER DELETE ON global_bag
    BEGIN
        DELETE FROM global_fate_preset_slots WHERE guid = OLD.guid;
    END
"""
DELETE_SLOT_ON_ITEM_CHANGE = """
    CREATE TRIGGER IF NOT EXISTS delete_fate_preset_slot_on_item_change
    AFTER UPDATE OF character_id, quantity, item_id ON global_bag
    WHEN NEW.character_id != OLD.character_id OR NEW.quantity != 1 OR NEW.item_id != OLD.item_id
    BEGIN
        DELETE FROM global_fate_preset_slots WHERE guid = OLD.guid;
    END
"""
UPGRADE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_fate_item_upgrades (
        guid INTEGER PRIMARY KEY CHECK (guid BETWEEN 1 AND 9223372036854775807),
        rank INTEGER NOT NULL CHECK (rank = 1)
    )
"""
ITEM_CONTAINERS = (
    "global_bag",
    "global_depot",
    "global_kitbag",
    "global_account_storage",
    "global_guild_storage",
    "global_shop_buyback",
)
DELETE_UPGRADE_ON_ITEM_CHANGE = """
    CREATE TRIGGER IF NOT EXISTS delete_fate_item_upgrade_on_item_change
    AFTER UPDATE OF item_id ON global_bag
    WHEN NEW.item_id != OLD.item_id
    BEGIN
        DELETE FROM global_fate_item_upgrades WHERE guid = OLD.guid;
    END
"""


def requested_preset(payload):
    """Decode the selected preset after checking the three client slot indices.

    Args:
        payload: Encoded body of the preset selection request.

    Returns:
        The selected index, or None for a malformed or unknown selection.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if len(fields) == 1 and fields[0][1] in range(3):
        return fields[0][1]
    return None


def snapshot(database, role_id, *, selected=None):
    """Read the authoritative preset after an optional selection.

    This profile has no Fate Chip or cultivation stage. The client refresh
    consumes these values together with the active index.

    Args:
        database: World database in the caller's transaction.
        role_id: Selected character that owns the preset.
        selected: New preset index, or None for a read-only snapshot.

    Returns:
        The encoded Fate Chart snapshot.

    Raises:
        sqlite3.Error: SQLite could not record or read the state.
    """
    if selected is not None:
        database.execute(
            """
            INSERT INTO global_fate_presets (character_id, preset_id) VALUES (?, ?)
            ON CONFLICT(character_id) DO UPDATE SET preset_id = excluded.preset_id
            WHERE preset_id <> excluded.preset_id
        """,
            (role_id, selected),
        )
    row = database.execute("SELECT preset_id FROM global_fate_presets WHERE character_id = ?", (role_id,)).fetchone()
    return integer(1, 0) + integer(2, 0) + integer(3, 0) + integer(5, 0 if row is None else row[0])


def create_slot_schema(database):
    """Create preset item slots and remove references to lost backpack items.

    Args:
        database: World database in the caller's schema transaction.
    """
    database.execute(SLOT_SCHEMA)
    database.execute(DELETE_SLOT_ON_ITEM_DELETE)
    database.execute(DELETE_SLOT_ON_ITEM_CHANGE)


def active_preset(database, role_id):
    """Read the selected preset, using preset zero for a new character.

    Args:
        database: World database in the caller's transaction.
        role_id: Character whose selected preset is requested.

    Returns:
        The selected preset index, or None when the role does not exist.
    """
    role = database.execute("SELECT 1 FROM global_roles WHERE character_id = ?", (role_id,)).fetchone()
    if role is None:
        return None
    row = database.execute("SELECT preset_id FROM global_fate_presets WHERE character_id = ?", (role_id,)).fetchone()
    return 0 if row is None else row[0]


def slots(database, role_id, *, allowed_slots):
    """Read valid item GUIDs for the selected preset.

    Recheck ownership and compatibility against the current backpack so stale
    rows can never restore an item that is no longer available to the role.

    Args:
        database: World database in the caller's transaction.
        role_id: Character whose selected preset is requested.
        allowed_slots: Mapping of slot IDs to compatible item ID collections.

    Returns:
        A mapping from valid slot IDs to backpack GUIDs.
    """
    preset_id = active_preset(database, role_id)
    if preset_id is None:
        return {}
    rows = database.execute(
        """
        SELECT slots.slot_id, slots.guid, bag.item_id, bag.quantity
        FROM global_fate_preset_slots AS slots
        LEFT JOIN global_bag AS bag ON bag.guid = slots.guid AND bag.character_id = slots.character_id
        WHERE slots.character_id = ? AND slots.preset_id = ?
    """,
        (role_id, preset_id),
    ).fetchall()
    valid = {}
    for slot_id, guid, item_id, quantity in rows:
        compatible = allowed_slots.get(slot_id, ())
        if item_id is not None and quantity == 1 and item_id in compatible:
            valid[slot_id] = guid
    return valid


def update_slot(database, role_id, preset_id, slot_id, item_guid, *, allowed_slots):
    """Set or clear one item in the selected Fate preset.

    Args:
        database: World database in the caller's transaction.
        role_id: Character whose preset is being changed.
        preset_id: Preset index selected by the character.
        slot_id: Configured Fate Chart slot.
        item_guid: Unique backpack GUID, or None to clear this slot.
        allowed_slots: Mapping of slot IDs to compatible item ID collections.

    Returns:
        Whether the requested slot update was accepted.

    Raises:
        IntegrityError: A valid change did not reach storage.
    """
    if (
        type(preset_id) is not int
        or preset_id not in range(3)
        or type(slot_id) is not int
        or not 0 <= slot_id < 2**31
        or active_preset(database, role_id) != preset_id
    ):
        return False
    if item_guid is None:
        removed = database.execute(
            """
            DELETE FROM global_fate_preset_slots
            WHERE character_id = ? AND preset_id = ? AND slot_id = ?
        """,
            (role_id, preset_id, slot_id),
        )
        if removed.rowcount == 1:
            return True
        if database.execute(
            """
            SELECT 1 FROM global_fate_preset_slots
            WHERE character_id = ? AND preset_id = ? AND slot_id = ?
        """,
            (role_id, preset_id, slot_id),
        ).fetchone():
            raise IntegrityError("Could not clear Fate slot")
        return slot_id in allowed_slots
    if slot_id not in allowed_slots:
        return False
    if type(item_guid) is not int or not 0 < item_guid <= 2**63 - 1:
        return False
    item = database.execute(
        """
        SELECT item_id FROM global_bag
        WHERE guid = ? AND character_id = ? AND quantity = 1
    """,
        (item_guid, role_id),
    ).fetchone()
    if item is None or item[0] not in allowed_slots[slot_id]:
        return False
    duplicate = database.execute(
        """
        SELECT 1 FROM global_fate_preset_slots
        WHERE character_id = ? AND preset_id = ? AND guid = ? AND slot_id != ?
    """,
        (role_id, preset_id, item_guid, slot_id),
    ).fetchone()
    if duplicate is not None:
        return False
    saved = database.execute(
        """
        INSERT INTO global_fate_preset_slots (character_id, preset_id, slot_id, guid)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (character_id, preset_id, slot_id) DO UPDATE SET guid = excluded.guid
    """,
        (role_id, preset_id, slot_id, item_guid),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save Fate slot")
    return True


def create_upgrade_schema(database):
    """Remove a rank only when its item leaves the last enabled container.

    Transfers insert the destination before deleting the source. Refresh the
    triggers on startup because a later profile can enable additional stores.

    Args:
        database: World database in the caller's schema transaction.
    """
    database.execute(UPGRADE_SCHEMA)
    database.execute("DROP TRIGGER IF EXISTS delete_fate_item_upgrade_on_item_delete")
    tables = {row[0] for row in database.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    containers = [table for table in ITEM_CONTAINERS if table in tables]
    locations = " UNION ALL ".join(
        f"SELECT 1 FROM {table} WHERE guid = OLD.guid AND item_id = OLD.item_id" for table in containers
    )
    for table in containers:
        database.execute(f"DROP TRIGGER IF EXISTS delete_fate_upgrade_from_{table}")
        database.execute(f"""
            CREATE TRIGGER delete_fate_upgrade_from_{table} AFTER DELETE ON {table}
            BEGIN
                DELETE FROM global_fate_item_upgrades WHERE guid = OLD.guid AND NOT EXISTS ({locations});
            END
        """)
    database.execute(DELETE_UPGRADE_ON_ITEM_CHANGE)


def upgrade(database, role_id, guid, *, item_ids, material_id, quantity, selected=None):
    """Upgrade one eligible owned item and spend its material atomically.

    Args:
        database: World database in the caller's write transaction.
        role_id: Character that owns the item and pays the material.
        guid: Unique GUID of the eligible single backpack item.
        item_ids: Item IDs eligible for this authored upgrade.
        material_id: Item ID required for the upgrade.
        quantity: Positive quantity of material required.
        selected: Optional exact backpack GUID and amount pairs supplied by the client.

    Returns:
        Changed backpack slots, or None when the upgrade was refused.
    """
    if (
        type(guid) is not int
        or not 0 < guid <= 2**63 - 1
        or type(material_id) is not int
        or material_id <= 0
        or type(quantity) is not int
        or quantity <= 0
        or material_id in item_ids
    ):
        return None
    if database.execute("SELECT 1 FROM global_roles WHERE character_id = ?", (role_id,)).fetchone() is None:
        return None
    item = database.execute(
        """
        SELECT item_id FROM global_bag WHERE guid = ? AND character_id = ? AND quantity = 1
    """,
        (guid, role_id),
    ).fetchone()
    if item is None or item[0] not in item_ids:
        return None
    if database.execute("SELECT 1 FROM global_fate_item_upgrades WHERE guid = ?", (guid,)).fetchone() is not None:
        return None
    database.execute("SAVEPOINT fate_item_upgrade")
    saved = False
    try:
        changes = spend_material(database, role_id, material_id, quantity, selected=selected)
        if changes is not None:
            saved = (
                database.execute("INSERT INTO global_fate_item_upgrades (guid, rank) VALUES (?, 1)", (guid,)).rowcount
                == 1
            )
        return changes if saved else None
    finally:
        if has_transaction(database):
            if not saved:
                database.execute("ROLLBACK TO fate_item_upgrade")
            database.execute("RELEASE fate_item_upgrade")


def upgraded(database, guid):
    """Check whether an existing backpack item owns the authored upgrade.

    Args:
        database: World database in the caller's transaction.
        guid: Unique GUID of the backpack item.

    Returns:
        Whether the still-existing item has the upgrade.
    """
    if type(guid) is not int or not 0 < guid <= 2**63 - 1:
        return False
    return (
        database.execute(
            """
        SELECT 1 FROM global_fate_item_upgrades AS upgrades
        JOIN global_bag AS bag ON bag.guid = upgrades.guid
        WHERE upgrades.guid = ? AND bag.quantity = 1
    """,
            (guid,),
        ).fetchone()
        is not None
    )
