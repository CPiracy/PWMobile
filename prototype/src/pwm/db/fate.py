"""Persist equipped Fate items, their upgrades and deployed companions."""

from sqlite3 import IntegrityError

from sqlalchemy import CheckConstraint, ForeignKey, Text, UniqueConstraint, delete, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.inventory import BagStack
from pwm.db.query import change_one, create_table, execute, run_ddl, table_names
from pwm.db.roles import Role


class Preset(Base):
    """The currently selected configuration of one role."""

    __tablename__ = "global_fate_presets"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    preset_id: Mapped[int] = mapped_column(CheckConstraint("preset_id BETWEEN 0 AND 2"))


class Slot(Base):
    """Each owned item may occupy only one slot per preset."""

    __tablename__ = "global_fate_preset_slots"
    __table_args__ = (UniqueConstraint("character_id", "preset_id", "guid"),)

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    preset_id: Mapped[int] = mapped_column(CheckConstraint("preset_id BETWEEN 0 AND 2"), primary_key=True)
    slot_id: Mapped[int] = mapped_column(CheckConstraint("slot_id >= 0"), primary_key=True)
    guid: Mapped[int]


class Upgrade(Base):
    """An upgrade follows one stable item identity across storage transfers."""

    __tablename__ = "global_fate_item_upgrades"

    guid: Mapped[int] = mapped_column(CheckConstraint("guid BETWEEN 1 AND 9223372036854775807"), primary_key=True)
    rank: Mapped[int] = mapped_column(CheckConstraint("rank = 1"))


class Companion(Base):
    """Each deployed companion occupies a single position within its role."""

    __tablename__ = "global_fate_companions"
    __table_args__ = (UniqueConstraint("character_id", "guid"),)

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(CheckConstraint("position BETWEEN 1 AND 3"), primary_key=True)
    guid: Mapped[str] = mapped_column(Text)


SCHEMA = create_table(Preset)
SLOT_SCHEMA = create_table(Slot)
UPGRADE_SCHEMA = create_table(Upgrade)
DEPLOYMENT_SCHEMA = create_table(Companion)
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


def create_slot_schema(database):
    """Create preset item slots and remove references to lost backpack items.

    Args:
        database: World database in the caller's schema transaction.
    """
    run_ddl(database, SLOT_SCHEMA)
    run_ddl(database, DELETE_SLOT_ON_ITEM_DELETE)
    run_ddl(database, DELETE_SLOT_ON_ITEM_CHANGE)


def create_upgrade_schema(database):
    """Remove a rank only when its item leaves the last enabled container.

    Transfers insert the destination before deleting the source. Refresh the
    triggers on startup because a later profile can enable additional stores.

    Args:
        database: World database in the caller's schema transaction.
    """
    run_ddl(database, UPGRADE_SCHEMA)
    run_ddl(database, "DROP TRIGGER IF EXISTS delete_fate_item_upgrade_on_item_delete")
    tables = table_names(database)
    containers = [table for table in ITEM_CONTAINERS if table in tables]
    locations = " UNION ALL ".join(
        f"SELECT 1 FROM {table} WHERE guid = OLD.guid AND item_id = OLD.item_id" for table in containers
    )
    for table in containers:
        run_ddl(database, f"DROP TRIGGER IF EXISTS delete_fate_upgrade_from_{table}")
        run_ddl(
            database,
            f"""
            CREATE TRIGGER delete_fate_upgrade_from_{table} AFTER DELETE ON {table}
            BEGIN
                DELETE FROM global_fate_item_upgrades WHERE guid = OLD.guid AND NOT EXISTS ({locations});
            END
        """,
        )
    run_ddl(database, DELETE_UPGRADE_ON_ITEM_CHANGE)


def select_preset(database, role_id, preset):
    """Update a changed index only and return the persisted value for the client."""
    if preset is not None:
        row = insert(Preset).values(character_id=role_id, preset_id=preset)
        statement = row.on_conflict_do_update(
            index_elements=[Preset.character_id],
            set_={"preset_id": row.excluded.preset_id},
            where=Preset.preset_id != row.excluded.preset_id,
        )
        execute(database, statement)
    return active_preset(database, role_id) or 0


def active_preset(database, role_id):
    """Read the selected index, defaulting to zero only when the role exists."""
    query = (
        select(func.coalesce(Preset.preset_id, 0))
        .select_from(Role)
        .outerjoin(Preset)
        .where(Role.character_id == role_id)
    )
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def equipped(database, role_id, preset):
    """Return only single items still present in the preset owner's backpack."""
    query = (
        select(Slot.slot_id, Slot.guid, BagStack.item_id)
        .join(BagStack, (BagStack.guid == Slot.guid) & (BagStack.character_id == Slot.character_id))
        .where(Slot.character_id == role_id, Slot.preset_id == preset, BagStack.quantity == 1)
    )
    return execute(database, query)


def clear_slot(database, role_id, preset, slot):
    """Distinguish a missing slot from an ignored delete."""
    key = (Slot.character_id == role_id, Slot.preset_id == preset, Slot.slot_id == slot)
    if execute(database, delete(Slot).where(*key)).rowcount == 1:
        return True
    if execute(database, select(Slot.guid).where(*key)).fetchone():
        raise IntegrityError("Could not clear Fate slot")
    return False


def single_item(database, role_id, guid):
    """Read the item type only for a unit stack owned by the role."""
    query = select(BagStack.item_id).where(
        BagStack.guid == guid, BagStack.character_id == role_id, BagStack.quantity == 1
    )
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def set_slot(database, role_id, preset, slot, guid):
    """Assign the item if another slot in this preset does not already use it."""
    duplicate = select(Slot.slot_id).where(
        Slot.character_id == role_id, Slot.preset_id == preset, Slot.guid == guid, Slot.slot_id != slot
    )
    if execute(database, duplicate).fetchone() is not None:
        return False
    row = insert(Slot).values(character_id=role_id, preset_id=preset, slot_id=slot, guid=guid)
    statement = row.on_conflict_do_update(
        index_elements=[Slot.character_id, Slot.preset_id, Slot.slot_id], set_={"guid": row.excluded.guid}
    )
    change_one(database, statement, "Could not save Fate slot")
    return True


def has_upgrade(database, guid, *, in_bag=False):
    """Check a recorded upgrade, optionally requiring the item in the bag now."""
    query = select(Upgrade.guid).where(Upgrade.guid == guid)
    if in_bag:
        query = query.join(BagStack, BagStack.guid == Upgrade.guid).where(BagStack.quantity == 1)
    return execute(database, query).fetchone() is not None


def add_upgrade(database, guid):
    """Report a skipped upgrade so the caller can refund its materials."""
    return execute(database, insert(Upgrade).values(guid=guid, rank=1)).rowcount == 1


def remove_companion(database, role_id, position):
    """Clear a deployment if one exists at this position."""
    query = delete(Companion).where(Companion.character_id == role_id, Companion.position == position)
    execute(database, query)


def deploy(database, role_id, position, guid):
    """Prevent a single companion from occupying multiple positions."""
    duplicate = select(Companion.position).where(
        Companion.character_id == role_id, Companion.guid == str(guid), Companion.position != position
    )
    if execute(database, duplicate).fetchone():
        return False
    row = insert(Companion).values(character_id=role_id, position=position, guid=str(guid))
    statement = row.on_conflict_do_update(
        index_elements=[Companion.character_id, Companion.position], set_={"guid": row.excluded.guid}
    )
    change_one(database, statement, "Could not deploy Fate companion")
    return True


def deployments(database, role_id):
    """Read the character's deployed companion positions."""
    return execute(database, select(Companion.position, Companion.guid).where(Companion.character_id == role_id))


def all_slots(database, role_id):
    """Read item identities for every preset of one character."""
    return execute(database, select(Slot.preset_id, Slot.slot_id, Slot.guid).where(Slot.character_id == role_id))


def occupied_slots(database, role_id, preset):
    """Map the current positions, including any stale entries awaiting validation."""
    query = select(Slot.slot_id, Slot.guid).where(Slot.character_id == role_id, Slot.preset_id == preset)
    return dict(execute(database, query).fetchall())
