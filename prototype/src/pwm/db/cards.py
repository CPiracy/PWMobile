"""Store per-array card positions, active selections, ranks and EXP rune stacks."""

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    UniqueConstraint,
    column,
    delete,
    func,
    insert,
    literal,
    select,
    table,
)
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, drop_table, execute, rename_table, run_ddl, table_sql, upsert
from pwm.db.roles import Role
from pwm.db.transaction import savepoint


class Placement(Base):
    """A card and its position are each unique within one character's array."""

    __tablename__ = "global_card_formation_slot"
    __table_args__ = (UniqueConstraint("character_id", "array_idx", "slot"),)

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    array_idx: Mapped[int] = mapped_column(CheckConstraint("array_idx IN (0, 1)"), primary_key=True)
    card_guid: Mapped[int] = mapped_column(primary_key=True)
    slot: Mapped[int] = mapped_column(CheckConstraint("slot BETWEEN 0 AND 4"))


class Rank(Base):
    """A one-time upgrade shared by the same card across all arrays."""

    __tablename__ = "global_card_formation_rank"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    card_guid: Mapped[int] = mapped_column(primary_key=True)
    rank: Mapped[int] = mapped_column(CheckConstraint("rank = 1"))


class Selection(Base):
    """The selected array, with minus one marking an explicitly closed formation."""

    __tablename__ = "global_card_formation_active"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    active_idx: Mapped[int] = mapped_column(CheckConstraint("active_idx IN (-1, 0, 1)"))


class Rune(Base):
    """Stack EXP rune copies by template and owner."""

    __tablename__ = "global_exp_runes"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    card_id: Mapped[int] = mapped_column(CheckConstraint("card_id BETWEEN 3001 AND 3006"), primary_key=True)
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity BETWEEN 1 AND 2147483647"))


SCHEMA = create_table(Placement)
RANK_SCHEMA = create_table(Rank)
ACTIVE_SCHEMA = create_table(Selection)


def initialize(database, *, ranks=False):
    """Preserve both single-card layouts and existing positions before enabling multiple arrays."""
    run_ddl(database, create_table(Rune))
    info = func.pragma_table_info(Placement.__tablename__).table_valued("name", "pk")
    columns = dict(execute(database, select(info.c.name, info.c.pk)).fetchall())
    if columns and not columns.get("card_guid"):
        rename_table(database, Placement, "global_card_formation_slot_legacy")
        run_ddl(database, SCHEMA)
        names = ("character_id", "array_idx", "card_guid", "slot")
        slots = table("global_card_formation_slot_legacy", *(column(name) for name in names))
        index = slots.c.array_idx if "array_idx" in columns else literal(0)
        source = select(slots.c.character_id, index, slots.c.card_guid, slots.c.slot)
        execute(database, insert(Placement.__table__).from_select(names, source))
        drop_table(database, "global_card_formation_slot_legacy")
    else:
        run_ddl(database, SCHEMA)

    sql = table_sql(database, Selection.__tablename__)
    if sql and "active_idxin(-1,0,1)" not in "".join(sql.lower().split()):
        rename_table(database, Selection, "global_card_formation_active_legacy")
        run_ddl(database, ACTIVE_SCHEMA)
        names = ("character_id", "active_idx")
        active = table("global_card_formation_active_legacy", *(column(name) for name in names))
        execute(database, insert(Selection.__table__).from_select(names, select(active)))
        drop_table(database, "global_card_formation_active_legacy")
    else:
        run_ddl(database, ACTIVE_SCHEMA)
    if ranks:
        run_ddl(database, RANK_SCHEMA)


def runes(database, role_id):
    """List stacks in the same order used by card synchronization."""
    query = select(Rune.card_id, Rune.quantity).where(Rune.character_id == role_id).order_by(Rune.card_id)
    return execute(database, query)


def grant(database, role_id, card_id, count):
    """Add to one stack, aborting the transaction when a trigger discards the grant."""
    row = upsert(database, Rune.__table__).values(character_id=role_id, card_id=card_id, quantity=count)
    deposit = row.on_conflict_do_update(
        index_elements=[Rune.character_id, Rune.card_id], set_={"quantity": Rune.quantity + row.excluded.quantity}
    )
    change_one(database, deposit, "EXP rune grant was skipped")


def save_rank(database, role_id, guid):
    """Persist the upgrade in the same transaction as the material cost."""
    row = insert(Rank.__table__).values(character_id=role_id, card_guid=guid, rank=1)
    change_one(database, row, "Could not save the card rank")


def rank(database, role_id, guid):
    """Read the recorded rank or return the initial rank for upgradeable cards."""
    query = select(Rank.rank).where(Rank.character_id == role_id, Rank.card_guid == guid)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else 0


def active_index(database, role_id):
    """Select the first array until the character makes an explicit choice."""
    row = execute(database, select(Selection.active_idx).where(Selection.character_id == role_id)).fetchone()
    return row[0] if row is not None else 0


def activate(database, role_id, index):
    """Select or close an array and report whether the write succeeded."""
    row = upsert(database, Selection.__table__).values(character_id=role_id, active_idx=index)
    selection = row.on_conflict_do_update(
        index_elements=[Selection.character_id], set_={"active_idx": row.excluded.active_idx}
    )
    return execute(database, selection).rowcount == 1


def placements(database, role_id, *, array=None):
    """Read all assigned positions, optionally for just the active array."""
    query = select(Placement.array_idx, Placement.slot, Placement.card_guid).where(Placement.character_id == role_id)
    if array is not None:
        query = query.where(Placement.array_idx == array)
    return execute(database, query)


def occupant(database, role_id, array, slot):
    """Return the occupant, including cards no longer referenced by the profile."""
    query = select(Placement.card_guid).where(
        Placement.character_id == role_id, Placement.array_idx == array, Placement.slot == slot
    )
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def equip(database, role_id, array, guid, slot):
    """Move a checked card, restoring the old occupant if the move is refused.

    A card and its destination slot have separate unique keys. Clearing a
    stale slot and moving the card must succeed together.

    Args:
        database: Current write session or offline SQLite connection.
        role_id: Owner of the formation.
        array: Formation number.
        guid: Card being moved.
        slot: Validated destination slot.

    Returns:
        Whether the destination was saved.
    """
    target = Placement.__table__
    stale = delete(target).where(
        target.c.character_id == role_id, target.c.array_idx == array, target.c.slot == slot, target.c.card_guid != guid
    )
    row = upsert(database, target).values(character_id=role_id, array_idx=array, card_guid=guid, slot=slot)
    move = row.on_conflict_do_update(index_elements=list(target.primary_key), set_={"slot": slot})
    with savepoint(database) as rollback:
        execute(database, stale)
        if execute(database, move).rowcount != 1:
            rollback()
            return False
    return True


def remove(database, role_id, array, guid, slot):
    """Only clear the position if the expected card is still present."""
    deleted = delete(Placement.__table__).where(
        Placement.character_id == role_id,
        Placement.array_idx == array,
        Placement.card_guid == guid,
        Placement.slot == slot,
    )
    return execute(database, deleted).rowcount == 1
