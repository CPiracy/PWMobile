"""Install SQLite triggers for inventory changes made by any writer."""

from pwm.db.listings import OPEN_LISTING
from pwm.db.query import run_ddl, table_names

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
ITEM_CONTAINERS = (
    "global_bag",
    "global_equipment",
    "global_equipped_container",
    "global_depot",
    "global_kitbag",
    "global_account_storage",
    "global_guild_storage",
    "global_shop_buyback",
    "global_ground_drops",
    "global_auction_lots",
)
DELETE_UPGRADE_ON_ITEM_CHANGE = """
    CREATE TRIGGER IF NOT EXISTS delete_fate_item_upgrade_on_item_change
    AFTER UPDATE OF item_id ON global_bag
    WHEN NEW.item_id != OLD.item_id
    BEGIN
        DELETE FROM global_fate_item_upgrades WHERE guid = OLD.guid;
    END
"""


def install_slot_triggers(database):
    """Clear references to items removed from a preset.

    Args:
        database: Current schema transaction.
    """
    run_ddl(database, DELETE_SLOT_ON_ITEM_DELETE)
    run_ddl(database, DELETE_SLOT_ON_ITEM_CHANGE)


def _rank_cleanup(containers, guid, item):
    """Build the deletion statement for an identity with no remaining live location.

    Args:
        containers: Available storage tables and identity column names.
        guid: SQL expression selecting the departing item GUID.
        item: SQL expression selecting the departing item type.

    Returns:
        SQL statement for the inventory and escrow cleanup triggers.
    """
    locations = " UNION ALL ".join(
        f"SELECT 1 FROM {table} WHERE {column} = {guid} AND item_id = {item}"
        + (f" AND {OPEN_LISTING}" if table == "global_auction_lots" else "")
        for table, column in containers.items()
    )
    return f"DELETE FROM global_fate_item_upgrades WHERE guid = {guid} AND NOT EXISTS ({locations})"


def install_upgrade_triggers(database):
    """Refresh upgrade tracking for the containers enabled in this profile.

    Args:
        database: Current schema transaction.
    """
    run_ddl(database, "DROP TRIGGER IF EXISTS delete_fate_item_upgrade_on_item_delete")
    run_ddl(database, "DROP TRIGGER IF EXISTS delete_fate_upgrade_on_auction_return")
    run_ddl(database, "DROP TRIGGER IF EXISTS delete_fate_upgrade_on_auction_sale")
    tables = table_names(database)
    containers = {
        table: "source_guid" if table in {"global_ground_drops", "global_auction_lots"} else "guid"
        for table in ITEM_CONTAINERS
        if table in tables and (table != "global_auction_lots" or "lab_auction_sales" in tables)
    }
    if "global_auction_lots" not in containers:
        run_ddl(database, "DROP TRIGGER IF EXISTS delete_fate_upgrade_from_global_auction_lots")
    for table, guid in containers.items():
        cleanup = _rank_cleanup(containers, f"OLD.{guid}", "OLD.item_id")
        run_ddl(database, f"DROP TRIGGER IF EXISTS delete_fate_upgrade_from_{table}")
        run_ddl(
            database,
            f"""
            CREATE TRIGGER delete_fate_upgrade_from_{table} AFTER DELETE ON {table}
            WHEN OLD.{guid} IS NOT NULL
            BEGIN
                {cleanup};
            END
        """,
        )
    if "global_auction_lots" in containers:
        cleanup = _rank_cleanup(containers, "OLD.source_guid", "OLD.item_id")
        run_ddl(
            database,
            f"""
            CREATE TRIGGER delete_fate_upgrade_on_auction_return AFTER UPDATE OF cancelled_at ON global_auction_lots
            WHEN OLD.cancelled_at IS NULL AND NEW.cancelled_at IS NOT NULL
            BEGIN
                {cleanup};
            END
        """,
        )
        cleanup = _rank_cleanup(
            containers,
            "(SELECT source_guid FROM global_auction_lots WHERE id = NEW.lot_id)",
            "(SELECT item_id FROM global_auction_lots WHERE id = NEW.lot_id)",
        )
        run_ddl(
            database,
            f"""
            CREATE TRIGGER delete_fate_upgrade_on_auction_sale AFTER INSERT ON lab_auction_sales
            BEGIN
                {cleanup};
            END
        """,
        )
    run_ddl(database, DELETE_UPGRADE_ON_ITEM_CHANGE)
