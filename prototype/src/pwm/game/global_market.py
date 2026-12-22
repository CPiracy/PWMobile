"""Transactions for the Global Riverside Market lab profile."""

from dataclasses import dataclass

from pwm.db import inventory, resale
from pwm.db import market as store
from pwm.db.errors import IntegrityError
from pwm.db.market import due_deals as due_deals
from pwm.db.market import initialize_market as initialize_market
from pwm.db.market import market_quota as market_quota
from pwm.db.market import sale_transaction
from pwm.game.global_currency_exchange import GOLD_INGOT_RATE
from pwm.game.global_inventory import BagProfile, Stack, positive_item_integer
from pwm.game.global_mail import MARKET_MAIL_BASE, Mail, accepts_attachment, deliver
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
    bag: BagProfile | None = None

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


def open_markets(database):
    """Read all open player stalls.

    Args:
        database: Transaction owned by the calling operation.

    Returns:
        Stalls visible to the market.
    """
    return [Market(*row) for row in store.open_markets(database)]


def market_for_owner(database, owner_id):
    """Read the stall belonging to the selected owner.

    Args:
        database: Transaction owned by the calling operation.
        owner_id: Character who owns the stall.

    Returns:
        The owner's market, or None when closed.
    """
    row = store.for_owner(database, owner_id)
    return Market(*row) if row is not None else None


def open_market(database, owner_id, name, *, quota):
    """Open an admitted owner's market with a caller-provided quota."""
    if not isinstance(name, str) or not name.strip() or type(quota) is not int or not 0 < quota <= MAX_BALANCE:
        return None
    remaining, maximum = market_quota(database, owner_id, quota)
    if remaining <= 0 or market_for_owner(database, owner_id) is not None:
        return None
    market_id = store.open_market(database, owner_id, name, remaining, maximum)
    return Market(market_id, owner_id, name, remaining, maximum)


def load_lots(database, market_id):
    """Load the lots currently offered at a stall.

    Args:
        database: Transaction owned by the calling operation.
        market_id: Identifier of the player stall.

    Returns:
        Listings in repository order.
    """
    return [Lot(*row) for row in store.load_lots(database, market_id)]


def load_deals(database, market_id):
    """Load the trade history for a stall.

    Args:
        database: Transaction owned by the calling operation.
        market_id: Identifier of the player stall.

    Returns:
        Recorded sales for this stall.
    """
    return [Deal(*row) for row in store.load_deals(database, market_id)]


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
    row = inventory.owned_stack(database, owner_id, source_guid)
    if row is None:
        return None
    slot, item_id, bound, in_bag = row
    rules = profile.items.get(item_id)
    if (
        rules is None
        or rules.currency != GOLD_INGOTS
        or bound
        or quantity != in_bag
        or resale.deadline(database, source_guid) > now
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
    inventory.set_quantity(database, owner_id, source_guid, 0)
    save_wallet_balance(database, owner_id, SILVER_COIN, silver - fee)
    details = market.id, source_guid, item_id, quantity, unit_price, rules.currency, quota, now
    lot = Lot(store.list_stack(database, *details), *details)
    return Reservation(lot, {slot: None}, silver - fee)


def active_lot(database, lot_guid):
    """Resolve the public listing identifier to an open offer.

    Args:
        database: Transaction owned by the calling operation.
        lot_guid: Client-facing identifier of the lot.

    Returns:
        The current lot, or None if the identifier is invalid or inactive.
    """
    lot_id = lot_guid - LOT_GUID_BASE
    if not 0 < lot_id <= MAX_BALANCE:
        return None
    row = store.active_lot(database, lot_id)
    return Lot(*row) if row is not None else None


def deliver_market_mail(database, lot_id, offset, recipient, content, now, *, source_guid=None, **attachment):
    mail = Mail(MAIL_GUID_BASE + 3 * lot_id + offset, recipient, "Riverside Market", content, now, **attachment)
    if not deliver(database, mail, source_guid=source_guid):
        raise ValueError(f"Market mail GUID {mail.guid} already used")
    return mail


class MarketClosedError(ValueError):
    """Report a market that closed while a purchase waited for the listing."""


def purchase_from_engine(engine, profile, buyer_id, market_id, lot_guid, quantity, now, *, is_open=None):
    """Run one purchase and return the owner and outcome after commit.

    Args:
        engine: Account store or SQLAlchemy engine for this world.
        profile: Market rules and initial wallet balances.
        buyer_id: Character buying the listing.
        market_id: Market selected by the buyer.
        lot_guid: Public listing identifier.
        quantity: Number of units requested.
        now: Current server timestamp, or a clock sampled after locking the listing.
        is_open: Optional schedule check for the settlement timestamp.

    Returns:
        The owner and purchase, or two None values for a rejected request.

    Raises:
        MarketClosedError: The settlement timestamp is outside market hours.
    """
    lot_id = lot_guid - LOT_GUID_BASE
    if not 0 < lot_id <= MAX_BALANCE or not 0 < market_id <= MAX_BALANCE:
        return None, None
    with sale_transaction(engine, market_id, lot_id) as (database, listing):
        settled_at = int(now()) if callable(now) else now
        if is_open is not None and not is_open(settled_at):
            raise MarketClosedError
        if listing is None:
            return None, None
        market, lot = listing
        result = _settle_purchase(database, profile, buyer_id, market, lot, quantity, settled_at)
        return (market.owner_id, result) if result is not None else (None, None)


def purchase(database, profile, buyer_id, market_id, lot_guid, quantity, now):
    """Post the buyer's item and settle immediately unless the seller has a delay."""
    lot = active_lot(database, lot_guid)
    if lot is None or lot.market_id != market_id:
        return None
    row = store.for_visit(database, market_id)
    if row is None:
        return None
    return _settle_purchase(database, profile, buyer_id, Market(*row), lot, quantity, now)


def _settle_purchase(database, profile, buyer_id, market, lot, quantity, now):
    """Settle the full lot and record deliveries in the caller's transaction.

    Args:
        database: Transaction owned by the calling operation.
        profile: Price, capacity and tax settings for the stall.
        buyer_id: Character paying for the listing.
        market: Open stall record.
        lot: Listing reserved for this sale.
        quantity: Number of units requested by the buyer.
        now: Current world time in seconds.

    Returns:
        The saved purchase, or None when price, stock or ownership preconditions fail.

    Raises:
        IntegrityError: A mandatory settlement write could not be completed.
        ValueError: A generated delivery identifier is already in use.
    """
    if lot.quantity != quantity or buyer_id == market.owner_id or market.quota < lot.quota:
        return None
    if profile.bag is not None and not accepts_attachment(profile.bag, lot.item_id, quantity, has_source=True):
        return None
    total = lot.unit_price * quantity
    balance = wallet_balance(database, buyer_id, lot.currency, profile.starting_balances.get(lot.currency, 0))
    if total > balance:
        return None
    proceeds = total - total * profile.deal_tax // 100
    deal_id = store.record_sale(database, lot, buyer_id, total, proceeds, now, now + profile.approval_delay_seconds)
    save_wallet_balance(database, buyer_id, lot.currency, balance - total)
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
        resale.restrict(database, mail.guid, now + profile.resale_cooldown_seconds, kind="mail")
    payout = None
    if not profile.approval_delay_seconds:
        payout = approve(database, deal_id, now)
        if payout is None:
            raise IntegrityError("Immediate Riverside payout was not saved")
    deal = Deal(
        deal_id,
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
    row = store.take_payout(database, deal_id, now)
    if row is None:
        return None
    lot_id, proceeds, owner_id = row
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
    """Withdraw the listing and return its contents by mail.

    Args:
        database: Transaction owned by the calling operation.
        owner_id: Character who owns the stall.
        lot: Unsold listing to withdraw.
        now: Current world time in seconds.

    Returns:
        The delivery saved for the stall owner.

    Raises:
        IntegrityError: The lot could not be withdrawn.
        ValueError: The return message identifier is already in use.
    """
    store.withdraw_lot(database, lot.id)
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
    """Return each unsold lot and close the stall in the same transaction.

    Args:
        database: Transaction owned by the calling operation.
        owner_id: Character who owns the stall.
        now: Current world time in seconds.

    Returns:
        The resulting deliveries, or None if the owner has no active stall.

    Raises:
        IntegrityError: A required withdrawal failed.
        ValueError: A return message identifier is already in use.
    """
    market = market_for_owner(database, owner_id)
    if market is None:
        return None
    deliveries = [return_lot(database, owner_id, lot, now) for lot in load_lots(database, market.id)]
    store.close_market(database, market.id)
    return deliveries
