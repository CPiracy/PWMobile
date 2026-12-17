"""Persist one-time and dated attendance awards in the world transaction."""

from sqlalchemy import CheckConstraint, ForeignKey, func, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute, run_ddl, table_columns
from pwm.db.roles import Role


class FirstSignIn(Base):
    """The original single reward, independent of any dated calendar."""

    __tablename__ = "global_first_daily_sign_in"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)


class CalendarClaim(Base):
    """Preserve both the reward date and the actual date of a late claim."""

    __tablename__ = "global_daily_sign_in_claims"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    starts_at: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[int] = mapped_column(primary_key=True)
    claimed_on_day: Mapped[int | None] = mapped_column(CheckConstraint("claimed_on_day >= day"))


DAILY_SIGN_IN_SCHEMA = create_table(FirstSignIn)
CALENDAR_SCHEMA = create_table(CalendarClaim)


def initialize(database, starts_at):
    """Upgrade prior marks in place without inventing a late claim date."""
    if starts_at is None:
        run_ddl(database, DAILY_SIGN_IN_SCHEMA)
        return
    run_ddl(database, CALENDAR_SCHEMA)
    columns = table_columns(database, CalendarClaim.__tablename__)
    if "claimed_on_day" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE global_daily_sign_in_claims ADD COLUMN claimed_on_day INTEGER CHECK (claimed_on_day >= day)
        """,
        )


def claims(database, role_id, starts_at):
    """Map each granted day to the date of the claim, including old on-time marks."""
    if starts_at is None:
        row = select(FirstSignIn.character_id).where(FirstSignIn.character_id == role_id)
        return {1: 1} if execute(database, row).fetchone() is not None else {}
    rows = select(CalendarClaim.day, func.coalesce(CalendarClaim.claimed_on_day, CalendarClaim.day)).where(
        CalendarClaim.character_id == role_id, CalendarClaim.starts_at == starts_at
    )
    return {day: claimed for day, claimed in execute(database, rows)}


def mark_claimed(database, role_id, starts_at, day, claimed_on):
    """Require one receipt for each completed reward."""
    if starts_at is None:
        row = insert(FirstSignIn).values(character_id=role_id)
    else:
        row = insert(CalendarClaim).values(
            character_id=role_id, starts_at=starts_at, day=day, claimed_on_day=claimed_on
        )
    change_one(database, row, "Daily sign-in claim marker was not inserted")
