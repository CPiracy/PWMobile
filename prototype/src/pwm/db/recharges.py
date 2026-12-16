"""Persist checkout order and claim state for the isolated recharge exercise."""

from sqlalchemy import REAL, CheckConstraint, ForeignKey, Text, func, insert, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import change_one, create_table, execute, named, run_ddl, table_columns
from pwm.db.roles import Role


class RechargeOrder(Base):
    """Snapshot the product and credit on creation and record the first settlement."""

    __tablename__ = "lab_test_recharges"
    __table_args__ = (CheckConstraint("(state = 'confirmed') = (balance_after IS NOT NULL)"),)

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    order_id: Mapped[str] = mapped_column(Text, primary_key=True)
    product: Mapped[str] = mapped_column(Text)
    amount: Mapped[int] = mapped_column(CheckConstraint("amount > 0"))
    state: Mapped[str] = mapped_column(Text, CheckConstraint("state IN ('pending', 'cancelled', 'confirmed')"))
    balance_after: Mapped[int | None] = mapped_column(CheckConstraint("balance_after >= amount"))
    first_bonus: Mapped[int] = mapped_column(CheckConstraint("first_bonus >= 0"), server_default="0")
    balance_after_refund: Mapped[int | None] = mapped_column(
        CheckConstraint("balance_after_refund IS NULL OR (balance_after_refund >= 0 AND state = 'confirmed')")
    )
    confirmed_at: Mapped[float | None] = mapped_column(REAL)


class WeeklyClaim(Base):
    """Keep one reward claim per account and week, including all its characters."""

    __tablename__ = "lab_test_recharge_weekly_claims"

    account_id: Mapped[str] = mapped_column(Text, primary_key=True)
    week_start: Mapped[int] = mapped_column(primary_key=True)
    tab_id: Mapped[int] = mapped_column(CheckConstraint("tab_id > 0"))


TEST_RECHARGE_SCHEMA = create_table(RechargeOrder)
WEEKLY_REWARD_SCHEMA = create_table(WeeklyClaim)


def create_test_recharge_schema(database):
    """Initialize checkout storage and preserve receipts from older profiles.

    Args:
        database: SQLite connection in the caller's schema transaction.
    """
    run_ddl(database, TEST_RECHARGE_SCHEMA)
    columns = table_columns(database, RechargeOrder.__tablename__)
    if "first_bonus" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE lab_test_recharges ADD COLUMN first_bonus INTEGER NOT NULL DEFAULT 0 CHECK (first_bonus >= 0)
        """,
        )
    if "balance_after_refund" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE lab_test_recharges ADD COLUMN balance_after_refund INTEGER
                CHECK (balance_after_refund IS NULL OR (balance_after_refund >= 0 AND state = 'confirmed'))
        """,
        )
    if "confirmed_at" not in columns:
        run_ddl(database, "ALTER TABLE lab_test_recharges ADD COLUMN confirmed_at REAL")


def weekly_snapshot(database, account_id, week, next_week, limit):
    """Exclude refunded credits and use the confirmation date for the weekly subtotal."""
    tab = (
        select(WeeklyClaim.tab_id)
        .where(WeeklyClaim.account_id == account_id, WeeklyClaim.week_start == week)
        .scalar_subquery()
    )
    order = RechargeOrder
    total = func.sum(func.min(order.amount, limit))
    weekly = total.filter(order.confirmed_at >= week, order.confirmed_at < next_week)
    snapshot = (
        select(
            func.coalesce(tab, 0), func.min(func.coalesce(total, 0), limit), func.min(func.coalesce(weekly, 0), limit)
        )
        .select_from(order)
        .join(Character, Character.id == order.character_id)
        .where(Character.account_id == account_id, order.state == "confirmed", order.balance_after_refund.is_(None))
    )
    return tuple(execute(database, snapshot).fetchone())


def claim_week(database, account_id, week, tab):
    """Record the selected tab in the same transaction as the reward."""
    row = insert(WeeklyClaim).values(account_id=account_id, week_start=week, tab_id=tab)
    change_one(database, row, "Could not save the test recharge weekly reward")


def _key(role_id, order_id):
    """Identify a single order by its issuing role and request identifier."""
    return (RechargeOrder.character_id == role_id) & (RechargeOrder.order_id == order_id)


def order(database, role_id, order_id):
    """Read the recorded amounts for a retry without consulting the product profile."""
    row = RechargeOrder
    statement = select(
        row.order_id, row.product, row.amount, row.state, row.balance_after, row.first_bonus, row.balance_after_refund
    ).where(_key(role_id, order_id))
    return named(database, statement).fetchone()


def start(database, role_id, order_id, product, amount):
    """Create one pending order without altering the wallet."""
    row = insert(RechargeOrder).values(
        character_id=role_id, order_id=order_id, product=product, amount=amount, state="pending"
    )
    change_one(database, row, "Could not save test recharge order")


def has_confirmed(database, account_id):
    """A later refund does not restore eligibility for the first bonus."""
    row = (
        select(RechargeOrder.order_id)
        .join(Character, Character.id == RechargeOrder.character_id)
        .where(Character.account_id == account_id, RechargeOrder.state == "confirmed")
        .limit(1)
    )
    return execute(database, row).fetchone() is not None


def finalize(database, role_id, order_id, state, balance, first_bonus, confirmed_at):
    """Allow a single confirmation or cancellation of a pending order."""
    statement = (
        update(RechargeOrder.__table__)
        .where(_key(role_id, order_id), RechargeOrder.state == "pending")
        .values(state=state, balance_after=balance, first_bonus=first_bonus, confirmed_at=confirmed_at)
    )
    change_one(database, statement, "Could not finalize test recharge order")


def refund(database, role_id, order_id, balance):
    """Save a single refund in the same transaction as the wallet deduction."""
    statement = (
        update(RechargeOrder.__table__)
        .where(
            _key(role_id, order_id), RechargeOrder.state == "confirmed", RechargeOrder.balance_after_refund.is_(None)
        )
        .values(balance_after_refund=balance)
    )
    change_one(database, statement, "Could not save test recharge refund")
