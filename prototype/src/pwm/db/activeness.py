"""Store per-day progress and individually claimed activity milestones."""

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Progress(Base):
    """Daily objective count and the original milestone claim bit."""

    __tablename__ = "global_activeness"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    day: Mapped[int] = mapped_column(primary_key=True)
    defeats: Mapped[int] = mapped_column(CheckConstraint("defeats >= 0"))
    claimed: Mapped[int] = mapped_column(CheckConstraint("claimed IN (0, 1)"))


class ExtraClaim(Base):
    """Independent reward receipt tied to an existing daily row."""

    __tablename__ = "global_activeness_extra_claims"
    __table_args__ = (
        ForeignKeyConstraint(["character_id", "day"], [Progress.character_id, Progress.day], ondelete="CASCADE"),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(CheckConstraint("claim_id BETWEEN 0 AND 2147483647"), primary_key=True)


ACTIVENESS_SCHEMA = create_table(Progress)
ADDITIONAL_ACTIVENESS_CLAIMS_SCHEMA = create_table(ExtraClaim)


def daily_progress(database, role_id, day):
    """Read the objective count and first milestone flag for a world day."""
    query = select(Progress.defeats, Progress.claimed).filter_by(character_id=role_id, day=day)
    return execute(database, query).fetchone()


def extra_claims(database, role_id, day):
    """Read extra receipt IDs independently of their current bit positions."""
    query = select(ExtraClaim.claim_id).filter_by(character_id=role_id, day=day)
    return [claim_id for (claim_id,) in execute(database, query)]


def increment(database, role_id, day):
    """Record a completed objective without disturbing the claim flags."""
    row = insert(Progress).values(character_id=role_id, day=day, defeats=1, claimed=0)
    statement = row.on_conflict_do_update(
        index_elements=[Progress.character_id, Progress.day], set_={"defeats": Progress.defeats + 1}
    )
    change_one(database, statement, "Activeness objective did not update its progress row")


def claim(database, role_id, day, extra_id=None):
    """Save exactly one primary or additional receipt alongside the granted items."""
    if extra_id is None:
        statement = (
            update(Progress.__table__)
            .where(Progress.character_id == role_id, Progress.day == day, Progress.claimed == 0)
            .values(claimed=1)
        )
    else:
        statement = insert(ExtraClaim).values(character_id=role_id, day=day, claim_id=extra_id)
    change_one(database, statement, "Activeness milestone claim did not update its progress row")
