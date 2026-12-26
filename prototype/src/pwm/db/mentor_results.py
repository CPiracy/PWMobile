"""Store durable game results and the exact mentor enrollments they can satisfy."""

from sqlalchemy import BigInteger, ForeignKey, Text, UniqueConstraint, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.mentoring import TaskOffer
from pwm.db.missions import DailyAttempt
from pwm.db.query import change_one, execute, named, upsert
from pwm.db.roles import Role


class EarnedResult(Base):
    """One source outcome survives retries and restarts for each character."""

    __tablename__ = "global_mentor_game_results"
    __table_args__ = (UniqueConstraint("character_id", "kind", "result_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    result_key: Mapped[int] = mapped_column(BigInteger)
    earned_day: Mapped[int]
    guild_id: Mapped[int | None]
    guild_membership: Mapped[str | None] = mapped_column(Text)


class Attempt(Base):
    """Bind the result objective to one ordinary quest and mentor enrollment."""

    __tablename__ = "global_mentor_result_attempts"

    offer_id: Mapped[int] = mapped_column(ForeignKey(TaskOffer.id, ondelete="CASCADE"), primary_key=True)
    accepted_day: Mapped[int]
    guild_membership: Mapped[str | None] = mapped_column(Text)


def open_attempt(database, offer, membership):
    """Tie an unpaid daily quest to the exact enrolled offer.

    Args:
        database: Transaction accepting the quest and enrollment together.
        offer: Enrolled role-specific mentor proposal.
        membership: Accepted guild membership token when needed, otherwise None.

    Raises:
        IntegrityError: The acceptance or recorded enrollment could not be found.
    """
    day = execute(
        database,
        select(DailyAttempt.accepted_day).where(
            DailyAttempt.character_id == offer.apprentice_id,
            DailyAttempt.mission_id == offer.mission_id,
            DailyAttempt.paid_day.is_(None),
        ),
    ).scalar_one()
    change_one(
        database,
        insert(Attempt).values(offer_id=offer.id, accepted_day=day, guild_membership=membership),
        "Could not record the mentor result enrollment",
    )


def current_attempt(database, role_id, mission_id):
    """Read the unfinished result objective belonging to the current enrollment.

    Args:
        database: Transaction crediting or settling the objective.
        role_id: Apprentice receiving the active objective.
        mission_id: Authored result objective.

    Returns:
        The enrollment's admission record or None.
    """
    query = (
        select(Attempt.__table__)
        .join(TaskOffer, TaskOffer.id == Attempt.offer_id)
        .where(
            TaskOffer.apprentice_id == role_id,
            TaskOffer.mission_id == mission_id,
            TaskOffer.status == "enrolled",
        )
    )
    return named(database, query).one_or_none()


def save_result(database, role_id, kind, key, day, membership=None):
    """Persist one source action before applying it to any open objective.

    Args:
        database: Transaction in which the source result is committed.
        role_id: Owner of the actual result.
        kind: Configured category of result.
        key: Source's stable persisted result ID.
        day: Calendar day of the source completion.
        membership: Current guild record when the source needs it.

    Returns:
        The inserted result ID, or None when already delivered.
    """
    row = upsert(database, EarnedResult).values(
        character_id=role_id,
        kind=kind,
        result_key=key,
        earned_day=day,
        guild_id=membership["id"] if membership else None,
        guild_membership=membership["membership_id"] if membership else None,
    )
    return execute(
        database,
        row.on_conflict_do_nothing(
            index_elements=[EarnedResult.character_id, EarnedResult.kind, EarnedResult.result_key]
        ).returning(EarnedResult.id),
    ).scalar_one_or_none()
