"""Transactions for the Global Riverside Market lab profile."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.db.market import sale_transaction
from pwm.game import global_resale
from pwm.game.global_currency_exchange import GOLD_INGOT_RATE
from pwm.game.global_inventory import Stack, positive_item_integer
from pwm.game.global_mail import MARKET_MAIL_BASE, Mail, deliver
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance

GOLD_INGOTS = 2
LOT_GUID_BASE = 2**32
MAIL_GUID_BASE = MARKET_MAIL_BASE


@dataclass(frozen=True)
class MarketItem:
    quota: int
    currency: int
    price_min: int
    price_max: int
    price_step: int


@dataclass(frozen=True)
class MarketProfile:
    items: dict[int, MarketItem]
    slots: int
    listing_tax: int
    deal_tax: int
    starting_balances: dict[int, int]
    silver_per_ingot: int = GOLD_INGOT_RATE
    approval_delay_seconds: int = 0
    resale_cooldown_seconds: int = 0

    def __post_init__(self):
        for seconds in (self.approval_delay_seconds, self.resale_cooldown_seconds):
            if type(seconds) is not int or not 0 <= seconds <= 2**31 - 1:
                raise ValueError("Invalid Riverside Market interval")
        if not (
            positive_item_integer(self.slots)
            and positive_item_integer(self.silver_per_ingot)
            and type(self.listing_tax) is int
            and 0 <= self.listing_tax <= 100
            and type(self.deal_tax) is int
            and 0 <= self.deal_tax < 100
        ):
            raise ValueError("Invalid Riverside Market profile")


@dataclass(frozen=True)
class Market:
    id: int
    owner_id: int
    name: str
    quota: int
    quota_max: int


@dataclass(frozen=True)
class Lot:
    id: int
    market_id: int
    source_guid: int
    item_id: int
    quantity: int
    unit_price: int
    currency: int
    quota: int
    listed_at: int

    @property
    def guid(self):
        return LOT_GUID_BASE + self.id

    @property
    def stack(self):
        return Stack(self.item_id, self.guid, False, self.quantity)


@dataclass(frozen=True)
class Deal:
    id: int
    lot_id: int
    buyer_id: int
    total: int
    proceeds: int
    bought_at: int
    approved_at: int | None
    item_id: int
    unit_price: int
    currency: int
    quantity: int

    @property
    def lot_guid(self):
        return LOT_GUID_BASE + self.lot_id


@dataclass(frozen=True)
class Reservation:
    lot: Lot
    bag_slots: dict[int, None]
    silver: int


@dataclass(frozen=True)
class Purchase:
    deal: Deal
    currency: int
    balance: int
    mail: Mail
    payout: Mail | None


MARKET_COLUMNS = "SELECT id, owner_id, name, quota, quota_max FROM global_markets"
LOT_COLUMNS = """
    SELECT id, market_id, source_guid, item_id, quantity, unit_price, currency, quota, listed_at
    FROM global_market_lots
"""
DEAL_COLUMNS = """
    SELECT d.id, d.lot_id, d.buyer_id, d.total, d.proceeds, d.bought_at, d.approved_at,
           l.item_id, l.unit_price, l.currency, l.quantity
    FROM global_market_deals d JOIN global_market_lots l ON l.id = d.lot_id
"""


def initialize_market(database):
    database.execute(global_resale.SCHEMA)
    database.execute("""
        CREATE TABLE IF NOT EXISTS global_markets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            quota INTEGER NOT NULL CHECK (quota >= 0),
            quota_max INTEGER NOT NULL CHECK (quota_max >= quota),
            closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0, 1))
        )
    """)
    database.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS global_market_active_owner ON global_markets (owner_id) WHERE closed = 0
    """)
    database.execute("""
        CREATE TABLE IF NOT EXISTS global_market_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id INTEGER NOT NULL REFERENCES global_markets (id) ON DELETE CASCADE,
            source_guid INTEGER NOT NULL,
            item_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            unit_price INTEGER NOT NULL CHECK (unit_price > 0),
            currency INTEGER NOT NULL,
            quota INTEGER NOT NULL CHECK (quota > 0),
            listed_at INTEGER NOT NULL,
            listed INTEGER NOT NULL DEFAULT 1 CHECK (listed IN (0, 1))
        )
    """)
    database.execute("""
        CREATE TABLE IF NOT EXISTS global_market_deals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lot_id INTEGER NOT NULL UNIQUE REFERENCES global_market_lots (id) ON DELETE CASCADE,
            buyer_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
            total INTEGER NOT NULL CHECK (total > 0),
            proceeds INTEGER NOT NULL CHECK (proceeds > 0 AND proceeds <= total),
            bought_at INTEGER NOT NULL,
            approval_due INTEGER NOT NULL,
            approved_at INTEGER CHECK (approved_at >= bought_at)
        )
    """)

    if not any(row[1] == "approval_due" for row in database.execute("PRAGMA table_info(global_market_deals)")):
        database.execute("ALTER TABLE global_market_deals ADD COLUMN approval_due INTEGER NOT NULL DEFAULT 0")
    global_resale.allow_relisting(database, "global_market_lots", "global_market_deals")


def due_deals(database, now):
    """Return pending sales eligible for automatic settlement."""
    return [
        row[0]
        for row in database.execute(
            """
        SELECT id FROM global_market_deals WHERE approved_at IS NULL AND approval_due <= ? AND bought_at <= ?
        ORDER BY approval_due, id
    """,
            (now, now),
        )
    ]


def open_markets(database):
    return [Market(*row) for row in database.execute(MARKET_COLUMNS + " WHERE closed = 0 ORDER BY id")]


def market_for_owner(database, owner_id):
    row = database.execute(MARKET_COLUMNS + " WHERE owner_id = ? AND closed = 0", (owner_id,)).fetchone()
    return Market(*row) if row is not None else None


def market_quota(database, owner_id, initial):
    previous = database.execute(
        """
        SELECT quota, quota_max FROM global_markets WHERE owner_id = ?
        ORDER BY id DESC LIMIT 1
    """,
        (owner_id,),
    ).fetchone()
    return tuple(previous) if previous is not None else (initial, initial)


def _write_one(database, statement, parameters):
    """Abort the transaction if a required market write did not affect exactly one row."""
    cursor = database.execute(statement, parameters)
    if cursor.rowcount != 1:
        raise IntegrityError("Expected one market row to change")
    return cursor


def open_market(database, owner_id, name, *, quota):
    """Open an admitted owner's market with a caller-provided quota."""
    if not isinstance(name, str) or not name.strip() or type(quota) is not int or not 0 < quota <= MAX_BALANCE:
        return None
    remaining, maximum = market_quota(database, owner_id, quota)
    if remaining <= 0 or market_for_owner(database, owner_id) is not None:
        return None
    result = _write_one(
        database,
        """
        INSERT INTO global_markets (owner_id, name, quota, quota_max) VALUES (?, ?, ?, ?)
    """,
        (owner_id, name, remaining, maximum),
    )
    return Market(result.lastrowid, owner_id, name, remaining, maximum)


def load_lots(database, market_id):
    return [
        Lot(*row)
        for row in database.execute(LOT_COLUMNS + " WHERE market_id = ? AND listed = 1 ORDER BY id", (market_id,))
    ]


def load_deals(database, market_id):
    return [
        Deal(*row) for row in database.execute(DEAL_COLUMNS + " WHERE l.market_id = ? ORDER BY d.id DESC", (market_id,))
    ]


def reserve(database, profile, owner_id, source_guid, unit_price, quantity, now):
    """Reserve a whole owned stack and charge the listing fee in one write transaction."""
    market = market_for_owner(database, owner_id)
    if (
        market is None
        or not 0 < source_guid <= MAX_BALANCE
        or not positive_item_integer(unit_price)
        or not positive_item_integer(quantity)
    ):
        return None
    row = database.execute(
        """
        SELECT slot, item_id, quantity, bound FROM global_bag WHERE character_id = ? AND guid = ?
    """,
        (owner_id, source_guid),
    ).fetchone()
    if row is None:
        return None
    slot, item_id, in_bag, bound = row
    rules = profile.items.get(item_id)
    if (
        rules is None
        or rules.currency != GOLD_INGOTS
        or bound
        or quantity != in_bag
        or global_resale.deadline(database, source_guid) > now
        or not rules.price_min <= unit_price <= rules.price_max
    ):
        return None
    if rules.price_step > 0 and (unit_price - rules.price_min) % rules.price_step:
        return None
    lots = load_lots(database, market.id)
    quota = rules.quota * quantity
    if quota <= 0 or sum(lot.quota for lot in lots) + quota > market.quota or len(lots) >= profile.slots:
        return None
    fee = unit_price * quantity * profile.silver_per_ingot * profile.listing_tax // 100
    silver = wallet_balance(database, owner_id, SILVER_COIN, profile.starting_balances.get(SILVER_COIN, 0))
    if fee > silver:
        return None
    _write_one(database, "DELETE FROM global_bag WHERE character_id = ? AND guid = ?", (owner_id, source_guid))
    save_wallet_balance(database, owner_id, SILVER_COIN, silver - fee)
    result = _write_one(
        database,
        """
        INSERT INTO global_market_lots (
            market_id, source_guid, item_id, quantity, unit_price, currency, quota, listed_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """,
        (market.id, source_guid, item_id, quantity, unit_price, rules.currency, quota, now),
    )
    lot = Lot(result.lastrowid, market.id, source_guid, item_id, quantity, unit_price, rules.currency, quota, now)
    return Reservation(lot, {slot: None}, silver - fee)


def active_lot(database, lot_guid):
    lot_id = lot_guid - LOT_GUID_BASE
    if not 0 < lot_id <= MAX_BALANCE:
        return None
    row = database.execute(LOT_COLUMNS + " WHERE id = ? AND listed = 1", (lot_id,)).fetchone()
    return Lot(*row) if row is not None else None


def deliver_market_mail(database, lot_id, offset, recipient, content, now, *, source_guid=None, **attachment):
    mail = Mail(MAIL_GUID_BASE + 3 * lot_id + offset, recipient, "Riverside Market", content, now, **attachment)
    if not deliver(database, mail, source_guid=source_guid):
        raise ValueError(f"Market mail GUID {mail.guid} already used")
    return mail


def purchase_from_engine(engine, profile, buyer_id, market_id, lot_guid, quantity, now):
    """Run one purchase and return the owner and outcome after commit.

    Args:
        engine: SQLite engine for the current world.
        profile: Market rules and initial wallet balances.
        buyer_id: Character buying the listing.
        market_id: Market selected by the buyer.
        lot_guid: Public listing identifier.
        quantity: Number of units requested.
        now: Current server timestamp.

    Returns:
        The owner and purchase, or two None values for a rejected request.
    """
    lot_id = lot_guid - LOT_GUID_BASE
    if not 0 < lot_id <= MAX_BALANCE or not 0 < market_id <= MAX_BALANCE:
        return None, None
    with sale_transaction(engine, market_id, lot_id) as (database, listing):
        if listing is None:
            return None, None
        market, lot = listing
        result = _settle_purchase(database, profile, buyer_id, market, lot, quantity, now)
        return (market.owner_id, result) if result is not None else (None, None)


def purchase(database, profile, buyer_id, market_id, lot_guid, quantity, now):
    """Post the buyer's item and settle immediately unless the seller has a delay."""
    lot = active_lot(database, lot_guid)
    if lot is None or lot.market_id != market_id:
        return None
    row = database.execute(MARKET_COLUMNS + " WHERE id = ? AND closed = 0", (market_id,)).fetchone()
    if row is None:
        return None
    return _settle_purchase(database, profile, buyer_id, Market(*row), lot, quantity, now)


def _settle_purchase(database, profile, buyer_id, market, lot, quantity, now):
    if lot.quantity != quantity or buyer_id == market.owner_id or market.quota < lot.quota:
        return None
    total = lot.unit_price * quantity
    balance = wallet_balance(database, buyer_id, lot.currency, profile.starting_balances.get(lot.currency, 0))
    if total > balance:
        return None
    proceeds = total - total * profile.deal_tax // 100
    _write_one(database, "UPDATE global_market_lots SET listed = 0 WHERE id = ? AND listed = 1", (lot.id,))
    _write_one(database, "UPDATE global_markets SET quota = quota - ? WHERE id = ?", (lot.quota, market.id))
    save_wallet_balance(database, buyer_id, lot.currency, balance - total)
    result = _write_one(
        database,
        """
        INSERT INTO global_market_deals (lot_id, buyer_id, total, proceeds, bought_at, approval_due)
        VALUES (?, ?, ?, ?, ?, ?)
    """,
        (lot.id, buyer_id, total, proceeds, now, now + profile.approval_delay_seconds),
    )
    mail = deliver_market_mail(
        database,
        lot.id,
        0,
        buyer_id,
        "Please claim your purchase.",
        now,
        item_id=lot.item_id,
        quantity=quantity,
        source_guid=lot.source_guid,
    )
    if profile.resale_cooldown_seconds:
        global_resale.restrict(database, mail.guid, now + profile.resale_cooldown_seconds, kind="mail")
    payout = None
    if not profile.approval_delay_seconds:
        payout = approve(database, result.lastrowid, now)
        if payout is None:
            raise IntegrityError("Immediate Riverside payout was not saved")
    deal = Deal(
        result.lastrowid,
        lot.id,
        buyer_id,
        total,
        proceeds,
        now,
        now if payout else None,
        lot.item_id,
        lot.unit_price,
        lot.currency,
        lot.quantity,
    )
    return Purchase(deal, lot.currency, balance - total, mail, payout)


def approve(database, deal_id, now):
    """Post the seller's bound ingots once the original sale deadline has passed."""
    row = database.execute(
        """
        SELECT d.lot_id, d.proceeds, m.owner_id
        FROM global_market_deals d
        JOIN global_market_lots l ON l.id = d.lot_id
        JOIN global_markets m ON m.id = l.market_id
        WHERE d.id = ? AND d.approved_at IS NULL AND d.bought_at <= ? AND d.approval_due <= ?
    """,
        (deal_id, now, now),
    ).fetchone()
    if row is None:
        return None
    lot_id, proceeds, owner_id = row
    saved = database.execute(
        """
        UPDATE global_market_deals SET approved_at = ? WHERE id = ? AND approved_at IS NULL
    """,
        (now, deal_id),
    )
    if saved.rowcount != 1:
        return None
    return deliver_market_mail(
        database,
        lot_id,
        1,
        owner_id,
        "Your sale has passed review. Please claim your earnings.",
        now,
        bound_ingots=proceeds,
    )


def return_lot(database, owner_id, lot, now):
    _write_one(database, "UPDATE global_market_lots SET listed = 0 WHERE id = ? AND listed = 1", (lot.id,))
    return deliver_market_mail(
        database,
        lot.id,
        2,
        owner_id,
        "Please claim your unsold item.",
        now,
        item_id=lot.item_id,
        quantity=lot.quantity,
        source_guid=lot.source_guid,
    )


def cancel(database, owner_id, lot_guid, now):
    market = market_for_owner(database, owner_id)
    lot = active_lot(database, lot_guid)
    if market is None or lot is None or lot.market_id != market.id:
        return None
    return return_lot(database, owner_id, lot, now)


def close_market(database, owner_id, now):
    market = market_for_owner(database, owner_id)
    if market is None:
        return None
    deliveries = [return_lot(database, owner_id, lot, now) for lot in load_lots(database, market.id)]
    _write_one(database, "UPDATE global_markets SET closed = 1 WHERE id = ?", (market.id,))
    return deliveries
