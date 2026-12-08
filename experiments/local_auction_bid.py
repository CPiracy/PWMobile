"""Synthetic auction bid holds, separate from the fixed-price auction."""

from sqlite3 import IntegrityError

from global_inventory import MAX_ITEM_INTEGER, positive_item_integer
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


def create_bid_lot(database, owner_id, expires_at, now):
    """Create an empty synthetic bid lot for an existing role.

    Args:
        database: Synthetic profile connection outside a transaction.
        owner_id: Role creating the lot.
        expires_at: Future expiration time in Unix seconds.
        now: Current time in Unix seconds.
    Returns:
        The identifier of the new bid lot.
    Raises:
        RuleError: The expiration time or owner is invalid.
        sqlite3.Error: The lot could not be saved.
    """
    require(type(expires_at) is int and now < expires_at <= MAX_BALANCE, "invalid_auction_expiry", 400)
    database.execute("BEGIN IMMEDIATE")
    with database:
        _require_role(database, owner_id)
        saved = database.execute("""
            INSERT INTO lab_auction_bid_lots (owner_id, expires_at) VALUES (?, ?)
        """, (owner_id, expires_at))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save auction bid lot")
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
        SELECT id, owner_id, expires_at, bidder_id, amount, closed_at
        FROM lab_auction_bid_lots WHERE id = ?
    """, (lot_id,)).fetchone()
    if lot is None:
        return None
    fields = ("lot_id", "owner_id", "expires_at", "bidder_id", "amount", "closed_at")
    return dict(zip(fields, lot, strict=True))


def place_bid(database, lot_id, role_id, amount, now, *, initial):
    """Reserve a strictly higher bid and release a replaced bidder's hold.

    An immediate transaction serializes competing bids and closures.
    The leading bidder only pays the increase when raising their own bid.

    Args:
        database: Synthetic profile connection outside a transaction.
        lot_id: Identifier of the bid lot.
        role_id: Bidder's role in the synthetic profile.
        amount: New total bid.
        now: Current time in Unix seconds.
        initial: Profile credits for a role without a wallet row.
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
        lot = database.execute("""
            SELECT owner_id, bidder_id, amount FROM lab_auction_bid_lots
            WHERE id = ? AND closed_at IS NULL AND expires_at > ?
        """, (lot_id, now)).fetchone()
        require(lot is not None, "auction_lot_unavailable", 404)
        owner_id, previous_bidder, previous_amount = lot
        require(role_id != owner_id, "own_auction_lot")
        _require_role(database, role_id)
        require(amount > previous_amount, "auction_bid_too_low")

        debit = amount - previous_amount if role_id == previous_bidder else amount
        remaining = wallet_balance(database, role_id, BID_CREDIT_CURRENCY, initial) - debit
        require(remaining >= 0, "auction_insufficient_funds")
        save_wallet_balance(database, role_id, BID_CREDIT_CURRENCY, remaining)
        if previous_bidder is not None and previous_bidder != role_id:
            _release_hold(database, previous_bidder, previous_amount, initial)
        saved = database.execute("""
            UPDATE lab_auction_bid_lots SET bidder_id = ?, amount = ? WHERE id = ?
        """, (role_id, amount, lot_id))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save auction bid")
    return remaining


def close_bid_lot(database, lot_id, now, *, initial, owner_id=None):
    """Close an expired or seller-cancelled lot and release its hold once.

    Args:
        database: Synthetic profile connection outside a transaction.
        lot_id: Identifier of the bid lot.
        now: Current time in Unix seconds.
        initial: Profile credits for a role without a wallet row.
        owner_id: Seller requesting closure before the deadline, if any.
    Returns:
        Whether the lot was closed by this call.
    Raises:
        RuleError: The initial or refunded balance would exceed its limit.
        sqlite3.Error: A required write failed.
    """
    _require_initial_credits(initial)
    database.execute("BEGIN IMMEDIATE")
    with database:
        lot = database.execute("""
            SELECT bidder_id, amount FROM lab_auction_bid_lots
            WHERE id = ? AND closed_at IS NULL AND (expires_at <= ? OR owner_id = ?)
        """, (lot_id, now, owner_id)).fetchone()
        if lot is None:
            return False
        bidder_id, amount = lot
        if bidder_id is not None:
            _release_hold(database, bidder_id, amount, initial)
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


def _release_hold(database, role_id, amount, initial):
    """Credit a held amount back to a role in the caller's transaction.

    Args:
        database: Connection holding the current write transaction.
        role_id: Role whose bid was held.
        amount: Amount held for the role.
        initial: Profile credits for a role without a wallet row.
    Raises:
        RuleError: The refunded balance would exceed its limit.
        sqlite3.Error: The wallet write failed.
    """
    available = wallet_balance(database, role_id, BID_CREDIT_CURRENCY, initial) + amount
    require(available <= MAX_BID_CREDITS, "wallet_balance_limit")
    save_wallet_balance(database, role_id, BID_CREDIT_CURRENCY, available)
