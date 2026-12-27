"""Persist private floors, daily admission limits and individual maze progress."""

from sqlalchemy import CheckConstraint, ForeignKey, delete, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute, run_ddl, upsert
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


class HeavenfallStage(Base):
    """The logical floor selected in the actor's current tower run."""

    __tablename__ = "global_heavenfall_stages"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    floor: Mapped[int] = mapped_column(CheckConstraint("floor > 0"))


class MazePhase(Base):
    """Personal maze layout until the character leaves."""

    __tablename__ = "global_maze_phase"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    phase: Mapped[int] = mapped_column(CheckConstraint("phase IN (1, 2)"))


ABYSSAL_SCHEMA = create_table(AbyssalFloor)
HEAVENFALL_SCHEMA = create_table(HeavenfallAdmission)
HEAVENFALL_STAGE_SCHEMA = create_table(HeavenfallStage)
MAZE_PHASE_SCHEMA = create_table(MazePhase)


def initialize_heavenfall_stages(database):
    """Prepare saved floor progress for worlds with a multi-stage tower.

    Args:
        database: World startup transaction.
    """
    run_ddl(database, HEAVENFALL_STAGE_SCHEMA)


def explored(database, role_id, mode, instance, event):
    """Match the exact floor and configured event."""
    query = select(AbyssalFloor.character_id).filter_by(
        character_id=role_id, scene_class=mode, scene_instance=instance, event_id=event
    )
    return execute(database, query).fetchone() is not None


def open_floor(database, role_id, mode, instance, event):
    """Keep unlock and ticket consumption in the same transaction."""
    values = dict(scene_class=mode, scene_instance=instance, event_id=event)
    row = upsert(database, AbyssalFloor.__table__).values(character_id=role_id, **values)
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
    row = upsert(database, table).values(character_id=role_id, day=day, used=1)
    change = row.on_conflict_do_update(
        index_elements=list(table.primary_key), set_={"used": table.c.used + 1}, where=table.c.used < limit
    )
    return execute(database, change).rowcount == 1


def heavenfall_stage(database, role_id):
    """Restore the selected floor or use F1 for an already admitted legacy role."""
    row = execute(database, select(HeavenfallStage.floor).filter_by(character_id=role_id)).fetchone()
    return row[0] if row is not None else 1


def set_heavenfall_stage(database, role_id, floor):
    """Save the current floor inside the admission or promotion transaction."""
    row = upsert(database, HeavenfallStage.__table__).values(character_id=role_id, floor=floor)
    change_one(
        database,
        row.on_conflict_do_update(index_elements=[HeavenfallStage.character_id], set_={"floor": floor}),
        "Could not save Heavenfall floor",
    )


def maze_phase(database, role_id):
    """Return the layout to restore, if one has been started."""
    query = select(MazePhase.phase).filter_by(character_id=role_id)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def start_maze(database, role_id):
    """Start the initial layout once per visit."""
    row = upsert(database, MazePhase.__table__).values(character_id=role_id, phase=1)
    return execute(database, row.on_conflict_do_nothing()).rowcount == 1


def advance_maze(database, role_id):
    """Publish a new layout only after the first checkpoint crossing."""
    change = update(MazePhase.__table__).where(MazePhase.character_id == role_id, MazePhase.phase == 1).values(phase=2)
    return execute(database, change).rowcount == 1


def clear_maze(database, role_id):
    """Discard a layout on exit even if the player skipped the first trigger."""
    execute(database, delete(MazePhase.__table__).where(MazePhase.character_id == role_id))
