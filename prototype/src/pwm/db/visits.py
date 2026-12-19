"""Keep a personal return point independently of the current role position."""

from sqlalchemy import REAL, ForeignKey, Text, delete, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import execute, named
from pwm.db.roles import Role


class Visit(Base):
    """One outstanding return point per admitted character."""

    __tablename__ = "global_group_visits"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    party_id: Mapped[int]
    membership_id: Mapped[str] = mapped_column(Text)
    destination: Mapped[int]
    instance: Mapped[int]
    origin: Mapped[int]
    origin_instance: Mapped[int]
    x: Mapped[float] = mapped_column(REAL)
    y: Mapped[float] = mapped_column(REAL)
    z: Mapped[float] = mapped_column(REAL)


def begin(database, role, membership, source, destination):
    """Record the original location once, before the admission transaction moves the role."""
    execute(
        database,
        insert(Visit).values(
            character_id=role["id"],
            party_id=membership["id"],
            membership_id=membership["membership_id"],
            destination=destination.class_id,
            instance=destination.instance,
            origin=source.class_id,
            origin_instance=source.instance,
            x=role["x"],
            y=role["y"],
            z=role["z"],
        ),
    )


def current(database, character_id):
    """Read the recorded origin even if the group has since disbanded."""
    return named(database, select(Visit.__table__).where(Visit.character_id == character_id)).fetchone()


def return_point(visit, source):
    """Validate the saved point against the currently configured original map."""
    if source is None or source.class_id != visit["origin"] or source.instance != visit["origin_instance"]:
        return None
    point = tuple(visit[axis] for axis in "xyz")
    return point if source.accepts_saved_position(point, source.ground_profile) else None


def finish(database, character_id):
    """Forget the origin only when the return is persisted."""
    execute(database, delete(Visit).where(Visit.character_id == character_id))
