"""Persist character-scoped chat energy and daily grant receipts."""

from sqlalchemy import CheckConstraint, ForeignKey, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, execute, upsert
from pwm.db.roles import Role
from pwm.db.schema import ensure_tables, migration
from pwm.db.transaction import ensure_write_transaction


class ChatEnergy(Base):
    """Explicit energy balance and the most recently consumed daily grant."""

    __tablename__ = "global_chat_energy"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    balance: Mapped[int] = mapped_column(CheckConstraint("balance >= 0"))
    last_daily_day: Mapped[int | None]


def ensure_schema(database):
    """Install the optional energy table without changing existing character balances.

    Args:
        database: Current schema transaction after the role table has been installed.
    """
    with migration(database):
        ensure_tables(database, ChatEnergy)


def _nonnegative(**values):
    """Reject energy inputs that are not nonnegative integers.

    Args:
        **values: Named energy amounts or limits to validate.

    Raises:
        ValueError: At least one value is negative or is not an integer.
    """
    for name, value in values.items():
        if type(value) is not int or value < 0:
            raise ValueError(f"{name} must be a nonnegative integer")


def _state(database, role_id, initial):
    """Read the explicit balance and last grant day, defaulting only before a first change.

    Args:
        database: Current storage transaction.
        role_id: Character whose energy is being accessed.
        initial: Configured initial energy if no state exists.

    Returns:
        Current balance and last consumed daily day, or None for the day before any grant.
    """
    query = select(ChatEnergy.balance, ChatEnergy.last_daily_day).where(ChatEnergy.character_id == role_id)
    row = execute(database, query).fetchone()
    return tuple(row) if row is not None else (initial, None)


def _write_state(database, role_id, initial):
    """Acquire the SQLite write lock before reading energy for an update.

    Args:
        database: Caller-owned SQLAlchemy session.
        role_id: Character whose energy is being updated.
        initial: Configured initial energy if no state exists.

    Returns:
        Balance and last consumed daily grant day in the write transaction.
    """
    ensure_write_transaction(database)
    return _state(database, role_id, initial)


def _save(database, role_id, amount, day):
    """Persist energy and the latest grant day in the caller's transaction.

    Args:
        database: Current write transaction.
        role_id: Owner of the energy.
        amount: Final nonnegative balance.
        day: Last consumed daily grant day or None.

    Raises:
        pwm.db.errors.IntegrityError: The balance could not be stored.
    """
    row = upsert(database, ChatEnergy).values(character_id=role_id, balance=amount, last_daily_day=day)
    statement = row.on_conflict_do_update(
        index_elements=[ChatEnergy.character_id],
        set_={"balance": row.excluded.balance, "last_daily_day": row.excluded.last_daily_day},
    )
    change_one(database, statement, "Could not save chat energy")


def balance(database, role_id: int, *, initial: int = 0) -> int:
    """Read the character's energy without creating a balance row.

    Args:
        database: Current storage transaction.
        role_id: Character whose balance is requested.
        initial: Configured energy before its first change.

    Returns:
        The current energy, including a stored zero.

    Raises:
        ValueError: The initial energy is invalid.
    """
    _nonnegative(initial=initial)
    return _state(database, role_id, initial)[0]


def spend(database, role_id: int, cost: int, *, initial: int = 0) -> bool:
    """Deduct the complete chat energy cost if enough energy is available.

    Args:
        database: Current write transaction.
        role_id: Character paying the cost.
        cost: Required energy, including zero for a free operation.
        initial: Configured energy before its first change.

    Returns:
        Whether the full cost was covered. A rejected or free spend leaves state unchanged.

    Raises:
        ValueError: The energy input is invalid.
    """
    _nonnegative(cost=cost, initial=initial)
    if cost == 0:
        return True
    current, day = _write_state(database, role_id, initial)
    if current < cost:
        return False
    _save(database, role_id, current - cost, day)
    return True


def credit(database, role_id: int, amount: int, *, limit: int, initial: int = 0) -> int:
    """Add energy up to the configured balance limit without reducing existing energy.

    Args:
        database: Current write transaction.
        role_id: Character receiving energy.
        amount: Requested energy grant.
        limit: Maximum balance for a new grant.
        initial: Configured energy before its first change.

    Returns:
        Actual energy added, possibly zero.

    Raises:
        ValueError: An energy input is invalid.
    """
    _nonnegative(amount=amount, limit=limit, initial=initial)
    if amount == 0:
        return 0
    current, day = _write_state(database, role_id, initial)
    added = min(amount, max(0, limit - current))
    if added:
        _save(database, role_id, current + added, day)
    return added


def grant_daily(database, role_id: int, day: int, amount: int, *, limit: int, initial: int = 0) -> int:
    """Consume a newer daily grant and add only the energy allowed by the limit.

    Args:
        database: Current write transaction.
        role_id: Character receiving energy.
        day: Integer world-day identifier supplied by the caller.
        amount: Requested daily energy grant.
        limit: Maximum balance for a new grant.
        initial: Configured energy before its first change.

    Returns:
        Actual energy added. A newer day is consumed even if the balance is full.

    Raises:
        ValueError: The day or an energy input is invalid.
    """
    _nonnegative(amount=amount, limit=limit, initial=initial)
    if type(day) is not int:
        raise ValueError("day must be an integer")
    current, previous_day = _write_state(database, role_id, initial)
    if previous_day is not None and day <= previous_day:
        return 0
    added = min(amount, max(0, limit - current))
    _save(database, role_id, current + added, day)
    return added
