"""Persist equipped items and the independent contents of each equipped sack."""

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, delete, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db import fate, inventory
from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.query import change_one, create_table, execute, table_exists

MAX_EQUIPMENT_SLOT = 24


class Equipment(inventory.StackColumns, Base):
    """Single items mapped to valid equipment slots for a character."""

    __tablename__ = "global_equipment"
    __table_args__ = (
        UniqueConstraint("character_id", "slot"),
        CheckConstraint(f"slot BETWEEN 0 AND {MAX_EQUIPMENT_SLOT}"),
        CheckConstraint("quantity = 1"),
    )


class ContainerStack(Base):
    """The container's original GUID owns the stack while it is equipped."""

    __tablename__ = "global_equipped_container"
    __table_args__ = (UniqueConstraint("container_guid", "slot"),)

    guid: Mapped[int] = mapped_column(CheckConstraint("guid > 0"), primary_key=True)
    container_guid: Mapped[int] = mapped_column(ForeignKey(Equipment.guid, ondelete="CASCADE"))
    slot: Mapped[int] = mapped_column(CheckConstraint("slot >= 0"))
    item_id: Mapped[int] = mapped_column(CheckConstraint("item_id BETWEEN 1 AND 2147483647"))
    bound: Mapped[int] = mapped_column(CheckConstraint("bound IN (0, 1)"))
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity BETWEEN 1 AND 2147483647"))


EQUIPMENT_SCHEMA = create_table(Equipment)
EQUIPPED_CONTAINER_SCHEMA = create_table(ContainerStack)


def equipped(database, role_id):
    """Read all equipped items in client slot order."""
    query = select(Equipment.slot, Equipment.item_id, Equipment.guid, Equipment.bound, Equipment.quantity)
    return execute(database, query.where(Equipment.character_id == role_id).order_by(Equipment.slot))


def equipped_stack(database, role_id, guid):
    """Load a single owned equipment instance."""
    query = select(Equipment.slot, Equipment.item_id, Equipment.bound, Equipment.quantity)
    return execute(database, query.where(Equipment.character_id == role_id, Equipment.guid == guid)).fetchone()


def contents(database, container_guid):
    """Return stacks held by the specific equipped sack."""
    query = select(
        ContainerStack.slot, ContainerStack.item_id, ContainerStack.guid, ContainerStack.bound, ContainerStack.quantity
    )
    return execute(database, query.where(ContainerStack.container_guid == container_guid).order_by(ContainerStack.slot))


def contains_items(database, guid):
    """Keep nonempty sacks attached to their character."""
    query = select(ContainerStack.guid).where(ContainerStack.container_guid == guid).limit(1)
    return execute(database, query).fetchone() is not None


def _return_to_bag(database, role_id, slot, stack):
    """Restore equipped gear to a bag slot without replacing its GUID.

    Args:
        database: Transaction owned by the calling operation.
        role_id: ID of the affected character.
        slot: Destination slot in the character's bag.
        stack: Equipped item stack with its original identity and binding.
    """
    inventory.insert_stack(database, role_id, slot, stack.item_id, stack.bound, stack.quantity, guid=stack.guid)


def move_contents(database, role_id, container_guid, slot, stack, *, deposit):
    """Move one whole stack across the container boundary, keeping its identity."""
    if deposit:
        query = insert(ContainerStack).values(
            guid=stack.guid,
            container_guid=container_guid,
            slot=slot,
            item_id=stack.item_id,
            bound=stack.bound,
            quantity=stack.quantity,
        )
        change_one(database, query, "Could not deposit the container stack")
        inventory.set_quantity(database, role_id, stack.guid, 0)
    else:
        _return_to_bag(database, role_id, slot, stack)
        query = delete(ContainerStack).where(
            ContainerStack.container_guid == container_guid, ContainerStack.guid == stack.guid
        )
        change_one(database, query, "Could not withdraw the container stack")


def _remove_equipment(database, role_id, guid):
    """Delete the equipped row only for its owner.

    Args:
        database: Transaction owned by the calling operation.
        role_id: ID of the affected character.
        guid: Unique identifier of the item instance.

    Raises:
        pwm.db.errors.IntegrityError: The requested equipment was not removed exactly once.
    """
    query = delete(Equipment).where(Equipment.character_id == role_id, Equipment.guid == guid)
    change_one(database, query, "Could not remove the equipped item")


def equip_stack(database, role_id, source_slot, destination_slot, stack, replaced):
    """Use the freed backpack slot for the previously equipped item.

    A swap must erase both occupied slots before inserting their new stacks,
    so retain the participants' recorded ranks within the same transaction.
    """
    upgraded = ()
    if replaced is not None:
        if table_exists(database, fate.Upgrade):
            upgraded = tuple(guid for guid in (stack.guid, replaced.guid) if fate.has_upgrade(database, guid))
        inventory.set_quantity(database, role_id, stack.guid, 0)
        _remove_equipment(database, role_id, replaced.guid)
        _return_to_bag(database, role_id, source_slot, replaced)
    query = insert(Equipment).values(
        guid=stack.guid,
        character_id=role_id,
        slot=destination_slot,
        item_id=stack.item_id,
        bound=stack.bound,
        quantity=stack.quantity,
    )
    change_one(database, query, "Could not store the equipment transfer destination item")
    if replaced is None:
        inventory.set_quantity(database, role_id, stack.guid, 0)
    for guid in upgraded:
        if not fate.has_upgrade(database, guid) and not fate.add_upgrade(database, guid):
            raise IntegrityError("Could not restore Fate rank during equipment swap")


def unequip_stack(database, role_id, destination_slot, stack):
    """Return one equipped item to its selected free slot."""
    _return_to_bag(database, role_id, destination_slot, stack)
    _remove_equipment(database, role_id, stack.guid)
