"""Persist the temporary event wallet and per-offer counts by character and version."""

from sqlalchemy import CheckConstraint, ForeignKey, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class TokenWallet(Base):
    """Store available coins and the total bought during one event."""

    __tablename__ = "global_token_shop_wallet"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    coins: Mapped[int] = mapped_column(CheckConstraint("coins >= 0"))
    purchased: Mapped[int] = mapped_column(CheckConstraint("purchased >= 0"))


class TokenCount(Base):
    """Use the catalog save index to group purchases for the current event."""

    __tablename__ = "global_token_shop_counts"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    save_index: Mapped[int] = mapped_column(primary_key=True)
    purchased: Mapped[int] = mapped_column(CheckConstraint("purchased > 0"))


TOKEN_WALLET_SCHEMA = create_table(TokenWallet)
TOKEN_COUNT_SCHEMA = create_table(TokenCount)


def wallet(database, role_id, version):
    """Read the event coin balance and total purchased, both initially zero."""
    row = TokenWallet
    query = select(row.coins, row.purchased).where(row.character_id == role_id, row.version == version)
    result = execute(database, query).fetchone()
    return tuple(result) if result is not None else (0, 0)


def save_wallet(database, role_id, version, coins, purchased):
    """Save both counters before the event purchase commits."""
    values = {"coins": coins, "purchased": purchased}
    row = insert(TokenWallet).values(character_id=role_id, version=version, **values)
    statement = row.on_conflict_do_update(index_elements=[TokenWallet.character_id, TokenWallet.version], set_=values)
    change_one(database, statement, "Could not save the token shop wallet")


def counts(database, role_id, version, *, index=None):
    """Read either the whole event history or one saved offer counter."""
    row = TokenCount
    query = select(row.save_index, row.purchased).where(row.character_id == role_id, row.version == version)
    if index is not None:
        query = query.where(row.save_index == index)
    return dict(execute(database, query).fetchall())


def save_count(database, role_id, version, index, purchased):
    """Abort the whole purchase when the item counter cannot be recorded."""
    row = insert(TokenCount).values(character_id=role_id, version=version, save_index=index, purchased=purchased)
    statement = row.on_conflict_do_update(
        index_elements=[TokenCount.character_id, TokenCount.version, TokenCount.save_index],
        set_={"purchased": purchased},
    )
    change_one(database, statement, "Could not save the token shop purchase count")
