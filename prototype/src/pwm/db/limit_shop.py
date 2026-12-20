"""Persist time-limited catalog purchases on the inventory transaction."""

import json

from sqlalchemy import CheckConstraint, ForeignKey, func, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute, upsert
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
    """Read counters for today's offers and block counters saved on a later day.

    Args:
        database: Connection holding the current quota and purchase transaction.
        role_id: Character whose offers are requested.
        day: Current world day.
        index: Optional offer index restricting the query.

    Returns:
        Counts by offer index, with None for counters from a later world day.
    """
    row = DailyPurchase
    query = select(row.goods_index, row.day, row.quantity).where(row.character_id == role_id, row.day >= day)
    if index is not None:
        query = query.where(row.goods_index == index)
    return {index: quantity if saved_day == day else None for index, saved_day, quantity in execute(database, query)}


def save_daily_count(database, role_id, index, day, quantity):
    """Replace the previous day's counter only after an eligible purchase."""
    row = upsert(database, DailyPurchase).values(character_id=role_id, goods_index=index, day=day, quantity=quantity)
    statement = row.on_conflict_do_update(
        index_elements=[DailyPurchase.character_id, DailyPurchase.goods_index],
        set_={"day": day, "quantity": quantity},
        where=DailyPurchase.day <= row.excluded.day,
    )
    change_one(database, statement, "Could not save the ordinary limited shop quota")


class CommonPurchase(Base):
    """Count cumulative purchases when the shop does not reset."""

    __tablename__ = "global_common_limit_purchases"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    goods_index: Mapped[int] = mapped_column(primary_key=True)
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity > 0"))


class WeeklyPurchase(Base):
    """Retain a separate purchase counter per world week."""

    __tablename__ = "global_common_limit_weekly_purchases"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    goods_index: Mapped[int] = mapped_column(primary_key=True)
    week_start: Mapped[int] = mapped_column(primary_key=True)
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity > 0"))


COMMON_PURCHASE_SCHEMA = create_table(CommonPurchase)
WEEKLY_PURCHASE_SCHEMA = create_table(WeeklyPurchase)


def common_counts(database, role_id, indices, week_start):
    """Read cumulative or weekly counts for a shop page or one selected offer."""
    row = CommonPurchase if week_start is None else WeeklyPurchase
    page = func.json_each(json.dumps(list(indices))).table_valued("value")
    query = select(row.goods_index, row.quantity).where(
        row.character_id == role_id, row.goods_index.in_(select(page.c.value))
    )
    if week_start is not None:
        query = query.where(row.week_start == week_start)
    return dict(execute(database, query).fetchall())


def save_common_count(database, role_id, index, week_start, quantity):
    """Persist the counter in the same scope as the earlier purchase eligibility check."""
    model = CommonPurchase if week_start is None else WeeklyPurchase
    row = upsert(database, model).values(character_id=role_id, goods_index=index, quantity=quantity)
    if week_start is not None:
        row = row.values(week_start=week_start)
    statement = row.on_conflict_do_update(index_elements=list(model.__table__.primary_key), set_={"quantity": quantity})
    change_one(database, statement, "Could not save the limited shop quota")
