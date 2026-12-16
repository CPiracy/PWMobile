"""SQLAlchemy-owned purchase transaction for Riverside Market listings."""

from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    """Read mappings for tables still created by initialize_market."""


class MarketRecord(Base):
    """Market ownership and available sales quota."""

    __tablename__ = "global_markets"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int]
    quota: Mapped[int]
    closed: Mapped[int]


class LotRecord(Base):
    """A seller's listing, distinct from the original bag stack."""

    __tablename__ = "global_market_lots"

    id: Mapped[int] = mapped_column(primary_key=True)
    market_id: Mapped[int]
    source_guid: Mapped[int]
    item_id: Mapped[int]
    quantity: Mapped[int]
    unit_price: Mapped[int]
    currency: Mapped[int]
    quota: Mapped[int]
    listed: Mapped[int]


@contextmanager
def sale_transaction(engine, market_id, lot_id):
    """Lock a listing before reading it and share the transaction with the legacy writers.

    Args:
        engine: SQLite engine for the current world.
        market_id: Market selected by the buyer.
        lot_id: Database identifier of the requested listing.

    Yields:
        The borrowed DBAPI connection and the active market and listing, if found.
        The caller must not close or commit the borrowed connection.
    """
    with Session(engine) as session, session.begin():
        connection = session.connection()
        connection.exec_driver_sql("BEGIN IMMEDIATE")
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
        yield connection.connection.driver_connection, listing
