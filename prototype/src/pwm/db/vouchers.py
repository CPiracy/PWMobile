"""Persist one immutable wallet receipt for each redeemed voucher digest."""

from sqlalchemy import CheckConstraint, Text, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, named


class VoucherReceipt(Base):
    """Retain the original receipt even after the code or character is retired."""

    __tablename__ = "lab_voucher_receipts"

    code_digest: Mapped[bytes] = mapped_column(primary_key=True)
    account_id: Mapped[str] = mapped_column(Text)
    character_id: Mapped[int]
    amount: Mapped[int] = mapped_column(CheckConstraint("amount > 0"))
    balance_after: Mapped[int] = mapped_column(CheckConstraint("balance_after >= amount"))


VOUCHER_SCHEMA = create_table(VoucherReceipt)


def receipt(database, digest):
    """Look up the recipient and amount without storing or logging the code."""
    row = VoucherReceipt
    query = select(row.account_id, row.character_id, row.amount, row.balance_after).where(row.code_digest == digest)
    return named(database, query).fetchone()


def record(database, digest, account_id, role_id, amount, balance):
    """Require the receipt to commit with the corresponding wallet credit."""
    row = insert(VoucherReceipt).values(
        code_digest=digest, account_id=account_id, character_id=role_id, amount=amount, balance_after=balance
    )
    change_one(database, row, "Could not save voucher receipt")
