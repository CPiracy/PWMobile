"""Persist the daily allowance for each reward exchange offer."""

from sqlalchemy import CheckConstraint, ForeignKey, column, literal, select, table
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, drop_table, execute, rename_table, run_ddl, table_columns
from pwm.db.roles import Role
from pwm.db.transaction import savepoint


class ExchangeCount(Base):
    """Count purchases independently per role, offer and world day."""

    __tablename__ = "global_exchange_counts"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    day: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int] = mapped_column(primary_key=True)
    purchased: Mapped[int] = mapped_column(CheckConstraint("purchased > 0"))


EXCHANGE_SCHEMA = create_table(ExchangeCount)


def initialize(database, hero_offer):
    """Assign pre-existing purchases to the Hero offer when upgrading old worlds.

    Args:
        database: Current write session or offline SQLite connection.
        hero_offer: Offer identifier assigned to all pre-existing purchases.
    """
    run_ddl(database, EXCHANGE_SCHEMA)
    if "offer_id" in table_columns(database, "global_exchange_counts"):
        return
    with savepoint(database):
        rename_table(database, ExchangeCount, "global_hero_counts")
        run_ddl(database, EXCHANGE_SCHEMA)
        old = table("global_hero_counts", column("character_id"), column("day"), column("purchased")).c
        query = select(old.character_id, old.day, literal(hero_offer), old.purchased)
        execute(
            database,
            insert(ExchangeCount.__table__).from_select(["character_id", "day", "offer_id", "purchased"], query),
        )
        drop_table(database, "global_hero_counts")


def purchased(database, role_id, day, offer_id):
    """Read the consumed allowance for exactly one offer."""
    row = ExchangeCount
    query = select(row.purchased).where(row.character_id == role_id, row.day == day, row.offer_id == offer_id)
    result = execute(database, query).fetchone()
    return result[0] if result else 0


def save_count(database, role_id, day, offer_id, quantity):
    """Write a required counter in the transaction containing the delivery and debit."""
    row = insert(ExchangeCount).values(character_id=role_id, day=day, offer_id=offer_id, purchased=quantity)
    statement = row.on_conflict_do_update(
        index_elements=[ExchangeCount.character_id, ExchangeCount.day, ExchangeCount.offer_id],
        set_={"purchased": quantity},
    )
    change_one(database, statement, "Could not save the daily exchange count")
