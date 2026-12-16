"""Persist the original terms of synthetic auctions on the world's SQLite connection."""

from sqlalchemy import CheckConstraint, ForeignKey, insert, or_, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role

DEFAULT_COMMISSION_BPS = 1000
MAX_BID_CREDITS = 2**31 - 1


class BidLot(Base):
    """Lot with one outstanding hold or a closed settlement."""

    __tablename__ = "lab_auction_bid_lots"
    __table_args__ = (
        CheckConstraint("guild_id > 0"),
        CheckConstraint(
            f"(bidder_id IS NULL AND amount = 0) OR (bidder_id IS NOT NULL AND amount BETWEEN 1 AND {MAX_BID_CREDITS})"
        ),
        CheckConstraint("closed_at IS NULL OR bidder_id IS NULL"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id))
    expires_at: Mapped[int]
    opens_at: Mapped[int] = mapped_column(server_default="0")
    bidder_id: Mapped[int | None] = mapped_column(ForeignKey(Role.character_id))
    amount: Mapped[int] = mapped_column(server_default="0")
    closed_at: Mapped[int | None]
    guild_id: Mapped[int | None]


class BidDelivery(Base):
    """Item delivery with a rate used only for shared event proceeds."""

    __tablename__ = "lab_auction_bid_deliveries"
    __table_args__ = (
        CheckConstraint("item_id BETWEEN 1 AND 2147483647"),
        CheckConstraint(f"price BETWEEN 0 AND {MAX_BID_CREDITS}"),
        CheckConstraint("(recipient_id IS NULL) = (price IS NULL)"),
        CheckConstraint("commission_bps BETWEEN 0 AND 10000"),
    )

    lot_id: Mapped[int] = mapped_column(ForeignKey(BidLot.id, ondelete="CASCADE"), primary_key=True)
    item_id: Mapped[int]
    sack_guid: Mapped[int | None]
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey(Role.character_id))
    price: Mapped[int | None]
    commission_bps: Mapped[int] = mapped_column(server_default=str(DEFAULT_COMMISSION_BPS))


_TABLES = tuple(create_table(record) for record in (BidLot, BidDelivery))


def hold_delivery(database, lot_id, item_id, *, sack_guid=None, commission_bps=DEFAULT_COMMISSION_BPS):
    """Save an auction item and its original shared-proceeds rate.

    Args:
        database: Existing bid transaction.
        lot_id: Newly created lot.
        item_id: Catalog item to deliver on settlement.
        sack_guid: Original sack identity, when applicable.
        commission_bps: Charge on shared proceeds in hundredths of one percent.

    Raises:
        sqlite3.IntegrityError: The hold could not be recorded.
    """
    change_one(
        database,
        insert(BidDelivery).values(lot_id=lot_id, item_id=item_id, sack_guid=sack_guid, commission_bps=commission_bps),
        "Could not save auction bid delivery",
    )


def settlement_lot(database, lot_id, now, owner_id):
    """Read the hold and frozen terms before closing a lot.

    Args:
        database: Connection holding the write lock.
        lot_id: Requested auction.
        now: Time sampled after taking the lock.
        owner_id: Seller requesting early cancellation, if any.

    Returns:
        Open lot and optional delivery, or None when not eligible for closure.
    """
    return execute(
        database,
        select(
            BidLot.owner_id,
            BidLot.expires_at,
            BidLot.bidder_id,
            BidLot.amount,
            BidDelivery.item_id,
            BidLot.guild_id,
            BidDelivery.sack_guid,
            BidDelivery.commission_bps,
        )
        .outerjoin(BidDelivery, BidLot.id == BidDelivery.lot_id)
        .where(
            BidLot.id == lot_id, BidLot.closed_at.is_(None), or_(BidLot.expires_at <= now, BidLot.owner_id == owner_id)
        ),
    ).fetchone()


def initialize_bids(database):
    """Create missing bid tables and retain historical terms for pending lots.

    Args:
        database: Existing SQLite connection during world initialization.
    """
    for ddl in _TABLES:
        database.execute(ddl)
    columns = {row[1] for row in database.execute("PRAGMA table_info(lab_auction_bid_lots)")}
    if "guild_id" not in columns:
        database.execute("ALTER TABLE lab_auction_bid_lots ADD COLUMN guild_id INTEGER CHECK (guild_id > 0)")
    if "opens_at" not in columns:
        database.execute("ALTER TABLE lab_auction_bid_lots ADD COLUMN opens_at INTEGER NOT NULL DEFAULT 0")
    columns = {row[1] for row in database.execute("PRAGMA table_info(lab_auction_bid_deliveries)")}
    if "sack_guid" not in columns:
        database.execute("ALTER TABLE lab_auction_bid_deliveries ADD COLUMN sack_guid INTEGER")
    if "commission_bps" not in columns:
        database.execute(
            "ALTER TABLE lab_auction_bid_deliveries ADD COLUMN commission_bps INTEGER NOT NULL "
            f"DEFAULT {DEFAULT_COMMISSION_BPS} CHECK (commission_bps BETWEEN 0 AND 10000)"
        )
