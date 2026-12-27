"""Persist the assignment of both partners in a recurring couple trial."""

from dataclasses import dataclass

from sqlalchemy import ForeignKey, UniqueConstraint, delete, insert, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.partners import Partnership
from pwm.db.query import add_column, change_one, execute, table_columns, upsert
from pwm.db.schema import ensure_tables, migration


class Attempt(Base):
    """Both participants, their assigned missions and their shared result."""

    __tablename__ = "global_couple_trial_attempts"
    __table_args__ = (
        UniqueConstraint("partnership_id", "day", "first_mission_id", "second_mission_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    partnership_id: Mapped[int] = mapped_column(ForeignKey(Partnership.id, ondelete="CASCADE"))
    day: Mapped[int]
    first_role_id: Mapped[int]
    first_mission_id: Mapped[int]
    second_role_id: Mapped[int]
    second_mission_id: Mapped[int]
    participants: Mapped[int] = mapped_column(server_default="0")
    contributors: Mapped[int] = mapped_column(server_default="0")
    completed: Mapped[bool] = mapped_column(server_default="0")


@dataclass(frozen=True)
class Assignment:
    """The immutable scope of an attempt and its committed completion."""

    id: int
    partnership_id: int
    day: int
    first_role_id: int
    first_mission_id: int
    second_role_id: int
    second_mission_id: int
    participants: int
    contributors: int
    completed: bool

    def member_bit(self, role_id):
        """Return the contribution bit of a member of this reservation."""
        return 1 if role_id == self.first_role_id else 2

    def joined(self, role_id):
        """Check whether this member explicitly accepted this assignment."""
        return bool(self.participants & self.member_bit(role_id))

    def peer(self, role_id):
        """Return the opposite reservation."""
        if role_id == self.first_role_id:
            return self.second_role_id, self.second_mission_id
        return self.first_role_id, self.first_mission_id

    def includes(self, role_id, mission_id):
        """Check that the mission belongs to this exact participant."""
        return (role_id, mission_id) in (
            (self.first_role_id, self.first_mission_id),
            (self.second_role_id, self.second_mission_id),
        )


def ensure_schema(database):
    """Install the optional trial assignments at world startup."""
    with migration(database):
        ensure_tables(database, Attempt)
        if "contributors" not in table_columns(database, Attempt.__tablename__):
            add_column(database, Attempt.contributors, legacy_default="0")


def assignment(database, partnership_id, day, first_mission_id, second_mission_id):
    """Read the unique reservation for one partnership, mission pair and day."""
    statement = select(
        Attempt.id,
        Attempt.partnership_id,
        Attempt.day,
        Attempt.first_role_id,
        Attempt.first_mission_id,
        Attempt.second_role_id,
        Attempt.second_mission_id,
        Attempt.participants,
        Attempt.contributors,
        Attempt.completed,
    ).where(
        Attempt.partnership_id == partnership_id,
        Attempt.day == day,
        Attempt.first_mission_id == first_mission_id,
        Attempt.second_mission_id == second_mission_id,
    )
    row = execute(database, statement).fetchone()
    return Assignment(*row) if row is not None else None


def reserve(database, partnership_id, day, first, second):
    """Create the reservation once, even if both spouses accept concurrently."""
    statement = (
        upsert(database, Attempt)
        .values(
            partnership_id=partnership_id,
            day=day,
            first_role_id=first[1],
            first_mission_id=first[0],
            second_role_id=second[1],
            second_mission_id=second[0],
        )
        .on_conflict_do_nothing(
            index_elements=[Attempt.partnership_id, Attempt.day, Attempt.first_mission_id, Attempt.second_mission_id]
        )
    )
    execute(database, statement)


def accept(database, current, role_id):
    """Record the role's independent acceptance without replacing its partner's."""
    participants = Attempt.participants.bitwise_or(current.member_bit(role_id))
    statement = update(Attempt).where(Attempt.id == current.id).values(participants=participants)
    change_one(database, statement, "Could not record couple trial participation")


def restart(database, current, role_id):
    """Invalidate the prior evidence while keeping the other spouse's acceptance."""
    remove = delete(Attempt).where(Attempt.id == current.id, Attempt.completed.is_(False))
    change_one(database, remove, "Could not retire the abandoned couple trial")
    create = insert(Attempt).values(
        partnership_id=current.partnership_id,
        day=current.day,
        first_role_id=current.first_role_id,
        first_mission_id=current.first_mission_id,
        second_role_id=current.second_role_id,
        second_mission_id=current.second_mission_id,
        participants=current.participants & (3 ^ current.member_bit(role_id)),
    )
    change_one(database, create, "Could not replace the abandoned couple trial")


def record_contribution(database, current, role_id):
    """Keep the positive attacker in the durable shared battle attempt."""
    contributors = current.contributors | current.member_bit(role_id)
    if contributors != current.contributors:
        statement = update(Attempt).where(Attempt.id == current.id).values(contributors=contributors)
        change_one(database, statement, "Could not record joint combat participation")
    return contributors


def complete(database, assignment_id):
    """Finish the attempt in the same transaction that finishes both missions."""
    statement = update(Attempt).where(Attempt.id == assignment_id, Attempt.completed.is_(False)).values(completed=True)
    change_one(database, statement, "Could not complete the shared couple trial")
