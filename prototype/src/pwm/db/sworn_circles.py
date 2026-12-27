"""Store the elected chief and distinct members of sworn circles."""

from sqlalchemy import ForeignKey, String, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import execute
from pwm.db.roles import Role, Stats


class Circle(Base):
    """The stable identity of one confirmed circle."""

    __tablename__ = "global_sworn_circles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(32))
    chief_id: Mapped[int] = mapped_column(ForeignKey(Character.id))
    created_at: Mapped[int]


class Member(Base):
    """A character can belong to at most one circle at a time."""

    __tablename__ = "global_sworn_circle_members"
    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)
    circle_id: Mapped[int] = mapped_column(ForeignKey(Circle.id, ondelete="CASCADE"), index=True)


def membership(database, role_id):
    """Return the role's saved circle or None if no sworn membership exists."""
    return (
        execute(
            database,
            select(Circle.id, Circle.name, Circle.chief_id, Circle.created_at)
            .join(Member, Member.circle_id == Circle.id)
            .where(Member.character_id == role_id),
        )
        .mappings()
        .one_or_none()
    )


def members(database, circle_id):
    """Read the real members and their current displayed character attributes."""
    return (
        execute(
            database,
            select(Character.id, Character.name, Role.profession, Role.sex, Stats.level)
            .join(Member, Member.character_id == Character.id)
            .join(Role, Role.character_id == Character.id)
            .join(Stats, Stats.character_id == Character.id)
            .where(Member.circle_id == circle_id)
            .order_by(Character.id),
        )
        .mappings()
        .all()
    )


def create(database, chief, display_name, roster, now):
    """Insert one circle and every confirmed member in the same transaction."""
    circle_id = execute(
        database, insert(Circle).values(name=display_name, chief_id=chief, created_at=now)
    ).inserted_primary_key[0]
    for character in roster:
        execute(database, insert(Member).values(character_id=character, circle_id=circle_id))
    return circle_id
