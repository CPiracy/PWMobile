"""Persist artifact positions, per-type upgrades and the effective health bonus."""

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, and_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute, run_ddl, table_columns
from pwm.db.roles import Role, adjust_max_hp


class Shards(Base):
    """Stored shards are shared by all copies of an artifact type."""

    __tablename__ = "global_artifact_shards"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    data_id: Mapped[int] = mapped_column(primary_key=True)
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity BETWEEN 1 AND 2147483647"))


class Slot(Base):
    """A character can hold several copies in distinct pack positions."""

    __tablename__ = "global_artifact_pack"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    pack_pos: Mapped[int] = mapped_column(CheckConstraint("pack_pos >= 0"), primary_key=True)
    data_id: Mapped[int] = mapped_column(CheckConstraint("data_id > 0"))


class Active(Base):
    """Keep the last applied bonus across changes of the equipped slot."""

    __tablename__ = "global_active_artifact"
    __table_args__ = (
        ForeignKeyConstraint(["character_id", "pack_pos"], [Slot.character_id, Slot.pack_pos], ondelete="CASCADE"),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    applied_max_hp: Mapped[int] = mapped_column(server_default="0")
    pack_pos: Mapped[int]


class Level(Base):
    """Carving levels belong to individual positions."""

    __tablename__ = "global_artifact_levels"
    __table_args__ = (
        ForeignKeyConstraint(["character_id", "pack_pos"], [Slot.character_id, Slot.pack_pos], ondelete="CASCADE"),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    pack_pos: Mapped[int] = mapped_column(primary_key=True)
    base_level: Mapped[int] = mapped_column(CheckConstraint("base_level BETWEEN 1 AND 2147483647"))


class Sync(Base):
    """A Sync upgrade applies once to all copies of one type."""

    __tablename__ = "global_artifact_sync_levels"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    data_id: Mapped[int] = mapped_column(CheckConstraint("data_id > 0"), primary_key=True)
    sync_level: Mapped[int] = mapped_column(CheckConstraint("sync_level BETWEEN 1 AND 2147483647"))


SCHEMA = tuple(create_table(model) for model in (Shards, Slot, Active, Level, Sync))

_ARCHIVE = (
    select(Slot.data_id, Sync.sync_level, Shards.quantity)
    .select_from(Slot)
    .outerjoin(Shards, and_(Slot.character_id == Shards.character_id, Slot.data_id == Shards.data_id))
    .outerjoin(Sync, and_(Slot.character_id == Sync.character_id, Slot.data_id == Sync.data_id))
    .distinct()
)


def initialize(database, *, enabled):
    """Return characters whose persisted bonus must be reconciled, even after disabling artifacts."""
    if enabled:
        for statement in SCHEMA:
            run_ddl(database, statement)
    if "applied_max_hp" not in table_columns(database, Active.__tablename__):
        if not enabled:
            return []
        run_ddl(database, "ALTER TABLE global_active_artifact ADD COLUMN applied_max_hp INTEGER NOT NULL DEFAULT 0")
    return execute(database, select(Active.character_id)).fetchall()


def acquire(database, role_id, position, data_id):
    """Reserve an empty slot without replacing an earlier acquisition."""
    row = insert(Slot.__table__).values(character_id=role_id, pack_pos=position, data_id=data_id)
    return (
        execute(database, row.on_conflict_do_nothing(index_elements=[Slot.character_id, Slot.pack_pos])).rowcount == 1
    )


def slots(database, role_id, capacity):
    """Read occupied positions and their independent levels in client order."""
    query = (
        select(Slot.pack_pos, Slot.data_id, Active.pack_pos.is_not(None), Level.base_level)
        .select_from(Slot)
        .outerjoin(Active)
        .outerjoin(Level)
        .where(Slot.character_id == role_id, Slot.pack_pos < capacity)
        .order_by(Slot.pack_pos)
    )
    return execute(database, query)


def slot(database, role_id, position):
    """Look up one slot alongside its optional carving level."""
    query = (
        select(Slot.data_id, Level.base_level)
        .select_from(Slot)
        .outerjoin(Level)
        .where(Slot.character_id == role_id, Slot.pack_pos == position)
    )
    return execute(database, query).fetchone()


def equip(database, role_id, position):
    """Change selection only if the requested position differs from the active one."""
    row = insert(Active.__table__).values(character_id=role_id, pack_pos=position)
    selection = row.on_conflict_do_update(
        index_elements=[Active.character_id],
        set_={"pack_pos": row.excluded.pack_pos},
        where=Active.pack_pos != row.excluded.pack_pos,
    )
    return execute(database, selection).rowcount == 1


def active(database, role_id):
    """Return the equipped type, carving level, applied health and pack position."""
    query = (
        select(Slot.data_id, Level.base_level, Active.applied_max_hp, Slot.pack_pos)
        .select_from(Slot)
        .join(Active)
        .outerjoin(Level)
        .where(Slot.character_id == role_id)
    )
    return execute(database, query).fetchone()


def upgrade(database, role_id, position, level):
    """Reject the entire upgrade transaction if the carving was not saved."""
    row = insert(Level.__table__).values(character_id=role_id, pack_pos=position, base_level=level)
    change_one(database, row, "Could not save the checked artifact base-level increase")


def archive(database, role_id, capacity):
    """Read each visible artifact type once regardless of duplicate positions."""
    query = _ARCHIVE.where(Slot.character_id == role_id, Slot.pack_pos < capacity).order_by(Slot.data_id)
    return execute(database, query)


def type_state(database, role_id, data_id, capacity):
    """Return saved Sync and shards or no row when all copies are outside the current pack."""
    query = _ARCHIVE.where(Slot.character_id == role_id, Slot.data_id == data_id, Slot.pack_pos < capacity)
    return execute(database, query).fetchone()


def store_shards(database, role_id, data_id, count):
    """Require the deposit to succeed before the caller consumes shards from the bag."""
    row = insert(Shards.__table__).values(character_id=role_id, data_id=data_id, quantity=count)
    deposit = row.on_conflict_do_update(
        index_elements=[Shards.character_id, Shards.data_id], set_={"quantity": Shards.quantity + row.excluded.quantity}
    )
    change_one(database, deposit, "Artifact shard storage was skipped")


def upgrade_sync(database, role_id, data_id, level):
    """Save an owned type's first upgrade inside the transaction paying its cost."""
    row = insert(Sync.__table__).values(character_id=role_id, data_id=data_id, sync_level=level)
    change_one(database, row, "Could not save the checked artifact Sync level")


def apply_health(database, role_id, delta, bonus):
    """Commit both the effective health and the applied bonus, or neither."""
    adjust_max_hp(database, role_id, delta, "Could not apply artifact health")
    saved = update(Active.__table__).where(Active.character_id == role_id).values(applied_max_hp=bonus)
    change_one(database, saved, "Could not record artifact health")
