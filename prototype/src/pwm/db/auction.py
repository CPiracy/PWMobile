"""Persist the original terms of synthetic auctions on the world's SQLite connection."""

from sqlalchemy import CheckConstraint, ForeignKey, and_, bindparam, case, exists, func, insert, or_, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.errors import IntegrityError
from pwm.db.query import (
    add_column,
    change_one,
    create_table,
    execute,
    execute_many,
    insert_key,
    named,
    run_ddl,
    table_columns,
)
from pwm.db.roles import Role

DEFAULT_COMMISSION_BPS = 1000
MAX_BID_CREDITS = 2**31 - 1


class BidLot(Base):
    """Lot with one outstanding hold or a closed settlement."""

    __tablename__ = "lab_auction_bid_lots"
    __table_args__ = (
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
    guild_id: Mapped[int | None] = mapped_column(CheckConstraint("guild_id > 0"))


class BidDelivery(Base):
    """Item delivery with a rate used only for shared event proceeds."""

    __tablename__ = "lab_auction_bid_deliveries"
    __table_args__ = (
        CheckConstraint("item_id BETWEEN 1 AND 2147483647"),
        CheckConstraint(f"price BETWEEN 0 AND {MAX_BID_CREDITS}"),
        CheckConstraint("(recipient_id IS NULL) = (price IS NULL)"),
    )

    lot_id: Mapped[int] = mapped_column(ForeignKey(BidLot.id, ondelete="CASCADE"), primary_key=True)
    item_id: Mapped[int]
    sack_guid: Mapped[int | None]
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey(Role.character_id))
    price: Mapped[int | None]
    commission_bps: Mapped[int] = mapped_column(
        CheckConstraint("commission_bps BETWEEN 0 AND 10000"), server_default=str(DEFAULT_COMMISSION_BPS)
    )


class EventShare(Base):
    """Eligible participant and the actual payout drawn at settlement."""

    __tablename__ = "lab_auction_event_shares"

    lot_id: Mapped[int] = mapped_column(ForeignKey(BidDelivery.lot_id, ondelete="CASCADE"), primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id), primary_key=True)
    payout: Mapped[int | None] = mapped_column(CheckConstraint("payout >= 0"))


class EventReward(Base):
    """The recorded guild window and optional public auction for an event prize."""

    __tablename__ = "lab_auction_event_rewards"

    event_key: Mapped[str] = mapped_column(primary_key=True)
    lot_id: Mapped[int] = mapped_column(ForeignKey(BidDelivery.lot_id, ondelete="CASCADE"), unique=True)
    guild_id: Mapped[int]
    exclusive: Mapped[int] = mapped_column(CheckConstraint("exclusive IN (0,1)"))
    world_duration: Mapped[int] = mapped_column(CheckConstraint("world_duration > 0"))
    world_opens: Mapped[int]
    guild_until: Mapped[int]


_TABLES = tuple(create_table(record) for record in (BidLot, BidDelivery, EventShare, EventReward))


def hold_delivery(database, lot_id, item_id, *, sack_guid=None, commission_bps=DEFAULT_COMMISSION_BPS):
    """Save an auction item and its original shared-proceeds rate.

    Args:
        database: Existing bid transaction.
        lot_id: Newly created lot.
        item_id: Catalog item to deliver on settlement.
        sack_guid: Original sack identity, when applicable.
        commission_bps: Charge on shared proceeds in hundredths of one percent.

    Raises:
        pwm.db.errors.IntegrityError: The hold could not be recorded.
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
        database: Current session or connection during world initialization.
    """
    for ddl in _TABLES:
        run_ddl(database, ddl)
    columns = table_columns(database, BidLot.__tablename__)
    if "guild_id" not in columns:
        add_column(database, BidLot.guild_id)
    if "opens_at" not in columns:
        add_column(database, BidLot.opens_at)
    columns = table_columns(database, BidDelivery.__tablename__)
    if "sack_guid" not in columns:
        add_column(database, BidDelivery.sack_guid)
    if "commission_bps" not in columns:
        add_column(database, BidDelivery.commission_bps)

    if "payout" not in table_columns(database, EventShare.__tablename__):
        add_column(database, EventShare.payout)


def create_lot(database, owner_id, expires_at, guild_id, opens_at):
    """Reserve one ledger entry before charging its owner."""
    query = insert(BidLot).values(owner_id=owner_id, expires_at=expires_at, guild_id=guild_id, opens_at=opens_at)
    return insert_key(database, query, "Could not save auction bid lot")


def save_roster(database, lot_id, roster):
    """Record all participants, rejecting a partially saved roster."""
    query = insert(EventShare.__table__).values(lot_id=lot_id, role_id=bindparam("role"))
    batch = [{"role": role} for role in roster]
    if execute_many(database, query, batch) != len(batch):
        raise IntegrityError("Incomplete auction event roster")


def receipt(database, key):
    """Find the initial reward terms, including after public relisting."""
    query = (
        select(
            EventReward.lot_id,
            EventReward.guild_id,
            EventReward.exclusive,
            EventReward.world_duration,
            BidDelivery.item_id,
            EventReward.guild_until,
        )
        .join(BidDelivery, BidDelivery.lot_id == EventReward.lot_id)
        .where(EventReward.event_key == key)
    )
    return execute(database, query).fetchone()


def participants(database, lot_id):
    """Restore the roster in deterministic role order."""
    query = select(EventShare.role_id).where(EventShare.lot_id == lot_id).order_by(EventShare.role_id)
    return [role for (role,) in execute(database, query)]


def record_event(database, key, lot_id, guild_id, exclusive, duration, expires_at, opens_at):
    """Freeze both deadlines with the originating guild."""
    query = insert(EventReward).values(
        event_key=key,
        lot_id=lot_id,
        guild_id=guild_id,
        exclusive=exclusive,
        world_duration=duration,
        guild_until=expires_at,
        world_opens=opens_at,
    )
    change_one(database, query, "Incomplete event reward")


def due_rewards(database, now, guild_id):
    """Read unsold rewards in closing order before updating any candidates."""
    query = (
        select(
            BidLot.id,
            BidLot.guild_id,
            EventReward.guild_id,
            EventReward.exclusive,
            EventReward.world_duration,
            EventReward.world_opens,
            BidDelivery.item_id,
        )
        .select_from(EventReward)
        .join(BidLot, BidLot.id == EventReward.lot_id)
        .join(BidDelivery, BidDelivery.lot_id == BidLot.id)
        .where(BidLot.bidder_id.is_(None), BidLot.closed_at.is_(None), BidLot.expires_at <= now)
        .order_by(BidLot.expires_at, BidLot.id)
    )
    if guild_id is not None:
        query = query.where(EventReward.guild_id == guild_id)
    return execute(database, query).fetchall()


def open_to_world(database, lot_id, opens, duration):
    """Move a guild reward to the public round on the original schedule."""
    query = update(BidLot).where(BidLot.id == lot_id).values(guild_id=None, opens_at=opens, expires_at=opens + duration)
    change_one(database, query, "Missing event reward transition")


def lot_state(database, lot_id):
    """Load the hold even if there is no attached item."""
    query = (
        select(
            BidLot.id,
            BidLot.owner_id,
            BidLot.expires_at,
            BidLot.bidder_id,
            BidLot.amount,
            BidLot.closed_at,
            BidDelivery.item_id,
            BidDelivery.recipient_id,
            BidDelivery.price,
            BidLot.guild_id,
        )
        .outerjoin(BidDelivery)
        .where(BidLot.id == lot_id)
    )
    return execute(database, query).fetchone()


def pending_deliveries(database, role_id, now):
    """List expired purchases and unsold personal items awaiting delivery.

    Args:
        database: Read transaction used to collect candidates before settlement.
        role_id: Character opening their own records.
        now: Current time in Unix seconds.

    Returns:
        Open lot IDs in deadline order, excluding credit-only holds.
    """
    query = (
        select(BidLot.id)
        .join(BidDelivery)
        .outerjoin(EventReward, EventReward.lot_id == BidLot.id)
        .where(
            BidLot.closed_at.is_(None),
            BidLot.expires_at <= now,
            or_(
                BidLot.bidder_id == role_id,
                and_(BidLot.bidder_id.is_(None), BidLot.owner_id == role_id, EventReward.lot_id.is_(None)),
            ),
        )
        .order_by(BidLot.expires_at, BidLot.id)
    )
    return [lot_id for (lot_id,) in execute(database, query)]


def active_lots(database, guild_id, now):
    """List current world or guild offers in creation order."""
    query = (
        select(
            BidLot.id,
            BidLot.owner_id,
            BidLot.expires_at,
            BidLot.bidder_id,
            BidLot.amount,
            BidDelivery.item_id,
            Character.name.label("bidder_name"),
        )
        .select_from(BidLot)
        .join(BidDelivery)
        .outerjoin(Character, Character.id == BidLot.bidder_id)
        .where(BidLot.guild_id == guild_id, BidLot.closed_at.is_(None), BidLot.expires_at > now)
        .order_by(BidLot.id)
    )
    return named(database, query)


def item_lot(database, lot_id, guild_id):
    """Show the winning bidder after settlement, excluding early cancellations."""
    winner = case((BidDelivery.price > 0, BidDelivery.recipient_id), else_=BidLot.bidder_id)
    query = (
        select(
            BidLot.id,
            BidLot.owner_id,
            BidLot.expires_at,
            BidLot.closed_at,
            BidDelivery.item_id,
            Character.id.label("bidder_id"),
            Character.name.label("bidder_name"),
            func.coalesce(BidDelivery.price, BidLot.amount).label("amount"),
        )
        .select_from(BidLot)
        .join(BidDelivery)
        .outerjoin(Character, Character.id == winner)
        .where(
            BidLot.guild_id == guild_id,
            BidLot.id == lot_id,
            or_(BidLot.closed_at.is_(None), BidLot.closed_at >= BidLot.expires_at),
        )
    )
    return named(database, query).fetchone()


def event_sales(database, role_id):
    """Read actual participant payouts and derive only the recorded fee."""
    total = (
        select(func.sum(EventShare.payout)).where(EventShare.lot_id == BidLot.id).correlate(BidLot).scalar_subquery()
    )
    side = case((BidDelivery.recipient_id == role_id, "buyer"), else_="participant")
    query = (
        select(
            BidLot.id.label("lot_id"),
            BidDelivery.item_id,
            EventReward.guild_id,
            BidDelivery.price,
            BidLot.closed_at,
            side.label("side"),
            EventShare.payout,
            (BidDelivery.price - total).label("fee"),
        )
        .select_from(EventReward)
        .join(BidLot, BidLot.id == EventReward.lot_id)
        .join(BidDelivery, BidDelivery.lot_id == BidLot.id)
        .outerjoin(EventShare, and_(EventShare.lot_id == BidLot.id, EventShare.role_id == role_id))
        .where(
            BidLot.closed_at.is_not(None),
            BidDelivery.price > 0,
            or_(BidDelivery.recipient_id == role_id, EventShare.role_id.is_not(None)),
        )
    )
    return named(database, query)


def sale_rows(database, role_id):
    """Read private sales for their buyer or seller, excluding shared event prizes."""
    seller = BidLot.owner_id == role_id
    counterpart = case((seller, BidDelivery.recipient_id), else_=BidLot.owner_id)
    query = (
        select(
            BidLot.id.label("lot_id"),
            BidDelivery.item_id,
            BidDelivery.price,
            BidLot.closed_at.label("purchased_at"),
            BidLot.guild_id,
            case((seller, "seller"), else_="buyer").label("side"),
            Character.id.label("counterpart_id"),
            Character.name.label("counterpart_name"),
        )
        .select_from(BidLot)
        .join(BidDelivery)
        .join(Character, Character.id == counterpart)
        .where(
            BidLot.closed_at.is_not(None),
            BidDelivery.price > 0,
            ~exists().where(EventReward.lot_id == BidLot.id),
            or_(seller, BidDelivery.recipient_id == role_id),
        )
        .order_by(BidLot.closed_at.desc(), BidLot.id.desc())
    )
    return named(database, query)


def current_bid(database, lot_id, now):
    """Read the current hold after acquiring the write lock and sampling time."""
    query = (
        select(
            BidLot.owner_id,
            BidLot.bidder_id,
            BidLot.amount,
            BidDelivery.item_id,
            BidLot.guild_id,
            exists().where(EventReward.lot_id == BidLot.id),
        )
        .select_from(BidLot)
        .outerjoin(BidDelivery)
        .where(BidLot.id == lot_id, BidLot.closed_at.is_(None), BidLot.opens_at <= now, BidLot.expires_at > now)
    )
    return execute(database, query).fetchone()


def replace_leader(database, lot_id, role_id, amount):
    """Store the top bidder in the transaction reserving the new bid."""
    query = (
        update(BidLot).where(BidLot.id == lot_id, BidLot.closed_at.is_(None)).values(bidder_id=role_id, amount=amount)
    )
    change_one(database, query, "Could not save auction bid")


def is_event(database, lot_id):
    """Identify a reward with no conventional seller."""
    query = select(EventReward.lot_id).where(EventReward.lot_id == lot_id)
    return execute(database, query).fetchone() is not None


def record_payouts(database, lot_id, payouts):
    """Record every share once, including zero-value shares."""
    share = EventShare.__table__
    query = (
        update(share)
        .where(share.c.lot_id == lot_id, share.c.role_id == bindparam("role"), share.c.payout.is_(None))
        .values(payout=bindparam("amount"))
    )
    batch = [{"role": role, "amount": amount} for role, amount in payouts.items()]
    if execute_many(database, query, batch) != len(batch):
        raise IntegrityError("Incomplete auction payout receipt")


def record_delivery(database, lot_id, recipient, price):
    """Persist either the original seller's return or the buyer's purchase."""
    query = (
        update(BidDelivery)
        .where(BidDelivery.lot_id == lot_id, BidDelivery.recipient_id.is_(None))
        .values(recipient_id=recipient, price=price)
    )
    change_one(database, query, "Could not record completed auction bid delivery")


def close_lot(database, lot_id, now):
    """Close the lot and release any hold once."""
    query = (
        update(BidLot)
        .where(BidLot.id == lot_id, BidLot.closed_at.is_(None))
        .values(bidder_id=None, amount=0, closed_at=now)
    )
    change_one(database, query, "Could not close auction bid lot")
