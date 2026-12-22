"""Persist Global fixed-price auction listings, cancellations and sale receipts."""

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    and_,
    case,
    column,
    func,
    insert,
    literal,
    or_,
    select,
    table,
    update,
)
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db import resale
from pwm.db.accounts import Base, Character
from pwm.db.query import add_column, change_one, create_table, execute, named, run_ddl, table_columns
from pwm.db.roles import Role


class Listing(Base):
    """One advertised stack with its original identity and presentation window."""

    __tablename__ = "global_auction_lots"
    __table_args__ = (
        CheckConstraint("item_id > 0 AND quantity > 0"),
        CheckConstraint("base_price > 0 AND buyout_price >= base_price"),
        CheckConstraint("presented_until > listed_at"),
        CheckConstraint("cancelled_at >= listed_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id))
    source_guid: Mapped[int]
    item_id: Mapped[int]
    quantity: Mapped[int]
    base_price: Mapped[int]
    buyout_price: Mapped[int]
    listed_at: Mapped[int]
    presented_until: Mapped[int]
    cancelled_at: Mapped[int | None]


class Sale(Base):
    """Immutable price and buyer balance returned by a successful purchase."""

    __tablename__ = "lab_auction_sales"

    lot_id: Mapped[int] = mapped_column(ForeignKey(Listing.id), primary_key=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id))
    price: Mapped[int] = mapped_column(CheckConstraint("price > 0"))
    balance_after: Mapped[int] = mapped_column(CheckConstraint("balance_after >= 0"))
    purchased_at: Mapped[int]
    delivered_to_bag: Mapped[bool] = mapped_column(server_default="0")


SCHEMA = create_table(Listing)
BUYOUT_SCHEMA = create_table(Sale)
OPEN_LISTING = and_(Listing.cancelled_at.is_(None), Listing.id.not_in(select(Sale.lot_id)))
_OPEN = select(Listing.__table__).where(OPEN_LISTING)


def initialize_auction(database):
    """Prepare listings and their purchase history for repeated transfers."""
    run_ddl(database, SCHEMA)
    run_ddl(database, BUYOUT_SCHEMA)
    columns = table_columns(database, "lab_auction_sales")
    if "delivered_to_bag" not in columns:
        add_column(database, Sale.delivered_to_bag)
    resale.allow_relisting(database, Listing.__tablename__, Sale.__tablename__)


def owned_lots(database, role_id):
    """Include expired listings until their items have been returned."""
    return named(database, _OPEN.where(Listing.owner_id == role_id).order_by(Listing.id)).fetchall()


def next_lot_id(database):
    """Account for reserved SQLite identifiers even if the latest row no longer exists."""
    seq = table("sqlite_sequence", column("name"), column("seq"))
    prior = select(seq.c.seq).where(seq.c.name == Listing.__tablename__).scalar_subquery()
    current = select(func.max(Listing.id)).scalar_subquery()
    query = select(func.max(func.coalesce(prior, 0), func.coalesce(current, 0)))
    return execute(database, query).fetchone()[0] + 1


def list_stack(database, role_id, stack, base, buyout, now, duration):
    """Record the original stack and its displayed quote."""
    query = insert(Listing).values(
        owner_id=role_id,
        source_guid=stack.guid,
        item_id=stack.item_id,
        quantity=stack.quantity,
        base_price=base,
        buyout_price=buyout,
        listed_at=now,
        presented_until=now + duration,
    )
    change_one(database, query, "Could not save the auction listing")


def cancellable(database, role_id, lot_id, now):
    """Limit returns to unsold listings belonging to this seller."""
    query = _OPEN.where(Listing.id == lot_id, Listing.owner_id == role_id, Listing.listed_at <= now)
    return named(database, query).fetchone()


def mark_returned(database, lot_id, now):
    """Close the listing in the transaction delivering the returned stack."""
    query = update(Listing).where(Listing.id == lot_id, Listing.cancelled_at.is_(None)).values(cancelled_at=now)
    change_one(database, query, "Could not close the auction listing for return")


def matches_item(database, lot_id, item_id):
    """Compare the quote against the original item even after settlement."""
    query = select(Listing.id).where(Listing.id == lot_id, Listing.item_id == item_id)
    return execute(database, query).fetchone() is not None


def receipt(database, lot_id):
    """Return the original response fields for a repeated buyout."""
    query = select(Sale.buyer_id, Sale.price, Sale.balance_after, Sale.delivered_to_bag).where(Sale.lot_id == lot_id)
    return named(database, query).fetchone()


def offered_lot(database, lot_id, now):
    """Read the seller's account and price within the purchase window."""
    query = (
        _OPEN.add_columns(Character.account_id)
        .join(Character, Character.id == Listing.owner_id)
        .where(Listing.id == lot_id, Listing.listed_at <= now, Listing.presented_until > now)
    )
    return named(database, query).fetchone()


def record_sale(database, lot_id, buyer, price, balance, now, *, delivered_to_bag=False):
    """Pair the immutable receipt with the currency transfer and item delivery."""
    query = insert(Sale).values(
        lot_id=lot_id,
        buyer_id=buyer,
        price=price,
        balance_after=balance,
        purchased_at=now,
        delivered_to_bag=delivered_to_bag,
    )
    change_one(database, query, "Could not save auction purchase receipt")


def history(database, role_id, guid_base):
    """Read both sides of the player's completed deals in stable purchase order."""
    seller = Listing.owner_id == role_id
    counterpart = case((seller, Sale.buyer_id), else_=Listing.owner_id)
    query = (
        select(
            (guid_base + Listing.id).label("lot_id"),
            Listing.item_id,
            Listing.quantity,
            Sale.price,
            literal("yuanbao").label("currency"),
            Sale.purchased_at,
            case((seller, "seller"), else_="buyer").label("side"),
            Character.id.label("counterpart_id"),
            Character.name.label("counterpart_name"),
        )
        .select_from(Sale)
        .join(Listing)
        .join(Character, Character.id == counterpart)
        .where(or_(Sale.buyer_id == role_id, seller))
        .order_by(Sale.purchased_at.desc(), Listing.id.desc())
    )
    return named(database, query)


def page(database, now, item, limit, offset):
    """Apply identical availability and item filters to the count and selected page."""
    matching = _OPEN.where(Listing.listed_at <= now, Listing.presented_until > now)
    if item:
        matching = matching.where(Listing.item_id == item)
    total = execute(database, select(func.count()).select_from(matching.subquery())).fetchone()[0]
    rows = named(database, matching.order_by(Listing.id).limit(limit).offset(offset)).fetchall()
    return total, rows
