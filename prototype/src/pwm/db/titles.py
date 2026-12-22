"""Store unique title awards separately from the visible title choice."""

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.query import change_one, create_table, execute, upsert
from pwm.db.roles import Role


class Award(Base):
    """Preserve acquisition order when several titles arrive in the same second."""

    __tablename__ = "global_role_titles"
    __table_args__ = (UniqueConstraint("character_id", "title_id"),)

    acquisition_id: Mapped[int] = mapped_column(primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    title_id: Mapped[int] = mapped_column(CheckConstraint("title_id > 0"))
    acquired_at: Mapped[int] = mapped_column(CheckConstraint("acquired_at > 0"))


class Selection(Base):
    """Explicitly displayed title or zero for a hidden title."""

    __tablename__ = "lab_title_selection"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    title_id: Mapped[int] = mapped_column(CheckConstraint("title_id >= 0"))


TITLE_SCHEMA = create_table(Award)
TITLE_SELECTION_SCHEMA = create_table(Selection)


def award_title(database, role_id, title_id, acquired_at):
    """Grant an earned title once, preserving its original acquisition time.

    Raises:
        IntegrityError: A new title award was not saved.
    """
    row = upsert(database, Award).values(character_id=role_id, title_id=title_id, acquired_at=acquired_at)
    statement = row.on_conflict_do_nothing(index_elements=[Award.character_id, Award.title_id])
    if execute(database, statement).rowcount == 1:
        return True
    existing = select(Award.acquisition_id).where(Award.character_id == role_id, Award.title_id == title_id)
    if execute(database, existing).fetchone() is None:
        raise IntegrityError("Could not save title award")
    return False


def load_titles(database, role_id):
    """Return all earned title IDs and timestamps in acquisition order."""
    query = (
        select(Award.title_id, Award.acquired_at).where(Award.character_id == role_id).order_by(Award.acquisition_id)
    )
    return execute(database, query).fetchall()


def choice(database, role_id):
    """Distinguish a missing preference from explicitly hiding the title."""
    query = select(Selection.title_id).where(Selection.character_id == role_id)
    row = execute(database, query).fetchone()
    return row[0] if row else None


def choose(database, role_id, title_id):
    """Save an explicit title selection in the active transaction."""
    row = upsert(database, Selection).values(character_id=role_id, title_id=title_id)
    statement = row.on_conflict_do_update(
        index_elements=[Selection.character_id], set_={"title_id": row.excluded.title_id}
    )
    change_one(database, statement, "Could not save title selection")
