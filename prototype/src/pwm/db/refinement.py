"""Store the rank on the item GUID, independent of the current inventory slot."""

from sqlalchemy import CheckConstraint, insert, literal, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.equipment import Equipment
from pwm.db.inventory import BagStack
from pwm.db.query import add_column, change_one, create_table, execute, run_ddl, table_columns


class Refinement(Base):
    """Persist a positive rank for a single item instance."""

    __tablename__ = "lab_item_refinements"

    guid: Mapped[int] = mapped_column(CheckConstraint("guid > 0"), primary_key=True)
    level: Mapped[int] = mapped_column(CheckConstraint("level > 0"), server_default="1")


SCHEMA = create_table(Refinement)


def create_refinement_schema(database):
    """Upgrade original GUID markers to rank one inside the schema transaction."""
    run_ddl(database, SCHEMA)
    columns = table_columns(database, "lab_item_refinements")
    if "level" not in columns:
        add_column(database, Refinement.level)


def _ranks(pack, role_id, item_id, *, include_unranked=False):
    """Limit a rank lookup to eligible bound singletons owned by the character."""
    return (
        select(pack.guid, Refinement.level)
        .select_from(pack)
        .join(Refinement, pack.guid == Refinement.guid, isouter=include_unranked)
        .where(pack.character_id == role_id, pack.item_id == item_id, pack.bound == 1, pack.quantity == 1)
    )


def refinement_levels(database, role_id, item_id, *, include_unranked=False):
    """Read the ranks of eligible items in the backpack and equipped slots.

    Args:
        database: Open game database connection.
        role_id: Current character.
        item_id: Catalog item to inspect.
        include_unranked: Include owned, bound equipment that can receive its first rank.

    Returns:
        Ranks indexed by item GUID, with None for included unranked items.
    """
    query = _ranks(BagStack, role_id, item_id, include_unranked=include_unranked).union_all(
        _ranks(Equipment, role_id, item_id, include_unranked=include_unranked)
    )
    return dict(execute(database, query).fetchall())


def transfer_candidates(database, role_id, item_id, source_guid, destination_guid):
    """Read both backpack ranks, including eligible unranked items."""
    query = _ranks(BagStack, role_id, item_id, include_unranked=True).where(
        BagStack.guid.in_((source_guid, destination_guid))
    )
    return dict(execute(database, query).fetchall())


def move_rank(database, source_guid, destination_guid):
    """Move exactly one rank to a different validated item GUID."""
    statement = update(Refinement).where(Refinement.guid == source_guid).values(guid=destination_guid)
    change_one(database, statement, "Could not move refinement")


def owned_item(database, role_id, guid, backpack, equipment):
    """Read the pack, slot, item and current level for one owned GUID."""

    def from_pack(pack, number):
        """Include unranked items as eligible first-time refinements."""
        return (
            select(literal(number), pack.slot, pack.item_id, pack.bound, pack.quantity, Refinement.level)
            .select_from(pack)
            .outerjoin(Refinement, pack.guid == Refinement.guid)
            .where(pack.character_id == role_id, pack.guid == guid)
        )

    query = from_pack(BagStack, backpack).union_all(from_pack(Equipment, equipment))
    return execute(database, query).fetchone()


def save_next_level(database, guid, level):
    """Write the next rank only if the expected current rank still matches."""
    if level:
        statement = update(Refinement).where(Refinement.guid == guid, Refinement.level == level).values(level=level + 1)
    else:
        statement = insert(Refinement).values(guid=guid, level=1)
    change_one(database, statement, "Could not save refinement")
