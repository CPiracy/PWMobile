"""Persist one personal supply board per world day, including paid milestones."""

from sqlalchemy import ForeignKey, Text, UniqueConstraint, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import execute, named, upsert
from pwm.db.roles import Role


class SupplyDay(Base):
    """An immutable enrollment and catalog identity with monotone progress."""

    __tablename__ = "global_guild_supply_days"
    __table_args__ = (UniqueConstraint("character_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    day: Mapped[int]
    membership: Mapped[str] = mapped_column(Text)
    catalog: Mapped[str] = mapped_column(Text)
    filled: Mapped[int]
    claimed: Mapped[int]


def current(database, role_id, day):
    """Read today's board without creating an attendance record.

    Args:
        database: Current world transaction.
        role_id: Character submitting a request.
        day: Current world day.

    Returns:
        The stored board or None before the first delivery.
    """
    return named(
        database, select(SupplyDay.__table__).where(SupplyDay.character_id == role_id, SupplyDay.day == day)
    ).fetchone()


def advance(database, previous, *, role_id, day, membership, catalog, filled, claimed):
    """Write progress once against the exact board used for the debit or claim.

    Args:
        database: Current write transaction.
        previous: Board at the start of the operation, if present.
        role_id: Delivering player.
        day: Reset interval in which the operation started.
        membership: Current guild enrollment key.
        catalog: Stable identity of the installed slots and rewards.
        filled: Updated set of completed slots encoded as bits.
        claimed: Highest paid milestone.

    Returns:
        Stable result ID, or None if another transaction won the race.
    """
    if previous is None:
        statement = (
            upsert(database, SupplyDay)
            .values(
                character_id=role_id, day=day, membership=membership, catalog=catalog, filled=filled, claimed=claimed
            )
            .on_conflict_do_nothing(index_elements=[SupplyDay.character_id, SupplyDay.day])
        )
    else:
        statement = (
            update(SupplyDay)
            .where(
                SupplyDay.id == previous["id"],
                SupplyDay.character_id == role_id,
                SupplyDay.day == day,
                SupplyDay.membership == membership,
                SupplyDay.catalog == catalog,
                SupplyDay.filled == previous["filled"],
                SupplyDay.claimed == previous["claimed"],
            )
            .values(filled=filled, claimed=claimed)
        )
    return execute(database, statement.returning(SupplyDay.id)).scalar_one_or_none()
