"""Store wardrobe ownership, selection, visibility and permanent colors."""

from sqlalchemy import ForeignKey, ForeignKeyConstraint, delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Outfit(Base):
    """One owned outfit per character and fashion entry."""

    __tablename__ = "global_costumes"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    fashion_id: Mapped[int] = mapped_column(primary_key=True)


class Selection(Base):
    """Wear exactly one owned outfit."""

    __tablename__ = "global_costume_selection"
    __table_args__ = (
        ForeignKeyConstraint(
            ("character_id", "fashion_id"), (Outfit.character_id, Outfit.fashion_id), ondelete="CASCADE"
        ),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    fashion_id: Mapped[int]


class Hidden(Base):
    """Store only an explicit request to hide the selected outfit."""

    __tablename__ = "global_costume_hidden"

    character_id: Mapped[int] = mapped_column(ForeignKey(Selection.character_id, ondelete="CASCADE"), primary_key=True)


class Dye(Base):
    """A permanent color follows the owned outfit across selection changes."""

    __tablename__ = "global_costume_dye"
    __table_args__ = (
        ForeignKeyConstraint(
            ("character_id", "fashion_id"), (Outfit.character_id, Outfit.fashion_id), ondelete="CASCADE"
        ),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    fashion_id: Mapped[int] = mapped_column(primary_key=True)
    color_index: Mapped[int]


COSTUME_SCHEMA = create_table(Outfit)
COSTUME_SELECTION_SCHEMA = create_table(Selection)
COSTUME_HIDDEN_SCHEMA = create_table(Hidden)
COSTUME_DYE_SCHEMA = create_table(Dye)


def unlock_costume(database, role_id, fashion_id):
    """Grant an outfit only once in the item use transaction."""
    row = insert(Outfit).values(character_id=role_id, fashion_id=fashion_id)
    return (
        execute(database, row.on_conflict_do_nothing(index_elements=[Outfit.character_id, Outfit.fashion_id])).rowcount
        == 1
    )


def equip_costume(database, role_id, fashion_id):
    """Return the visibility of the selected outfit, or None if ownership is missing."""
    owned = select(Outfit.character_id, Outfit.fashion_id).where(
        Outfit.character_id == role_id, Outfit.fashion_id == fashion_id
    )
    row = insert(Selection.__table__).from_select(["character_id", "fashion_id"], owned)
    statement = row.on_conflict_do_update(
        index_elements=[Selection.character_id], set_={"fashion_id": row.excluded.fashion_id}
    )
    return costume_shown(database, role_id) if execute(database, statement).rowcount == 1 else None


def costume_shown(database, role_id):
    """Check that the current selection has not been hidden."""
    return execute(database, select(Hidden.character_id).where(Hidden.character_id == role_id)).fetchone() is None


def costume_color(database, role_id, fashion_id):
    """Read the selected color for the outfit or None if it has no dye."""
    query = select(Dye.color_index).where(Dye.character_id == role_id, Dye.fashion_id == fashion_id)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def owned_color(database, role_id, fashion_id, *, profession, sex):
    """Distinguish owning an undyed outfit from not owning an eligible outfit."""
    query = (
        select(Dye.color_index)
        .select_from(Outfit)
        .join(Role, Role.character_id == Outfit.character_id)
        .outerjoin(Dye)
        .where(
            Outfit.character_id == role_id,
            Outfit.fashion_id == fashion_id,
            Role.profession == profession,
            Role.sex == sex,
        )
    )
    return execute(database, query).fetchone()


def eligible_selection(database, role_id, fashion_id, *, profession, sex):
    """Check eligibility and the absence of a permanent dye before spending materials."""
    dyed = select(Dye.character_id).where(Dye.character_id == role_id, Dye.fashion_id == fashion_id).exists()
    query = (
        select(Selection.character_id)
        .join(Role, Role.character_id == Selection.character_id)
        .where(
            Selection.character_id == role_id,
            Selection.fashion_id == fashion_id,
            Role.profession == profession,
            Role.sex == sex,
            ~dyed,
        )
    )
    return execute(database, query).fetchone() is not None


def save_dye(database, role_id, fashion_id, color):
    """Require the permanent color to be saved along with the spent materials."""
    statement = insert(Dye).values(character_id=role_id, fashion_id=fashion_id, color_index=color)
    change_one(database, statement, "Could not save the selected costume color")


def toggle_costume(database, role_id):
    """Change visibility for a selected costume, leaving unselected wardrobes unchanged."""
    selected = execute(database, select(Selection.fashion_id).where(Selection.character_id == role_id)).fetchone()
    if selected is None:
        return None
    shown = not costume_shown(database, role_id)
    statement = (
        delete(Hidden).where(Hidden.character_id == role_id) if shown else insert(Hidden).values(character_id=role_id)
    )
    change_one(database, statement, "Could not save outfit visibility")
    return selected[0], shown


def load_costumes(database, role_id):
    """Read all owned outfits, their colors and the visible selection in a single snapshot."""
    query = (
        select(
            Outfit.fashion_id, Selection.fashion_id == Outfit.fashion_id, Hidden.character_id.is_(None), Dye.color_index
        )
        .select_from(Outfit)
        .outerjoin(Selection, Selection.character_id == Outfit.character_id)
        .outerjoin(Hidden, Hidden.character_id == Outfit.character_id)
        .outerjoin(Dye, (Dye.character_id == Outfit.character_id) & (Dye.fashion_id == Outfit.fashion_id))
        .where(Outfit.character_id == role_id)
        .order_by(Outfit.fashion_id)
    )
    rows = execute(database, query).fetchall()
    selected, shown = next(((fashion_id, bool(visible)) for fashion_id, worn, visible, _ in rows if worn), (-1, False))
    return {fashion_id: color for fashion_id, _, _, color in rows}, selected, shown
