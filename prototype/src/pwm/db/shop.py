"""Persist time-limited NPC purchases and per-role buyback slots."""

from dataclasses import dataclass

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, bindparam, delete, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.query import change_one, create_table, execute, execute_many
from pwm.db.roles import Role

BUYBACK_CAPACITY = 8


class Buyback(Base):
    """Original stack, owned by the seller until repurchase, eviction or logout."""

    __tablename__ = "global_shop_buyback"
    __table_args__ = (
        UniqueConstraint("character_id", "slot"),
        CheckConstraint(f"slot BETWEEN 0 AND {BUYBACK_CAPACITY - 1}"),
    )

    sale_id: Mapped[int] = mapped_column(primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    slot: Mapped[int]
    guid: Mapped[int] = mapped_column(unique=True)
    item_id: Mapped[int]
    bound: Mapped[int]
    quantity: Mapped[int]


class PeriodCount:
    """Number of bundles purchased in the world day or week containing the order."""

    shop_id: Mapped[int] = mapped_column(primary_key=True)
    offer_index: Mapped[int] = mapped_column(primary_key=True)
    utc_day: Mapped[int] = mapped_column(primary_key=True)
    purchased: Mapped[int] = mapped_column(CheckConstraint("purchased > 0"))


class RolePurchase(PeriodCount, Base):
    """Offer counter local to a single character."""

    __tablename__ = "global_shop_daily_purchases"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)


class AccountPurchase(PeriodCount, Base):
    """Offer counter shared by all characters on the account."""

    __tablename__ = "global_shop_account_daily_purchases"

    account_id: Mapped[str] = mapped_column(primary_key=True)


BUYBACK_SCHEMA = create_table(Buyback)
DAILY_PURCHASE_SCHEMA = create_table(RolePurchase)
ACCOUNT_DAILY_PURCHASE_SCHEMA = create_table(AccountPurchase)


@dataclass(frozen=True)
class Counter:
    """Use one key for the availability check and the final quota update."""

    owner: int | str
    shop_id: int
    offer_index: int
    day: int
    account: bool

    @property
    def model(self):
        """Select the counter mapping for the purchase limit.

        Returns:
            Account or character purchase model.
        """
        return AccountPurchase if self.account else RolePurchase

    @property
    def key(self):
        """Build the composite key used for the daily purchase count.

        Returns:
            Owner, shop, offer and UTC day under the mapped column names.
        """
        return {
            "account_id" if self.account else "character_id": self.owner,
            "shop_id": self.shop_id,
            "offer_index": self.offer_index,
            "utc_day": self.day,
        }

    def current(self, database):
        """Read the selected scope without creating a row for a refused purchase."""
        query = select(self.model.purchased).filter_by(**self.key)
        row = execute(database, query).fetchone()
        return row[0] if row is not None else 0

    def save(self, database, purchased):
        """Store the updated count after the items and wallet were saved."""
        row = insert(self.model).values(**self.key, purchased=purchased)
        query = row.on_conflict_do_update(index_elements=list(self.key), set_={"purchased": row.excluded.purchased})
        change_one(database, query, "Could not save the shop purchase count")


def history(database, role_id):
    """Read the oldest sale first, regardless of the remaining slot numbers."""
    query = (
        select(Buyback.slot, Buyback.item_id, Buyback.guid, Buyback.bound, Buyback.quantity)
        .where(Buyback.character_id == role_id)
        .order_by(Buyback.sale_id)
    )
    return execute(database, query)


def sold_stack(database, role_id, guid):
    """Find a repurchasable stack only in this character's history."""
    query = select(Buyback.slot, Buyback.item_id, Buyback.bound, Buyback.quantity).where(
        Buyback.character_id == role_id, Buyback.guid == guid
    )
    return execute(database, query).fetchone()


def remove_sale(database, role_id, guid):
    """Remove the evicted or repurchased entry exactly once."""
    query = delete(Buyback).where(Buyback.character_id == role_id, Buyback.guid == guid)
    change_one(database, query, "Could not remove the buyback entry")


def clear_buyback(database, role_id):
    """Discard a character's history when starting a new play session."""
    execute(database, delete(Buyback).where(Buyback.character_id == role_id))


def record_sale(database, role_id, moves, stack):
    """Shift occupied slots in collision-free order and append the new sale."""
    sale = Buyback.__table__
    query = (
        update(sale)
        .where(sale.c.character_id == role_id, sale.c.slot == bindparam("source"))
        .values(slot=bindparam("target"))
    )
    shifts = [{"source": source, "target": target} for source, target in moves]
    if execute_many(database, query, shifts) != len(shifts):
        raise IntegrityError("Could not compact the buyback history")
    row = insert(Buyback).values(
        character_id=role_id,
        slot=BUYBACK_CAPACITY - 1,
        guid=stack.guid,
        item_id=stack.item_id,
        bound=stack.bound,
        quantity=stack.quantity,
    )
    change_one(database, row, "Could not record the sold item")
