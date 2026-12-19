"""Persist player stalls, reserved lots and the seller's settlement ledger."""

from contextlib import contextmanager

from sqlalchemy import CheckConstraint, ForeignKey, insert, select, text, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db import resale
from pwm.db.accounts import Base
from pwm.db.query import (
    add_column,
    change_one,
    create_index,
    create_table,
    execute,
    insert_key,
    partial_index,
    run_ddl,
    table_columns,
)
from pwm.db.roles import Role
from pwm.db.transaction import transaction


class MarketRecord(Base):
    """One opening of a stand, with the remaining quota carried to its successor."""

    __tablename__ = "global_markets"
    __table_args__ = (
        CheckConstraint("quota >= 0 AND quota_max >= quota"),
        CheckConstraint("closed IN (0, 1)"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    name: Mapped[str]
    quota: Mapped[int]
    quota_max: Mapped[int]
    closed: Mapped[int] = mapped_column(server_default="0")


_ACTIVE_OWNER = partial_index(
    "global_market_active_owner", MarketRecord.owner_id, unique=True, where=MarketRecord.closed == 0
)


class LotRecord(Base):
    """A seller's listing, distinct from the original bag stack."""

    __tablename__ = "global_market_lots"
    __table_args__ = (
        CheckConstraint("quantity > 0 AND unit_price > 0 AND quota > 0"),
        CheckConstraint("listed IN (0, 1)"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    market_id: Mapped[int] = mapped_column(ForeignKey(MarketRecord.id, ondelete="CASCADE"))
    source_guid: Mapped[int]
    item_id: Mapped[int]
    quantity: Mapped[int]
    unit_price: Mapped[int]
    currency: Mapped[int]
    quota: Mapped[int]
    listed_at: Mapped[int]
    listed: Mapped[int] = mapped_column(server_default="1")


class DealRecord(Base):
    """Final price and payment schedule for a single transferred lot."""

    __tablename__ = "global_market_deals"
    __table_args__ = (
        CheckConstraint("total > 0 AND proceeds > 0 AND proceeds <= total"),
        CheckConstraint("approved_at >= bought_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lot_id: Mapped[int] = mapped_column(ForeignKey(LotRecord.id, ondelete="CASCADE"), unique=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    total: Mapped[int]
    proceeds: Mapped[int]
    bought_at: Mapped[int]
    approval_due: Mapped[int]
    approved_at: Mapped[int | None]


_TABLES = tuple(create_table(model) for model in (MarketRecord, LotRecord, DealRecord))
_MARKETS = select(
    MarketRecord.id, MarketRecord.owner_id, MarketRecord.name, MarketRecord.quota, MarketRecord.quota_max
).where(MarketRecord.closed == 0)
_LOTS = select(
    LotRecord.id,
    LotRecord.market_id,
    LotRecord.source_guid,
    LotRecord.item_id,
    LotRecord.quantity,
    LotRecord.unit_price,
    LotRecord.currency,
    LotRecord.quota,
    LotRecord.listed_at,
).where(LotRecord.listed == 1)


def initialize_market(database):
    """Retain pending payouts when upgrading a market without approval dates."""
    run_ddl(database, resale.SCHEMA)
    for ddl in _TABLES:
        run_ddl(database, ddl)
    run_ddl(database, create_index(_ACTIVE_OWNER))
    if "approval_due" not in table_columns(database, "global_market_deals"):
        add_column(database, DealRecord.approval_due, legacy_default=text("0"))
    resale.allow_relisting(database, LotRecord.__tablename__, DealRecord.__tablename__)


def open_owner(database, market_id):
    """Find the current owner of a visible stand."""
    row = execute(
        database, select(MarketRecord.owner_id).where(MarketRecord.id == market_id, MarketRecord.closed == 0)
    ).fetchone()
    return row[0] if row is not None else None


def open_markets(database):
    """List visible stands in opening order."""
    return execute(database, _MARKETS.order_by(MarketRecord.id))


def for_owner(database, owner_id):
    """Return the owner's only open stand, if present."""
    return execute(database, _MARKETS.where(MarketRecord.owner_id == owner_id)).fetchone()


def for_visit(database, market_id):
    """Return the exact stand targeted by a visitor."""
    return execute(database, _MARKETS.where(MarketRecord.id == market_id)).fetchone()


def market_quota(database, owner_id, initial):
    """Keep the original quota across closures, including a zero balance."""
    query = (
        select(MarketRecord.quota, MarketRecord.quota_max)
        .where(MarketRecord.owner_id == owner_id)
        .order_by(MarketRecord.id.desc())
        .limit(1)
    )
    row = execute(database, query).fetchone()
    return tuple(row) if row is not None else (initial, initial)


def open_market(database, owner_id, name, quota, maximum):
    """Record the new opening and return its public identity."""
    query = insert(MarketRecord).values(owner_id=owner_id, name=name, quota=quota, quota_max=maximum)
    return insert_key(database, query, "Could not open market")


def close_market(database, market_id):
    """Retire the stand after returning unsold listings."""
    query = update(MarketRecord).where(MarketRecord.id == market_id, MarketRecord.closed == 0).values(closed=1)
    change_one(database, query, "Could not close market")


def load_lots(database, market_id):
    """List unsold items in their original order."""
    return execute(database, _LOTS.where(LotRecord.market_id == market_id).order_by(LotRecord.id))


def active_lot(database, lot_id):
    """Return a single lot while it is available."""
    return execute(database, _LOTS.where(LotRecord.id == lot_id)).fetchone()


def list_stack(database, market_id, source_guid, item_id, quantity, unit_price, currency, quota, now):
    """Move the entire reserved stack into a new listing."""
    query = insert(LotRecord).values(
        market_id=market_id,
        source_guid=source_guid,
        item_id=item_id,
        quantity=quantity,
        unit_price=unit_price,
        currency=currency,
        quota=quota,
        listed_at=now,
    )
    return insert_key(database, query, "Could not reserve market lot")


def withdraw_lot(database, lot_id):
    """Stop repeated purchases or duplicate returns."""
    query = update(LotRecord).where(LotRecord.id == lot_id, LotRecord.listed == 1).values(listed=0)
    change_one(database, query, "Could not withdraw market lot")


def record_sale(database, lot, buyer_id, total, proceeds, now, due):
    """Consume the stand's quota and open exactly one settlement."""
    withdraw_lot(database, lot.id)
    reduction = (
        update(MarketRecord)
        .where(MarketRecord.id == lot.market_id, MarketRecord.closed == 0, MarketRecord.quota >= lot.quota)
        .values(quota=MarketRecord.quota - lot.quota)
    )
    change_one(database, reduction, "Could not consume market quota")
    query = insert(DealRecord).values(
        lot_id=lot.id, buyer_id=buyer_id, total=total, proceeds=proceeds, bought_at=now, approval_due=due
    )
    return insert_key(database, query, "Could not record market deal")


def load_deals(database, market_id):
    """Read recent sales first, including closed stands."""
    query = (
        select(
            DealRecord.id,
            DealRecord.lot_id,
            DealRecord.buyer_id,
            DealRecord.total,
            DealRecord.proceeds,
            DealRecord.bought_at,
            DealRecord.approved_at,
            LotRecord.item_id,
            LotRecord.unit_price,
            LotRecord.currency,
            LotRecord.quantity,
        )
        .join(LotRecord)
        .where(LotRecord.market_id == market_id)
        .order_by(DealRecord.id.desc())
    )
    return execute(database, query)


def _due(now):
    """Select sales awaiting payout whose approval delay has elapsed.

    Args:
        now: Current world time in seconds.

    Returns:
        Time and approval predicates shared by the read and claim operations.
    """
    return DealRecord.approved_at.is_(None), DealRecord.approval_due <= now, DealRecord.bought_at <= now


def due_deals(database, now):
    """Return pending sales eligible for automatic settlement."""
    query = select(DealRecord.id).where(*_due(now)).order_by(DealRecord.approval_due, DealRecord.id)
    return [row[0] for row in execute(database, query)]


def take_payout(database, deal_id, now):
    """Mark a matured sale paid before creating the corresponding mail in this transaction."""
    query = (
        select(DealRecord.lot_id, DealRecord.proceeds, MarketRecord.owner_id)
        .select_from(DealRecord)
        .join(LotRecord)
        .join(MarketRecord)
        .where(DealRecord.id == deal_id, *_due(now))
    )
    row = execute(database, query).fetchone()
    if row is None:
        return None
    payment = update(DealRecord).where(DealRecord.id == deal_id, *_due(now)).values(approved_at=now)
    return row if execute(database, payment).rowcount == 1 else None


@contextmanager
def sale_transaction(engine, market_id, lot_id):
    """Lock a listing before reading it and share the transaction with both deliveries.

    Args:
        engine: Account store or SQLAlchemy engine for this world.
        market_id: Market selected by the buyer.
        lot_id: Database identifier of the requested listing.

    Yields:
        The transaction session and the active market and listing, if found.
        The caller must not close or commit the borrowed connection.
    """
    with transaction(engine, write=True) as session:
        listing = session.execute(
            select(MarketRecord, LotRecord)
            .join(LotRecord, MarketRecord.id == LotRecord.market_id)
            .where(
                MarketRecord.id == market_id,
                MarketRecord.closed == 0,
                LotRecord.id == lot_id,
                LotRecord.listed == 1,
            )
        ).one_or_none()
        yield session, listing
