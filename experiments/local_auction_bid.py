"""Synthetic auction bid holds and delivery, separate from the fixed-price auction."""

from dataclasses import replace
from sqlite3 import IntegrityError

from global_inventory import (
    MAX_BAG_GUID, MAX_ITEM_INTEGER, BagItem, add_items, consume_item_stack, owned_bag_stack, positive_item_integer,
)
from global_shop import MAX_BALANCE, save_wallet_balance, wallet_balance
from local_rules import require


BID_CREDIT_CURRENCY = -1
MAX_BID_CREDITS = MAX_ITEM_INTEGER
SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS lab_auction_bid_lots (
        id INTEGER PRIMARY KEY,
        owner_id INTEGER NOT NULL REFERENCES global_roles (character_id),
        expires_at INTEGER NOT NULL,
        bidder_id INTEGER REFERENCES global_roles (character_id),
        amount INTEGER NOT NULL DEFAULT 0,
        closed_at INTEGER,
        CHECK ((bidder_id IS NULL AND amount = 0)
            OR (bidder_id IS NOT NULL AND amount BETWEEN 1 AND {MAX_BID_CREDITS})),
        CHECK (closed_at IS NULL OR bidder_id IS NULL)
    )
"""
DELIVERY_SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS lab_auction_bid_deliveries (
        lot_id INTEGER PRIMARY KEY REFERENCES lab_auction_bid_lots (id) ON DELETE CASCADE,
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND {MAX_ITEM_INTEGER}),
        recipient_id INTEGER REFERENCES global_roles (character_id),
        price INTEGER CHECK (price BETWEEN 0 AND {MAX_BID_CREDITS}),
        CHECK ((recipient_id IS NULL) = (price IS NULL))
    )
"""


def create_bid_lot(database, owner_id, expires_at, clock, *, bag=None, item_guid=None):
    """Create a synthetic lot and optionally hold one of the owner's items.

    Args:
        database: Synthetic profile connection outside a transaction.
        owner_id: Role creating the lot.
        expires_at: Future expiration time in Unix seconds.
        clock: Callable returning Unix seconds after the write transaction begins.
        bag: Catalogue of backpack items accepted by the synthetic profile.
        item_guid: Optional unbound backpack stack from which to hold one item.
    Returns:
        The identifier of the new bid lot.
    Raises:
        RuleError: The expiry, owner, or requested item is ineligible.
        sqlite3.Error: The lot could not be saved.
    """
    database.execute("BEGIN IMMEDIATE")
    with database:
        require(type(expires_at) is int and int(clock()) < expires_at <= MAX_BALANCE, "invalid_auction_expiry", 400)
        _require_role(database, owner_id)
        if item_guid is not None:
            require(type(item_guid) is int and 0 < item_guid <= MAX_BAG_GUID, "invalid_auction_item_guid", 400)
            require(bag is not None, "auction_bid_delivery_unavailable")
            selected = owned_bag_stack(database, owner_id, item_guid)
            require(selected is not None, "auction_bid_item_not_found", 404)
            slot, stack = selected
            require(not stack.bound and stack.item_id in bag.items, "auction_bid_item_ineligible")
        saved = database.execute("""
            INSERT INTO lab_auction_bid_lots (owner_id, expires_at) VALUES (?, ?)
        """, (owner_id, expires_at))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save auction bid lot")
        if item_guid is not None:
            held = database.execute("""
                INSERT INTO lab_auction_bid_deliveries (lot_id, item_id) VALUES (?, ?)
            """, (saved.lastrowid, stack.item_id))
            if held.rowcount != 1:
                raise IntegrityError("Could not save auction bid delivery")
            consume_item_stack(database, owner_id, slot, stack, 1)
    return saved.lastrowid


def read_bid_lot(database, lot_id):
    """Read the state of a synthetic bid lot in one statement.

    Args:
        database: Connection to the synthetic profile.
        lot_id: Identifier of the bid lot.
    Returns:
        The lot state, or None if the identifier does not exist.
    """
    lot = database.execute("""
        SELECT l.id, l.owner_id, l.expires_at, l.bidder_id, l.amount, l.closed_at, d.item_id, d.recipient_id, d.price
        FROM lab_auction_bid_lots AS l LEFT JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
        WHERE l.id = ?
    """, (lot_id,)).fetchone()
    if lot is None:
        return None
    fields = ("lot_id", "owner_id", "expires_at", "bidder_id", "amount", "closed_at")
    state = dict(zip(fields, lot[:6], strict=True))
    item, recipient, price = lot[6:]
    if item is not None:
        state["delivery"] = {"item_id": item, "recipient_id": recipient, "price": price}
    return state


def place_bid(database, lot_id, role_id, amount, clock, *, initial, bag=None):
    """Reserve a strictly higher bid and release a replaced bidder's hold.

    An immediate transaction serializes competing bids and closures. Its time
    sample governs the same saved balance and lot that the request updates.
    The leading bidder only pays the increase when raising their own bid.

    Args:
        database: Synthetic profile connection outside a transaction.
        lot_id: Identifier of the bid lot.
        role_id: Bidder's role in the synthetic profile.
        amount: New total bid.
        clock: Callable returning Unix seconds after the write transaction begins.
        initial: Profile credits for a role without a wallet row.
        bag: Current catalogue used to verify an escrowed item is still offered.
    Returns:
        The bidder's remaining available balance.
    Raises:
        RuleError: The bidder, amount, lot, or funds fail a bid rule.
        sqlite3.Error: A required write failed.
    """
    require(positive_item_integer(amount), "invalid_auction_bid", 400)
    _require_initial_credits(initial)
    database.execute("BEGIN IMMEDIATE")
    with database:
        now = int(clock())
        lot = database.execute("""
            SELECT l.owner_id, l.bidder_id, l.amount, d.item_id
            FROM lab_auction_bid_lots AS l LEFT JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
            WHERE l.id = ? AND l.closed_at IS NULL AND l.expires_at > ?
        """, (lot_id, now)).fetchone()
        require(lot is not None, "auction_lot_unavailable", 404)
        owner_id, previous_bidder, previous_amount, item_id = lot
        require(item_id is None or (bag is not None and item_id in bag.items), "auction_bid_delivery_unavailable")
        require(role_id != owner_id, "own_auction_lot")
        _require_role(database, role_id)
        require(amount > previous_amount, "auction_bid_too_low")

        debit = amount - previous_amount if role_id == previous_bidder else amount
        remaining = wallet_balance(database, role_id, BID_CREDIT_CURRENCY, initial) - debit
        require(remaining >= 0, "auction_insufficient_funds")
        save_wallet_balance(database, role_id, BID_CREDIT_CURRENCY, remaining)
        if previous_bidder is not None and previous_bidder != role_id:
            _credit_bid_wallet(database, previous_bidder, previous_amount, initial)
        saved = database.execute("""
            UPDATE lab_auction_bid_lots SET bidder_id = ?, amount = ? WHERE id = ?
        """, (role_id, amount, lot_id))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save auction bid")
    return remaining


def close_bid_lot(database, lot_id, clock, *, initial, owner_id=None, bag=None):
    """Close a synthetic lot, settling delivery or releasing the hold once.

    An expired lot with an item and a winner pays the seller and delivers the
    held item. A cancelled or unsold delivery returns to the seller. Legacy
    lots refund the held credits on every eligible closure. The recorded
    single unbound item remains deliverable if the catalogue drops its ID.

    Args:
        database: Synthetic profile connection outside a transaction.
        lot_id: Identifier of the bid lot.
        clock: Callable returning Unix seconds after the write transaction begins.
        initial: Profile credits for a role without a wallet row.
        owner_id: Seller requesting closure before the deadline, if any.
        bag: Catalogue used to deliver or return an item to a backpack.
    Returns:
        Whether the lot was closed by this call.
    Raises:
        RuleError: The item cannot be delivered or the credited balance exceeds its limit.
        sqlite3.Error: A required write failed.
    """
    _require_initial_credits(initial)
    database.execute("BEGIN IMMEDIATE")
    with database:
        now = int(clock())
        lot = database.execute("""
            SELECT l.owner_id, l.expires_at, l.bidder_id, l.amount, d.item_id
            FROM lab_auction_bid_lots AS l LEFT JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
            WHERE l.id = ? AND l.closed_at IS NULL AND (l.expires_at <= ? OR l.owner_id = ?)
        """, (lot_id, now, owner_id)).fetchone()
        if lot is None:
            return False
        seller, expires_at, bidder_id, amount, item_id = lot
        sold = item_id is not None and bidder_id is not None and now >= expires_at
        if bidder_id is not None:
            _credit_bid_wallet(database, seller if sold else bidder_id, amount, initial)
        if item_id is not None:
            recipient = bidder_id if sold else seller
            require(bag is not None, "auction_bid_delivery_unavailable")
            if item_id not in bag.items:
                bag = replace(bag, items=bag.items | {item_id: BagItem(max_stack=1, bound=False)})
            require(add_items(database, recipient, bag, item_id, 1, bound=False) is not None,
                    "auction_bid_delivery_no_space")
            delivered = database.execute("""
                UPDATE lab_auction_bid_deliveries SET recipient_id = ?, price = ?
                WHERE lot_id = ? AND recipient_id IS NULL
            """, (recipient, amount if sold else 0, lot_id))
            if delivered.rowcount != 1:
                raise IntegrityError("Could not record completed auction bid delivery")
        saved = database.execute("""
            UPDATE lab_auction_bid_lots SET bidder_id = NULL, amount = 0, closed_at = ? WHERE id = ?
        """, (now, lot_id))
        if saved.rowcount != 1:
            raise IntegrityError("Could not close auction bid lot")
    return True


def _require_role(database, role_id):
    """Require the supplied role to exist in the synthetic profile.

    Args:
        database: Connection holding the current write transaction.
        role_id: Role to validate.
    Raises:
        RuleError: The role does not exist.
    """
    require(database.execute("SELECT 1 FROM global_roles WHERE character_id = ?", (role_id,)).fetchone() is not None,
            "character_not_found", 404)


def _require_initial_credits(initial):
    """Validate the profile's starting bid credits.

    Args:
        initial: Profile credits for a role without a wallet row.
    Raises:
        RuleError: The balance is outside the laboratory credit range.
    """
    require(type(initial) is int and 0 <= initial <= MAX_BID_CREDITS, "invalid_bid_credit_balance", 400)


def _credit_bid_wallet(database, role_id, amount, initial):
    """Credit a held amount to its recipient in the caller's transaction.

    Args:
        database: Connection holding the current write transaction.
        role_id: Role receiving the refund or proceeds.
        amount: Amount held by the lot.
        initial: Profile credits for a role without a wallet row.
    Raises:
        RuleError: The credited balance would exceed its limit.
        sqlite3.Error: The wallet write failed.
    """
    available = wallet_balance(database, role_id, BID_CREDIT_CURRENCY, initial) + amount
    require(available <= MAX_BID_CREDITS, "wallet_balance_limit")
    save_wallet_balance(database, role_id, BID_CREDIT_CURRENCY, available)
