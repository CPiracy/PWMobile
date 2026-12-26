"""Persist the distinct per-character and per-equipment gem attachments."""

from sqlalchemy import CheckConstraint, ForeignKey, delete, insert, null, select, union_all
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.equipment import Equipment
from pwm.db.inventory import BagStack
from pwm.db.query import change_one, create_table, execute, named
from pwm.db.roles import Role


class ItemSocket(Base):
    """Keep the original equipment identity even when it leaves the worn slot."""

    __tablename__ = "lab_item_gem_sockets"

    guid: Mapped[int] = mapped_column(CheckConstraint("guid > 0"), primary_key=True)
    item_id: Mapped[int] = mapped_column(CheckConstraint("item_id > 0"))
    gem_item_id: Mapped[int] = mapped_column(CheckConstraint("gem_item_id > 0"))
    gem_guid: Mapped[int] = mapped_column(CheckConstraint("gem_guid > 0"))


class RoleSocket(Base):
    """Retain the role's chosen gem across equipment replacements."""

    __tablename__ = "lab_role_gem_slots"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    gem_item_id: Mapped[int] = mapped_column(CheckConstraint("gem_item_id > 0"))
    gem_guid: Mapped[int] = mapped_column(CheckConstraint("gem_guid > 0"))


SCHEMA = create_table(ItemSocket)
ROLE_SCHEMA = create_table(RoleSocket)


def role_gem(database, role_id):
    """Return a configured gem item ID or None for an empty slot."""
    query = select(RoleSocket.gem_item_id).where(RoleSocket.character_id == role_id)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def _worn(role_id, item_id, slot):
    """Only allow bound equipment worn in the expected slot."""
    return select(Equipment.guid).where(
        Equipment.character_id == role_id, Equipment.item_id == item_id, Equipment.slot == slot, Equipment.bound == 1
    )


def worn_item_guid(database, role_id, item_id, slot):
    """Return the instance GUID of a bound item currently worn in a given slot.

    Args:
        database: Transaction containing current equipment.
        role_id: Equipment owner.
        item_id: Configured equipment template.
        slot: Required equipment position.

    Returns:
        The worn instance GUID or None when the role does not wear the item.
    """
    return execute(database, _worn(role_id, item_id, slot)).scalar_one_or_none()


def attach_to_role(database, role_id, gem_id, gem_guid):
    """Require one durable role attachment in the caller's write transaction."""
    row = insert(RoleSocket).values(character_id=role_id, gem_item_id=gem_id, gem_guid=gem_guid)
    change_one(database, row, "Could not save the role gem slot")


def detach_from_role(database, role_id, gem_id):
    """Require the caller's observed gem to be removed inside its transaction.

    Args:
        database: Transaction holding the slot and the returned material.
        role_id: Owner of the role slot.
        gem_id: Installed gem returned to the backpack.

    Raises:
        IntegrityError: The expected slot was not removed.
    """
    row = delete(RoleSocket).where(RoleSocket.character_id == role_id, RoleSocket.gem_item_id == gem_id)
    change_one(database, row, "Could not clear the role gem slot")


def target(database, role_id, guid, item_id):
    """Distinguish a missing item from one currently in the backpack."""
    rows = union_all(
        *(
            select(slot.label("equipped_slot")).where(
                pack.character_id == role_id,
                pack.guid == guid,
                pack.item_id == item_id,
                pack.bound == 1,
                pack.quantity == 1,
            )
            for pack, slot in ((Equipment, Equipment.slot), (BagStack, null()))
        )
    )
    return named(database, rows).fetchone()


def item_gem(database, guid, item_id):
    """Find a saved socket on exactly this equipment instance."""
    row = select(ItemSocket.gem_item_id, ItemSocket.gem_guid).where(
        ItemSocket.guid == guid, ItemSocket.item_id == item_id
    )
    return named(database, row).fetchone()


def attach_to_item(database, guid, item_id, gem_id, gem_guid):
    """Save a new gem without replacing a previous attachment."""
    row = insert(ItemSocket).values(guid=guid, item_id=item_id, gem_item_id=gem_id, gem_guid=gem_guid)
    change_one(database, row, "Could not save gem socket")


def has_worn_gem(database, role_id, rule, slot):
    """Apply the role or item key to the same equipment eligibility check."""
    worn = _worn(role_id, rule.item_id, slot)
    if rule.native_role_slot:
        query = worn.join(RoleSocket, RoleSocket.character_id == Equipment.character_id).where(
            RoleSocket.gem_item_id == rule.gem_id
        )
    else:
        query = worn.join(
            ItemSocket, (ItemSocket.guid == Equipment.guid) & (ItemSocket.item_id == Equipment.item_id)
        ).where(ItemSocket.gem_item_id == rule.gem_id)
    return execute(database, query).fetchone() is not None
