"""Persist study materials and Sacred Book ownership, progression and board effects."""

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, delete, func, literal, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.inventory import BagStack
from pwm.db.query import change_one, create_table, execute, run_ddl, table_columns
from pwm.db.roles import Role, Stats

STUDY_CAPACITY = 99999


class StudyMaterial(Base):
    """The study bag combines quantities by item type."""

    __tablename__ = "global_study_materials"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    item_id: Mapped[int] = mapped_column(primary_key=True)
    quantity: Mapped[int] = mapped_column(CheckConstraint(f"quantity BETWEEN 1 AND {STUDY_CAPACITY}"))


class Book(Base):
    """Remember the already applied bonus so profile changes can use a difference."""

    __tablename__ = "global_sacred_books"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    book_id: Mapped[int] = mapped_column(CheckConstraint("book_id BETWEEN 1 AND 2147483647"), primary_key=True)
    rank: Mapped[int] = mapped_column(CheckConstraint("rank IN (1, 2)"), server_default="1")
    applied_max_hp: Mapped[int] = mapped_column(
        CheckConstraint("applied_max_hp BETWEEN 0 AND 2147483647"), server_default="0"
    )


class FirstSlot(Base):
    """Only an owned Sacred Book can be placed in the first position."""

    __tablename__ = "global_sacred_book_first_slot"
    __table_args__ = (
        ForeignKeyConstraint(("character_id", "book_id"), (Book.character_id, Book.book_id), ondelete="CASCADE"),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int]


STUDY_SCHEMA = create_table(StudyMaterial)
BOOK_SCHEMA = create_table(Book)
FIRST_SLOT_SCHEMA = create_table(FirstSlot)


def store_material(database, role_id, item_id, quantity):
    """Credit only the units that fit before any inventory deduction."""
    current = select(StudyMaterial.quantity).where(
        StudyMaterial.character_id == role_id, StudyMaterial.item_id == item_id
    )
    row = execute(database, current).fetchone()
    count = min(STUDY_CAPACITY - (row[0] if row else 0), quantity)
    if count:
        credit = insert(StudyMaterial).values(character_id=role_id, item_id=item_id, quantity=count)
        statement = credit.on_conflict_do_update(
            index_elements=[StudyMaterial.character_id, StudyMaterial.item_id],
            set_={"quantity": StudyMaterial.quantity + credit.excluded.quantity},
        )
        change_one(database, statement, "Study material credit was skipped")
    return count


def materials(database, role_id):
    """Return pairs with stable item ordering for both parallel wire arrays."""
    query = select(StudyMaterial.item_id, StudyMaterial.quantity)
    return execute(
        database, query.where(StudyMaterial.character_id == role_id).order_by(StudyMaterial.item_id)
    ).fetchall()


def initialize(database, *, first_slot):
    """Adopt legacy book columns before applying the profile's level bonuses."""
    run_ddl(database, BOOK_SCHEMA)
    columns = table_columns(database, Book.__tablename__)
    if "rank" not in columns:
        run_ddl(
            database,
            "ALTER TABLE global_sacred_books ADD COLUMN rank INTEGER NOT NULL DEFAULT 1 CHECK (rank IN (1, 2))",
        )
    if first_slot:
        run_ddl(database, FIRST_SLOT_SCHEMA)
    if "applied_max_hp" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE global_sacred_books ADD COLUMN applied_max_hp
            INTEGER NOT NULL DEFAULT 0 CHECK (applied_max_hp BETWEEN 0 AND 2147483647)
        """,
        )


def owners_with_stats(database, book_id):
    """Read the ranks of players whose saved health can be adjusted."""
    query = select(Book.character_id, Book.rank).join(Stats, Stats.character_id == Book.character_id)
    return execute(database, query.where(Book.book_id == book_id)).fetchall()


def apply_health(database, role_id, book_id, bonus):
    """Apply the effective difference exactly once and keep current HP under its cap."""
    key = (Book.character_id == role_id, Book.book_id == book_id)
    (applied,) = execute(database, select(Book.applied_max_hp).where(*key)).fetchone()
    delta = bonus - applied
    if not delta:
        return False
    maximum = Stats.max_hp + delta
    statement = (
        update(Stats.__table__)
        .where(Stats.character_id == role_id, maximum.between(1, 2147483647))
        .values(max_hp=maximum, hp=func.min(Stats.hp, maximum))
    )
    change_one(database, statement, "Could not save Sacred Book maximum health")
    saved = update(Book.__table__).where(*key).values(applied_max_hp=bonus)
    change_one(database, saved, "Could not save applied Sacred Book maximum health")
    return True


def set_first_slot(database, role_id, book_id):
    """Clear the first position or replace it with an owned book."""
    if not book_id:
        execute(database, delete(FirstSlot).where(FirstSlot.character_id == role_id))
        return True
    owned = select(Book.character_id, Book.book_id).where(Book.character_id == role_id, Book.book_id == book_id)
    row = insert(FirstSlot.__table__).from_select(["character_id", "book_id"], owned)
    statement = row.on_conflict_do_update(
        index_elements=[FirstSlot.character_id], set_={"book_id": row.excluded.book_id}
    )
    return execute(database, statement).rowcount == 1


def equipped_rank(database, role_id, book_id, profession):
    """Read a bonus-bearing rank only for the configured profession and selected book."""
    query = (
        select(Book.rank)
        .select_from(FirstSlot)
        .join(Book)
        .join(Role, Role.character_id == Book.character_id)
        .where(FirstSlot.character_id == role_id, FirstSlot.book_id == book_id, Role.profession == profession)
    )
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def first_slot(database, role_id):
    """Return the selected book ID or None if the slot is empty."""
    row = execute(database, select(FirstSlot.book_id).where(FirstSlot.character_id == role_id)).fetchone()
    return row[0] if row is not None else None


def activate(database, role_id, book_id, item_id):
    """Activate rank one at most once while the player owns the required item."""
    owned = select(BagStack.guid).where(BagStack.character_id == role_id, BagStack.item_id == item_id).exists()
    source = select(literal(role_id), literal(book_id)).where(owned)
    row = insert(Book.__table__).from_select(["character_id", "book_id"], source)
    statement = row.on_conflict_do_nothing(index_elements=[Book.character_id, Book.book_id])
    return execute(database, statement).rowcount == 1


def rank(database, role_id, book_id):
    """Read the current rank before charging any cost."""
    row = execute(database, select(Book.rank).where(Book.character_id == role_id, Book.book_id == book_id)).fetchone()
    return row[0] if row is not None else None


def upgrade(database, role_id, book_id):
    """Roll back all costs if the checked rank can no longer be upgraded."""
    statement = update(Book.__table__).where(Book.character_id == role_id, Book.book_id == book_id, Book.rank == 1)
    change_one(database, statement.values(rank=2), "Could not save the checked Sacred Book rank")


def ranks(database, role_id):
    """Return all owned books in the order expected by the board."""
    return execute(database, select(Book.book_id, Book.rank).where(Book.character_id == role_id).order_by(Book.book_id))
