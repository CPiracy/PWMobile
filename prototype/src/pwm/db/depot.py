"""Persist full-stack transfers between character, account and guild storage."""

from sqlalchemy import CheckConstraint, ForeignKey, Text, UniqueConstraint, delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.guild import GuildStack
from pwm.db.inventory import BagStack, KitbagStack, StackColumns
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class DepotStack(StackColumns, Base):
    """Character storage accepts both bound and unbound items."""

    __tablename__ = "global_depot"
    __table_args__ = (UniqueConstraint("character_id", "slot"), CheckConstraint("slot >= 0"))


class DepotFlag(Base):
    """A selected category for rapid deposits."""

    __tablename__ = "global_depot_flags"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    group_id: Mapped[int] = mapped_column(CheckConstraint("group_id >= 0"), primary_key=True)


class AccountStack(Base):
    """Unbound item shared by the characters of one account."""

    __tablename__ = "global_account_storage"
    __table_args__ = (UniqueConstraint("account_id", "slot"),)

    guid: Mapped[int] = mapped_column(CheckConstraint("guid > 0"), primary_key=True)
    account_id: Mapped[str] = mapped_column(Text)
    slot: Mapped[int] = mapped_column(CheckConstraint("slot >= 0"))
    item_id: Mapped[int] = mapped_column(CheckConstraint("item_id BETWEEN 1 AND 2147483647"))
    bound: Mapped[int] = mapped_column(CheckConstraint("bound = 0"))
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity BETWEEN 1 AND 2147483647"))


DEPOT_SCHEMA = create_table(DepotStack)
DEPOT_FLAGS_SCHEMA = create_table(DepotFlag)
ACCOUNT_STORAGE_SCHEMA = create_table(AccountStack)

_OWNER = {
    BagStack: BagStack.character_id,
    KitbagStack: KitbagStack.character_id,
    DepotStack: DepotStack.character_id,
    AccountStack: AccountStack.account_id,
    GuildStack: GuildStack.guild_id,
}


def load_depot_flags(database, role_id):
    """Read the selected categories, including zero for matching existing items."""
    query = select(DepotFlag.group_id).where(DepotFlag.character_id == role_id)
    return {group for (group,) in execute(database, query)}


def set_flag(database, role_id, group, enabled):
    """Add or clear a validated category preference idempotently."""
    if enabled:
        row = insert(DepotFlag).values(character_id=role_id, group_id=group)
        execute(database, row.on_conflict_do_nothing(index_elements=[DepotFlag.character_id, DepotFlag.group_id]))
    else:
        execute(database, delete(DepotFlag).where(DepotFlag.character_id == role_id, DepotFlag.group_id == group))


def stacks(database, pack, owner):
    """Read a complete owned pack in slot order."""
    query = select(pack.slot, pack.item_id, pack.guid, pack.bound, pack.quantity)
    return execute(database, query.where(_OWNER[pack] == owner).order_by(pack.slot))


def owned_stack(database, pack, owner, guid):
    """Require the GUID to belong to the specified source."""
    query = select(pack.slot, pack.item_id, pack.bound, pack.quantity).where(_OWNER[pack] == owner, pack.guid == guid)
    return execute(database, query).fetchone()


def free_slot(database, pack, owner, capacity):
    """Choose the first free slot in this owner's pack, or None if full."""
    occupied = {slot for (slot,) in execute(database, select(pack.slot).where(_OWNER[pack] == owner))}
    return next((slot for slot in range(capacity) if slot not in occupied), None)


def store(database, pack, owner, slot, stack):
    """Keep the original stack identity even across account and guild transfers."""
    statement = insert(pack.__table__).values(
        {
            _OWNER[pack]: owner,
            pack.slot: slot,
            pack.guid: stack.guid,
            pack.item_id: stack.item_id,
            pack.bound: stack.bound,
            pack.quantity: stack.quantity,
        }
    )
    change_one(database, statement, "Could not store the transfer destination stack")


def remove(database, pack, owner, guid):
    """Fail the transfer if the original stack was not removed."""
    statement = delete(pack.__table__).where(_OWNER[pack] == owner, pack.guid == guid)
    change_one(database, statement, "Could not remove the storage transfer source stack")
