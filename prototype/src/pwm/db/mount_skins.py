"""Persist permanent and expiring mount appearances for each character."""

from sqlite3 import IntegrityError

from sqlalchemy import ForeignKey, case, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import create_table, execute, run_ddl, table_columns
from pwm.db.roles import Role


class Appearance(Base):
    """Wardrobe entry with a permanent or timed right to ride."""

    __tablename__ = "global_mount_skins"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    fashion_id: Mapped[int] = mapped_column(primary_key=True)
    color_index: Mapped[int]
    color_id: Mapped[int]
    color_count: Mapped[int]
    auto_mount_id: Mapped[int] = mapped_column(server_default="0")
    charm_value: Mapped[int] = mapped_column(server_default="0")
    riding: Mapped[int] = mapped_column(server_default="0")
    expires_at: Mapped[int] = mapped_column(server_default="0")


MOUNT_SKIN_SCHEMA = create_table(Appearance)
_FIELDS = (
    Appearance.fashion_id,
    Appearance.color_index,
    Appearance.color_id,
    Appearance.color_count,
    Appearance.auto_mount_id,
    Appearance.charm_value,
    Appearance.riding,
    Appearance.expires_at,
)


def create_mount_skin_schema(database):
    """Upgrade prior saves without expiring existing permanent appearances."""
    run_ddl(database, MOUNT_SKIN_SCHEMA)
    columns = table_columns(database, Appearance.__tablename__)
    for column in ("auto_mount_id", "charm_value", "riding", "expires_at"):
        if column not in columns:
            run_ddl(database, f"ALTER TABLE global_mount_skins ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")


def collect(database, role_id, skin, now):
    """Add or renew an expired appearance and clear competing automatic selections."""
    entry = Appearance
    row = insert(entry).values(
        character_id=role_id,
        fashion_id=skin.fashion_id,
        color_index=skin.color_index,
        color_id=skin.color_id,
        color_count=skin.color_count,
        auto_mount_id=skin.auto_mount_id,
        charm_value=skin.charm_value,
        expires_at=skin.expires_at,
        riding=0,
    )
    statement = row.on_conflict_do_update(
        index_elements=[entry.character_id, entry.fashion_id],
        set_={field.key: row.excluded[field.key] for field in _FIELDS[1:]},
        where=(entry.expires_at != 0) & (entry.expires_at <= now),
    )
    collected = execute(database, statement).rowcount == 1
    if collected and skin.auto_mount_id:
        clear = (
            update(entry.__table__)
            .where(entry.character_id == role_id, entry.fashion_id != skin.fashion_id, entry.auto_mount_id != 0)
            .values(auto_mount_id=0, riding=0)
        )
        execute(database, clear)
    return collected


def owned(database, role_id, now):
    """Read active wardrobe entries in stable fashion order."""
    query = (
        select(*_FIELDS)
        .where(Appearance.character_id == role_id, or_(Appearance.expires_at == 0, Appearance.expires_at > now))
        .order_by(Appearance.fashion_id)
    )
    return execute(database, query)


def mark(database, role_id, fashion_id, mount_id):
    """Select one appearance and require every previous selection to be cleared."""
    entry = Appearance
    previous = select(func.count()).where(
        entry.character_id == role_id, entry.fashion_id != fashion_id, entry.auto_mount_id != 0
    )
    expected = execute(database, previous).fetchone()[0] + 1
    statement = (
        update(entry.__table__)
        .where(entry.character_id == role_id, or_(entry.fashion_id == fashion_id, entry.auto_mount_id != 0))
        .values(auto_mount_id=case((entry.fashion_id == fashion_id, mount_id), else_=0), riding=0)
    )
    if execute(database, statement).rowcount != expected:
        raise IntegrityError("Could not save the selected mount")


def set_riding(database, role_id, mount_id, riding, now):
    """Update an unexpired selected appearance and return its resulting state."""
    entry = Appearance
    statement = (
        update(entry.__table__)
        .where(
            entry.character_id == role_id,
            entry.auto_mount_id == mount_id,
            entry.riding != int(riding),
            or_(entry.expires_at == 0, entry.expires_at > now),
        )
        .values(riding=int(riding))
        .returning(*_FIELDS)
    )
    return execute(database, statement).fetchone()
