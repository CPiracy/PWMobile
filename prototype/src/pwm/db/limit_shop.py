"""Persist time-limited catalog purchases on the inventory transaction."""

from sqlalchemy import CheckConstraint, ForeignKey, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class DailyPurchase(Base):
    """Keep the current quota and its world day for each role and offer."""

    __tablename__ = "global_limit_shop_purchases"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    goods_index: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[int]
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity > 0"))


PURCHASE_SCHEMA = create_table(DailyPurchase)


def daily_counts(database, role_id, day, *, index=None):
    """Read one purchase counter or all counters visible on the selected world day."""
    row = DailyPurchase
    query = select(row.goods_index, row.quantity).where(row.character_id == role_id, row.day == day)
    if index is not None:
        query = query.where(row.goods_index == index)
    return dict(execute(database, query).fetchall())


def save_daily_count(database, role_id, index, day, quantity):
    """Replace the previous day's counter only after an eligible purchase."""
    row = insert(DailyPurchase).values(character_id=role_id, goods_index=index, day=day, quantity=quantity)
    statement = row.on_conflict_do_update(
        index_elements=[DailyPurchase.character_id, DailyPurchase.goods_index], set_={"day": day, "quantity": quantity}
    )
    change_one(database, statement, "Could not save the ordinary limited shop quota")
