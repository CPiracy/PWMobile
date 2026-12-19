"""Balances scoped by character and currency."""

from sqlalchemy import CheckConstraint, ForeignKey, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Wallet(Base):
    """One explicit balance, including zero, overriding the world's starting grant."""

    __tablename__ = "global_wallet"
    __table_args__ = (CheckConstraint("balance >= 0"),)

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    currency_type: Mapped[int] = mapped_column(primary_key=True)
    balance: Mapped[int]


WALLET_SCHEMA = create_table(Wallet)


def exceeds_limit(database, currency, maximum):
    """Check for a stored value outside the range of the corresponding client field."""
    query = select(Wallet.character_id).where(Wallet.currency_type == currency, Wallet.balance > maximum).limit(1)
    return execute(database, query).fetchone() is not None


def wallet_balance(database, role_id, currency, default):
    """Use the configured balance only until the first change for this role and currency."""
    query = select(Wallet.balance).where(Wallet.character_id == role_id, Wallet.currency_type == currency)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else default


def save_wallet_balance(database, role_id, currency, balance):
    """Persist the balance alongside the caller's goods and receipts.

    Args:
        database: Current unit of work.
        role_id: Owner of the wallet.
        currency: Currency identifier.
        balance: Final balance, including zero.

    Raises:
        pwm.db.errors.IntegrityError: The balance could not be stored.
    """
    row = insert(Wallet).values(character_id=role_id, currency_type=currency, balance=balance)
    statement = row.on_conflict_do_update(
        index_elements=[Wallet.character_id, Wallet.currency_type], set_={"balance": row.excluded.balance}
    )
    change_one(database, statement, "Could not save wallet balance")
