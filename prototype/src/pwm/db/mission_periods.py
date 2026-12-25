"""Persist daily mission-family attempts and their completed steps."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    insert,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_index, create_table, execute, run_ddl, upsert
from pwm.db.roles import Role


class Attempt(Base):
    """One attempt identified by its character, family, and start day."""

    __tablename__ = "global_mission_periods"
    __table_args__ = (
        CheckConstraint("family_id > 0 AND root_mission_id > 0"),
        CheckConstraint(
            "(next_mission_id IS NULL AND token_guid IS NULL) OR "
            "(next_mission_id IS NOT NULL AND token_guid IS NOT NULL AND next_mission_id > 0 AND token_guid > 0)"
        ),
    )

    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    family_id: Mapped[int] = mapped_column(primary_key=True)
    start_day: Mapped[str] = mapped_column(Text, primary_key=True)
    root_mission_id: Mapped[int]
    next_mission_id: Mapped[int | None]
    token_guid: Mapped[int | None]


class CompletedStep(Base):
    """Remember every completed mission and its consumed token within an attempt."""

    __tablename__ = "global_mission_period_steps"
    __table_args__ = (
        ForeignKeyConstraint(
            ("role_id", "family_id", "start_day"),
            ("global_mission_periods.role_id", "global_mission_periods.family_id", "global_mission_periods.start_day"),
            ondelete="CASCADE",
        ),
        UniqueConstraint("role_id", "family_id", "start_day", "token_guid"),
        CheckConstraint("mission_id > 0 AND token_guid > 0"),
    )

    role_id: Mapped[int] = mapped_column(primary_key=True)
    family_id: Mapped[int] = mapped_column(primary_key=True)
    start_day: Mapped[str] = mapped_column(Text, primary_key=True)
    mission_id: Mapped[int] = mapped_column(primary_key=True)
    token_guid: Mapped[int]


@dataclass(frozen=True)
class PeriodState:
    """Immutable snapshot of the latest attempt and its next payable step."""

    role_id: int
    family_id: int
    start_day: date
    root_mission_id: int
    next_mission_id: int | None
    token_guid: int | None


OPEN_ATTEMPT = Index(
    "uq_mission_period_open",
    Attempt.role_id,
    Attempt.family_id,
    unique=True,
    sqlite_where=Attempt.next_mission_id.is_not(None),
    postgresql_where=Attempt.next_mission_id.is_not(None),
)


def initialize(database):
    """Install the daily attempt and journal tables in the current transaction.

    Args:
        database: Existing world session or offline SQLite connection.
    """
    run_ddl(database, create_table(Attempt))
    run_ddl(database, create_table(CompletedStep))
    run_ddl(database, create_index(OPEN_ATTEMPT))


def _positive(*identifiers):
    """Require positive IDs supported by SQLite's signed integer type.

    Args:
        identifiers: Identifiers to validate, excluding booleans.

    Raises:
        ValueError: Any identifier is not a positive supported integer.
    """
    if any(type(value) is not int or not 1 <= value < 2**63 for value in identifiers):
        raise ValueError("Mission period identifiers must be positive integers")


def _day(value):
    """Normalize an exact date to a sortable ISO calendar day.

    Args:
        value: Caller-selected calendar day.

    Returns:
        The ISO calendar day used by both SQLite connection types.

    Raises:
        ValueError: The value is not a date or includes a time.
    """
    if type(value) is not date:
        raise ValueError("A mission period requires a calendar date")
    return value.isoformat()


def _step_pair(mission_id, token_guid):
    """Require either one complete pending step or both completion markers.

    Args:
        mission_id: Pending mission, or None for completion.
        token_guid: Issued token, or None for completion.

    Raises:
        ValueError: The step and token are incomplete or not positive IDs.
    """
    if mission_id is None and token_guid is None:
        return
    _positive(mission_id, token_guid)


def latest(database, role_id, family_id):
    """Read the most recent attempt, including one that has finished.

    Args:
        database: Current transaction.
        role_id: Character owning the family.
        family_id: Authored statistics identifier of the daily family.

    Returns:
        Immutable period state, or None when no attempt has been started.

    Raises:
        ValueError: An identifier is invalid.
    """
    _positive(role_id, family_id)
    statement = (
        select(
            Attempt.role_id,
            Attempt.family_id,
            Attempt.start_day,
            Attempt.root_mission_id,
            Attempt.next_mission_id,
            Attempt.token_guid,
        )
        .where(Attempt.role_id == role_id, Attempt.family_id == family_id)
        .order_by(Attempt.start_day.desc())
        .limit(1)
    )
    row = execute(database, statement).fetchone()
    return PeriodState(row[0], row[1], date.fromisoformat(row[2]), row[3], row[4], row[5]) if row is not None else None


def has_paid_step(database, role_id, family_id, mission_id):
    """Check settled history across all attempts for an ordinary follow-up.

    Args:
        database: Transaction containing the character's mission history.
        role_id: Character who earned the payment.
        family_id: Rotation's persisted statistics ID.
        mission_id: Required paid mission ID.
    Returns:
        Whether this character settled the specified step in that family.
    """
    completed = select(CompletedStep.mission_id).where(
        CompletedStep.role_id == role_id, CompletedStep.family_id == family_id, CompletedStep.mission_id == mission_id
    )
    return execute(database, select(completed.exists())).scalar_one()


def begin(database, role_id, family_id, day, root_mission_id, token_guid):
    """Start at the root only on an unused day after all earlier attempts finish.

    Args:
        database: Caller-owned write transaction.
        role_id: Character starting the attempt.
        family_id: Authored statistics identifier of the family.
        day: Calendar day assigned by the caller.
        root_mission_id: First mission of the attempt.
        token_guid: Token issued for that first mission.

    Returns:
        Whether a new attempt was inserted.

    Raises:
        ValueError: An identifier or day is invalid.
    """
    _positive(role_id, family_id, root_mission_id, token_guid)
    day = _day(day)
    blocked = (
        select(Attempt.role_id)
        .where(
            Attempt.role_id == role_id,
            Attempt.family_id == family_id,
            or_(Attempt.start_day >= day, Attempt.next_mission_id.is_not(None)),
        )
        .exists()
    )
    values = (role_id, family_id, day, root_mission_id, root_mission_id, token_guid)
    columns = ("role_id", "family_id", "start_day", "root_mission_id", "next_mission_id", "token_guid")
    statement = (
        upsert(database, Attempt)
        .from_select(columns, select(*(literal(value) for value in values)).where(~blocked))
        .on_conflict_do_nothing()
    )
    return execute(database, statement).rowcount == 1


def advance(database, current, next_mission_id, token_guid):
    """Consume the exact current step and select one new unique step or finish.

    Args:
        database: Caller-owned write transaction.
        current: Earlier immutable snapshot returned by latest.
        next_mission_id: New step ID, or None when the family finishes.
        token_guid: New issued token GUID, or None when the family finishes.

    Returns:
        Whether the current step was advanced and journaled.

    Raises:
        ValueError: An identifier, day, or step pair is invalid.
        IntegrityError: A mandatory completion journal write was skipped.
    """
    if not isinstance(current, PeriodState):
        raise ValueError("A mission period transition requires a current snapshot")
    _positive(current.role_id, current.family_id, current.root_mission_id)
    day = _day(current.start_day)
    _step_pair(current.next_mission_id, current.token_guid)
    _step_pair(next_mission_id, token_guid)
    if (
        current.next_mission_id is None
        or next_mission_id == current.next_mission_id
        or token_guid == current.token_guid
    ):
        return False
    duplicate = (
        select(CompletedStep.mission_id)
        .where(
            CompletedStep.role_id == current.role_id,
            CompletedStep.family_id == current.family_id,
            CompletedStep.start_day == day,
            or_(
                CompletedStep.mission_id == current.next_mission_id,
                CompletedStep.token_guid == current.token_guid,
                CompletedStep.mission_id == next_mission_id,
                CompletedStep.token_guid == token_guid,
            ),
        )
        .exists()
    )
    statement = (
        update(Attempt)
        .where(
            Attempt.role_id == current.role_id,
            Attempt.family_id == current.family_id,
            Attempt.start_day == day,
            Attempt.root_mission_id == current.root_mission_id,
            Attempt.next_mission_id == current.next_mission_id,
            Attempt.token_guid == current.token_guid,
            ~duplicate,
        )
        .values(next_mission_id=next_mission_id, token_guid=token_guid)
    )
    if execute(database, statement).rowcount != 1:
        return False
    receipt = insert(CompletedStep).values(
        role_id=current.role_id,
        family_id=current.family_id,
        start_day=day,
        mission_id=current.next_mission_id,
        token_guid=current.token_guid,
    )
    change_one(database, receipt, "Could not journal completed daily mission step")
    return True
