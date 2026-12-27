"""Persist the assignment of both partners in a recurring couple trial."""

from dataclasses import dataclass

from sqlalchemy import ForeignKey, UniqueConstraint, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.partners import Partnership
from pwm.db.query import change_one, execute, upsert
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
    completed: Mapped[bool] = mapped_column(server_default="0")


@dataclass(frozen=True)
class Assignment:
    """The immutable scope of an attempt and its committed completion."""

    id: int
    day: int
    first_role_id: int
    first_mission_id: int
    second_role_id: int
    second_mission_id: int
    participants: int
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


def assignment(database, partnership_id, day, first_mission_id, second_mission_id):
    """Read the unique reservation for one partnership, mission pair and day."""
    statement = select(
        Attempt.id,
        Attempt.day,
        Attempt.first_role_id,
        Attempt.first_mission_id,
        Attempt.second_role_id,
        Attempt.second_mission_id,
        Attempt.participants,
        Attempt.completed,
    ).where(
        Attempt.partnership_id == partnership_id,
        Attempt.day == day,
        Attempt.first_mission_id == first_mission_id,
        Attempt.second_mission_id == second_mission_id,
    )
    row = execute(database, statement).one_or_none()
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


def participation(database, current, role_id, *, joined):
    """Update the role's independent acceptance without replacing its partner's."""
    bit = current.member_bit(role_id)
    value = Attempt.participants.bitwise_or(bit) if joined else Attempt.participants.bitwise_and(3 ^ bit)
    statement = update(Attempt).where(Attempt.id == current.id).values(participants=value)
    change_one(database, statement, "Could not record couple trial participation")


def complete(database, assignment_id):
    """Finish the attempt in the same transaction that finishes both missions."""
    statement = update(Attempt).where(Attempt.id == assignment_id, Attempt.completed.is_(False)).values(completed=True)
    change_one(database, statement, "Could not complete the shared couple trial")
