"""Persist private floors, daily admission limits and individual maze progress."""

from sqlalchemy import CheckConstraint, ForeignKey, delete, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class AbyssalFloor(Base):
    """Last unlocked room and event for a character."""

    __tablename__ = "global_abyssal_first_floors"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    scene_class: Mapped[int]
    scene_instance: Mapped[int]
    event_id: Mapped[int]


class HeavenfallAdmission(Base):
    """Count of admissions in one world day."""

    __tablename__ = "global_heavenfall_admissions"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    day: Mapped[int] = mapped_column(primary_key=True)
    used: Mapped[int] = mapped_column(CheckConstraint("used > 0"))


class MazePhase(Base):
    """Personal maze layout until the character leaves."""

    __tablename__ = "global_maze_phase"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    phase: Mapped[int] = mapped_column(CheckConstraint("phase IN (1, 2)"))


ABYSSAL_SCHEMA = create_table(AbyssalFloor)
HEAVENFALL_SCHEMA = create_table(HeavenfallAdmission)
MAZE_PHASE_SCHEMA = create_table(MazePhase)


def explored(database, role_id, mode, instance, event):
    """Match the exact floor and configured event."""
    query = select(AbyssalFloor.character_id).filter_by(
        character_id=role_id, scene_class=mode, scene_instance=instance, event_id=event
    )
    return execute(database, query).fetchone() is not None


def open_floor(database, role_id, mode, instance, event):
    """Keep unlock and ticket consumption in the same transaction."""
    values = dict(scene_class=mode, scene_instance=instance, event_id=event)
    row = insert(AbyssalFloor.__table__).values(character_id=role_id, **values)
    change_one(
        database,
        row.on_conflict_do_update(index_elements=[AbyssalFloor.character_id], set_=values),
        "Could not save the opened Abyssal floor",
    )


def used(database, role_id, day):
    """Count successful Heavenfall admissions on the requested day."""
    query = select(HeavenfallAdmission.used).filter_by(character_id=role_id, day=day)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else 0


def reserve(database, role_id, day, limit):
    """Reserve a daily Heavenfall attempt in one conditional write."""
    if limit <= 0:
        return False
    table = HeavenfallAdmission.__table__
    row = insert(table).values(character_id=role_id, day=day, used=1)
    change = row.on_conflict_do_update(
        index_elements=list(table.primary_key), set_={"used": table.c.used + 1}, where=table.c.used < limit
    )
    return execute(database, change).rowcount == 1


def maze_phase(database, role_id):
    """Return the layout to restore, if one has been started."""
    query = select(MazePhase.phase).filter_by(character_id=role_id)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def start_maze(database, role_id):
    """Start the initial layout once per visit."""
    row = insert(MazePhase.__table__).values(character_id=role_id, phase=1)
    return execute(database, row.on_conflict_do_nothing()).rowcount == 1


def advance_maze(database, role_id):
    """Publish a new layout only after the first checkpoint crossing."""
    change = update(MazePhase.__table__).where(MazePhase.character_id == role_id, MazePhase.phase == 1).values(phase=2)
    return execute(database, change).rowcount == 1


def clear_maze(database, role_id):
    """Discard a layout on exit even if the player skipped the first trigger."""
    execute(database, delete(MazePhase.__table__).where(MazePhase.character_id == role_id))
