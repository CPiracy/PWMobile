"""Ordinary Global limited offers in the authored bound-ingot wallet."""

from dataclasses import dataclass
from math import ceil

from pwm.db import limit_shop
from pwm.db.limit_shop import PURCHASE_SCHEMA as PURCHASE_SCHEMA
from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_shop import (
    BOUND_INGOTS,
    MAX_BALANCE,
    MAX_PURCHASE_QUANTITY,
    Trade,
    configured_id,
    save_wallet_balance,
    wallet_balance,
)
from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import command_type, unsigned_arguments

REQUEST = 12396
SYNC = 10158
BUY = 10941
HOURGLASS_SYNC = 10787
OPEN_LIMIT_SHOP_FIELD = 690
ONLY_BOUND = 0
DAILY = 1
ORDINARY_SHOP_TYPE = 0
TIMED_SHOP_TYPES = (1, 3)
MAX_ROLE_LEVEL = 200


@dataclass(frozen=True)
class DailyLimitOffer:
    """Define the displayed discount and personal daily quota of one offer."""

    item_id: int
    stack: int
    price: int
    discount: int
    limit: int
    expires_at: int
    show_sort: int
    shop_type: int
    max_level: int = MAX_ROLE_LEVEL
    starts_at: int = 0

    def active_at(self, now):
        """Check the half-open availability window for display and settlement.

        Args:
            now: World clock time in Unix seconds.

        Returns:
            Whether the offer has started and has not expired.
        """
        return self.starts_at <= now < self.expires_at

    def available_at(self, now, level):
        """Check whether the offer is open to a character at this level.

        Args:
            now: World clock time in Unix seconds.
            level: Current character level.

        Returns:
            Whether the sale window and inclusive maximum level admit the character.
        """
        return self.active_at(now) and level <= self.max_level


@dataclass(frozen=True)
class LimitShop:
    """Serve the versioned catalogue and settle eligible bound-ingot purchases."""

    version: int
    starting_bound_ingots: int
    offers: dict[int, DailyLimitOffer]

    def active_offer_indices(self, now):
        """Return the offers whose time windows are currently open.

        Args:
            now: World clock time in Unix seconds.

        Returns:
            Offer indices that are active, before character eligibility filtering.
        """
        return {index for index, offer in self.offers.items() if offer.active_at(now)}

    def ordinary_status(self, now, level):
        """Check the ordinary offer window independently of Time Store.

        Args:
            now: World clock time in Unix seconds.
            level: Current character level.

        Returns:
            Whether at least one ordinary offer is available to the character.
        """
        return any(
            offer.shop_type == ORDINARY_SHOP_TYPE and offer.available_at(now, level) for offer in self.offers.values()
        )

    def snapshot(self, database, role, now, *, bought=False):
        """Encode columns in the same offer order expected by the client.

        Args:
            database: Connection reading committed or in-transaction quotas.
            role: Authenticated character, including its current level.
            now: World clock time in Unix seconds.
            bought: Whether this snapshot follows a successful purchase.

        Returns:
            Encoded 10158 body containing only currently available offers.
        """
        counts = limit_shop.daily_counts(database, role["id"], world_day(now))
        row_type = command_type(SYNC)
        rows = [row_type(f1=self.version).SerializeToString()]
        for index, offer in sorted(self.offers.items()):
            if not offer.available_at(now, role["level"]):
                continue
            timer = ceil(offer.expires_at - now) if offer.shop_type in TIMED_SHOP_TYPES else int(now)
            snapshot = row_type()
            snapshot.f2.append(offer.item_id)
            snapshot.f3.append(offer.stack)
            snapshot.f4.append(BOUND_INGOTS)
            snapshot.f5.append(offer.price)
            snapshot.f6.append(offer.discount)
            purchased = counts.get(index, 0)
            snapshot.f7.append(0 if purchased is None else max(0, offer.limit - purchased))
            snapshot.f8.append(-1)
            snapshot.f9.append(index)
            snapshot.f10.append(offer.show_sort)
            snapshot.f11.append(timer)
            snapshot.f12.append(DAILY)
            snapshot.f14.append(False)
            snapshot.f15.append(offer.shop_type)
            snapshot.f16.append(offer.max_level)
            snapshot.f17.append(-1)
            rows.append(snapshot.SerializeToString())
        rows.append(row_type(f13=bought).SerializeToString())
        return b"".join(rows)

    def buy(self, database, role, bag, payload, *, now, grant=add_items, decoded=None):
        """Write item, wallet and daily quota as one local purchase.

        Args:
            database: Connection in the caller's immediate transaction.
            role: Authenticated character, including its level in this transaction.
            bag: Backpack profile for the configured items.
            payload: Proposed catalogue version, offer, quantity and payment mode.
            decoded: Optional request model from the dispatcher.
            grant: Deliver the complete order inside the purchase transaction.
            now: World clock time in Unix seconds.

        Returns:
            The trade and its catalogue update, or None for a refusal.

        Raises:
            IntegrityError: A purchase write did not persist.
        """
        if (order := unsigned_arguments(BUY, payload, 4, decoded=decoded)) is None:
            return None
        version, index, count, buy_type = order
        offer = self.offers.get(index)
        if (
            version != self.version
            or offer is None
            or not offer.available_at(now, role["level"])
            or buy_type != ONLY_BOUND
            or not 1 <= count <= MAX_PURCHASE_QUANTITY
        ):
            return None
        role_id = role["id"]
        day = world_day(now)
        purchased = limit_shop.daily_counts(database, role_id, day, index=index).get(index, 0)
        if purchased is None:
            return None
        quantity = purchased + count
        balance = wallet_balance(database, role_id, BOUND_INGOTS, self.starting_bound_ingots) - count * offer.discount
        if quantity > offer.limit or balance < 0:
            return None
        slots = grant(database, role_id, bag, offer.item_id, offer.stack * count)
        if slots is None:
            return None
        save_wallet_balance(database, role_id, BOUND_INGOTS, balance)
        limit_shop.save_daily_count(database, role_id, index, day, quantity)
        return Trade(slots, BOUND_INGOTS, balance), self.snapshot(database, role, now, bought=True)


def parse_limit_shop(config, bag):
    """Load a versioned catalogue with a starting balance and authored daily offers.

    Args:
        config: Optional dictionary containing the catalogue fields.
        bag: Backpack defining the offered items.

    Returns:
        The parsed local catalogue, or None if disabled.

    Raises:
        ValueError: The catalogue or one of its offers is out of range.
    """
    if config is None:
        return None
    if (
        bag is None
        or not isinstance(config, dict)
        or config.keys() - {"enabled"} != {"version", "starting_bound_ingots", "offers"}
    ):
        raise ValueError("A Limit Shop requires a backpack, catalogue version, balance and offers")
    enabled = config.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError("Limit Shop enabled flag must be a boolean")
    version, balance, entries = config["version"], config["starting_bound_ingots"], config["offers"]
    if (
        not positive_item_integer(version)
        or type(balance) is not int
        or not 0 <= balance <= MAX_BALANCE
        or not isinstance(entries, dict)
        or not entries
    ):
        raise ValueError("Invalid Limit Shop version, starting balance or offers")
    offers = {}
    optional = {"max_level", "starts_at"}
    required_fields = DailyLimitOffer.__dataclass_fields__.keys() - optional
    for key, entry in entries.items():
        if not isinstance(entry, dict) or entry.keys() - optional != required_fields:
            raise ValueError("Invalid daily Limit Shop offer fields")
        max_level = entry.get("max_level", MAX_ROLE_LEVEL)
        starts_at = entry.get("starts_at", 0)
        if (
            type(max_level) is not int
            or not 1 <= max_level <= MAX_ROLE_LEVEL
            or not all(
                positive_item_integer(entry[field])
                for field in ("item_id", "stack", "price", "discount", "limit", "show_sort")
            )
            or not 0 < entry["discount"] <= entry["price"]
            or type(entry["shop_type"]) is not int
            or not 0 <= entry["shop_type"] <= 3
            or type(entry["expires_at"]) is not int
            or type(starts_at) is not int
            or not 0 <= starts_at < entry["expires_at"] < 2**53
            or entry["item_id"] not in bag.items
        ):
            raise ValueError("Invalid daily Limit Shop offer")
        index = 0 if key == "0" else configured_id(key)
        offers[index] = DailyLimitOffer(**entry)
    return LimitShop(version, balance, offers) if enabled else None
