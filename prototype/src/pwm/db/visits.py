"""Keep a personal return point independently of the current role position."""

from sqlalchemy import REAL, CheckConstraint, ForeignKey, Text, delete, func, insert, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.combat import PrivateTarget, SharedSpawn
from pwm.db.copy_rewards import CopyReward
from pwm.db.errors import IntegrityError
from pwm.db.ground_items import Drop
from pwm.db.query import execute, named, table_exists, upsert
from pwm.db.roles import Role


class InstanceCounter(Base):
    """High-water mark shared across all generated rooms in the world database."""

    __tablename__ = "global_instance_counter"

    id: Mapped[int] = mapped_column(CheckConstraint("id = 1"), primary_key=True)
    last_id: Mapped[int] = mapped_column(CheckConstraint("last_id BETWEEN 0 AND 2147483647"))


def initialize_counter(database, template, scene_classes=()):
    """Reserve the lower bound and persisted room numbers on every group floor.

    If the counter is missing, old rooms may belong to maps no longer configured
    as group floors. Reserve their saved numbers conservatively as well.

    Args:
        database: Transaction configuring the world.
        template: Group dungeon template providing the initial lower bound.
        scene_classes: Other configured maps sharing the same instance numbers.
    """
    classes = {template.class_id, *scene_classes}
    reconstructing = execute(database, select(InstanceCounter.last_id)).fetchone() is None
    used = select(func.max(Visit.instance))
    if not reconstructing:
        used = used.where(Visit.destination.in_(classes))
    high = max(0, template.instance - 1, execute(database, used).fetchone()[0] or 0)
    high = max(high, execute(database, select(func.max(RoomOwner.instance))).fetchone()[0] or 0)
    for model in (Role, PrivateTarget, SharedSpawn, CopyReward, Drop):
        if table_exists(database, model):
            query = select(func.max(model.scene_instance))
            if not reconstructing:
                query = query.where(model.scene_class.in_(classes))
            high = max(high, execute(database, query).fetchone()[0] or 0)
    statement = upsert(database, InstanceCounter).values(id=1, last_id=high)
    execute(
        database,
        statement.on_conflict_do_update(
            index_elements=["id"], set_={"last_id": high}, where=InstanceCounter.last_id < high
        ),
    )


def allocate(database):
    """Issue a positive int32 within the admission transaction without wrapping."""
    counter = InstanceCounter.__table__
    statement = update(counter).where(counter.c.id == 1, counter.c.last_id < 2147483647)
    result = execute(database, statement.values(last_id=counter.c.last_id + 1).returning(counter.c.last_id))
    row = result.fetchone()
    if row is None:
        raise IntegrityError("No available group instance ID")
    return row[0]


class RoomOwner(Base):
    """Bind the issued number to its team independently of personal return records."""

    __tablename__ = "global_group_rooms"

    instance: Mapped[int] = mapped_column(CheckConstraint("instance BETWEEN 1 AND 2147483647"), primary_key=True)
    party_id: Mapped[int]
    destination: Mapped[int]
    deadline: Mapped[int | None]


def cap_deadlines(database, destination):
    """Keep earlier group deadlines binding across profile changes and restarts.

    Args:
        database: Transaction configuring the world.
        destination: Registered group dungeon template.
    """
    deadline = destination.copy_deadline
    if deadline is not None:
        rooms = RoomOwner.__table__
        statement = update(rooms).where(
            rooms.c.destination == destination.class_id,
            rooms.c.deadline.is_(None) | (rooms.c.deadline > deadline),
        )
        execute(database, statement.values(deadline=deadline))


def open_room(database, party_id, destination):
    """Reserve the new room in the same transaction as the group transfer."""
    number = allocate(database)
    execute(
        database,
        insert(RoomOwner).values(
            instance=number, party_id=party_id, destination=destination.class_id, deadline=destination.copy_deadline
        ),
    )
    return number


def owner(database, visit):
    """Reject stale personal references even if the map and room numbers match."""
    query = select(RoomOwner.__table__).where(
        RoomOwner.instance == visit["instance"],
        RoomOwner.party_id == visit["party_id"],
        RoomOwner.destination == visit["destination"],
    )
    return named(database, query).fetchone()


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
    """Prefer the personal origin and the instance's Safe before repairing precision.

    Args:
        visit: Persisted visit with its original scene, instance and position.
        source: Current source scene, or None if the map is unavailable.

    Returns:
        A restorable point on the original instance, or None to retain the visit.
    """
    if source is None or source.class_id != visit["origin"] or source.instance != visit["origin_instance"]:
        return None
    point = tuple(visit[axis] for axis in "xyz")
    if source.accepts_entry_position(point, source.ground_profile):
        return point
    safe = source.recovery_point
    if safe is not None and source.accepts_entry_position(safe, source.ground_profile):
        return safe
    return source.correct_saved_entry(point, source.ground_profile)


def finish(database, character_id, *, expected=None):
    """Forget the origin only when the return is persisted.

    Args:
        database: Transaction saving the personal return point.
        character_id: Character whose visit is being closed.
        expected: Verified active visit, or None when no visit is required.

    Raises:
        IntegrityError: The expected visit could not be deleted.
    """
    statement = delete(Visit.__table__).where(Visit.character_id == character_id)
    if expected is not None:
        statement = statement.where(
            Visit.instance == expected["instance"], Visit.membership_id == expected["membership_id"]
        )
    removed = execute(database, statement.returning(Visit.instance)).fetchone()
    if removed is None:
        if expected is not None:
            raise IntegrityError("Could not remove expected group visit")
        return
    occupied = select(Visit.character_id).where(Visit.instance == removed[0]).exists()
    execute(database, delete(RoomOwner.__table__).where(RoomOwner.instance == removed[0], ~occupied))
