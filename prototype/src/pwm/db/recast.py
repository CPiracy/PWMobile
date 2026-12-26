"""Store equipment recast candidates and applied attributes."""

from sqlalchemy import CheckConstraint, ForeignKey, delete, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, execute, upsert


class PendingRecast(Base):
    """One paid candidate for a selected character and equipment instance."""

    __tablename__ = "global_pending_recast"
    character_id: Mapped[int] = mapped_column(
        ForeignKey("global_roles.character_id", ondelete="CASCADE"), primary_key=True
    )
    guid: Mapped[int] = mapped_column(CheckConstraint("guid > 0"))
    attribute: Mapped[int] = mapped_column(CheckConstraint("attribute IN (7, 10)"))
    value: Mapped[int] = mapped_column(CheckConstraint("value > 0"))


class RecastAttribute(Base):
    """The committed attribute follows the physical equipment GUID."""

    __tablename__ = "global_recast_attribute"
    guid: Mapped[int] = mapped_column(CheckConstraint("guid > 0"), primary_key=True)
    attribute: Mapped[int] = mapped_column(CheckConstraint("attribute IN (7, 10)"))
    value: Mapped[int] = mapped_column(CheckConstraint("value > 0"))


def pending(database, role_id):
    """Load the selected role's paid preview."""
    return execute(
        database,
        select(PendingRecast.guid, PendingRecast.attribute, PendingRecast.value).where(
            PendingRecast.character_id == role_id
        ),
    ).fetchone()


def attributes(database, guids):
    """Read applied attributes for the supplied equipment GUIDs."""
    if not guids:
        return {}
    rows = execute(
        database,
        select(RecastAttribute.guid, RecastAttribute.attribute, RecastAttribute.value).where(
            RecastAttribute.guid.in_(guids)
        ),
    )
    return {guid: (attribute, value) for guid, attribute, value in rows}


def save_preview(database, role_id, guid, attribute, value):
    """Associate the generated candidate with the paid item operation."""
    row = upsert(database, PendingRecast).values(character_id=role_id, guid=guid, attribute=attribute, value=value)
    row = row.on_conflict_do_update(
        index_elements=[PendingRecast.character_id], set_={"guid": guid, "attribute": attribute, "value": value}
    )
    change_one(database, row, "Could not save equipment recast preview")


def apply_preview(database, role_id, candidate):
    """Replace the item's additional attribute and consume the candidate."""
    guid, attribute, value = candidate
    row = upsert(database, RecastAttribute).values(guid=guid, attribute=attribute, value=value)
    row = row.on_conflict_do_update(
        index_elements=[RecastAttribute.guid], set_={"attribute": attribute, "value": value}
    )
    change_one(database, row, "Could not apply equipment recast")
    change_one(
        database,
        delete(PendingRecast).where(PendingRecast.character_id == role_id, PendingRecast.guid == guid),
        "Could not consume equipment recast preview",
    )
