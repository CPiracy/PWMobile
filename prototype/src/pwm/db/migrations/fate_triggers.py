"""Install SQLite triggers for inventory changes made by any writer."""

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


def install_upgrade_triggers(database):
    """Refresh upgrade tracking for the containers enabled in this profile.

    Args:
        database: Current schema transaction.
    """
    run_ddl(database, "DROP TRIGGER IF EXISTS delete_fate_item_upgrade_on_item_delete")
    tables = table_names(database)
    containers = {
        table: "source_guid" if table == "global_ground_drops" else "guid"
        for table in ITEM_CONTAINERS
        if table in tables
    }
    for table, guid in containers.items():
        locations = " UNION ALL ".join(
            f"SELECT 1 FROM {other} WHERE {column} = OLD.{guid} AND item_id = OLD.item_id"
            for other, column in containers.items()
        )
        run_ddl(database, f"DROP TRIGGER IF EXISTS delete_fate_upgrade_from_{table}")
        run_ddl(
            database,
            f"""
            CREATE TRIGGER delete_fate_upgrade_from_{table} AFTER DELETE ON {table}
            WHEN OLD.{guid} IS NOT NULL
            BEGIN
                DELETE FROM global_fate_item_upgrades WHERE guid = OLD.{guid} AND NOT EXISTS ({locations});
            END
        """,
        )
    run_ddl(database, DELETE_UPGRADE_ON_ITEM_CHANGE)
