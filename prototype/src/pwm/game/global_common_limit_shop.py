"""Dynamic offers and per-role quotas for the authored Common Limit Shop."""

import json
from collections import defaultdict
from dataclasses import dataclass, field
from sqlite3 import IntegrityError

from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_shop import (
    CURRENCY_BALANCE_LIMITS,
    MAX_BALANCE,
    MAX_PURCHASE_QUANTITY,
    SILVER_COIN,
    ZHENBAO_COIN,
    Trade,
    configured_id,
    save_wallet_balance,
    wallet_balance,
)
from pwm.game.global_world_time import world_week_start
from pwm.protocol.global_wire import integer, scalar_fields

REQUEST_COMMON_LIMIT_SHOP = 12846
SYNC_COMMON_LIMIT_SHOP = 11547
BUY_COMMON_LIMIT_SHOP = 11120
PAVILION_SHOP_TYPE = 2
OPEN_PAVILION_FIELD = 1301
NO_EXPIRY = -1
PURCHASE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_common_limit_purchases (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        goods_index INTEGER NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        PRIMARY KEY (character_id, goods_index)
    )
"""
WEEKLY_PURCHASE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_common_limit_weekly_purchases (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        goods_index INTEGER NOT NULL,
        week_start INTEGER NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        PRIMARY KEY (character_id, goods_index, week_start)
    )
"""


def monday_utc_start(now):
    """Keep the original shop date key, which defaults to Monday.

    Args:
        now: Unix timestamp.

    Returns:
        Midnight UTC of the first date in the active game week.
    """
    return world_week_start(now, date_key=True)


@dataclass(frozen=True)
class LimitOffer:
    shop_type: int
    tab_type: int
    item_id: int
    price: int
    limit: int
    expires_at: int
    min_level: int
    currency: int = SILVER_COIN

    def available(self, level, now):
        """Check an offer's role level and sale window.

        The client catalog represents an offer without a countdown with -1.

        Args:
            level: The selected character's current level.
            now: World clock time in Unix seconds.

        Returns:
            Whether the role can buy from the offer at this time.
        """
        return level >= self.min_level and (self.expires_at == NO_EXPIRY or now < self.expires_at)


@dataclass(frozen=True)
class ShopRotation:
    starts_at: int
    page_size: int
    period_seconds: int

    def page_start(self, now, offer_count):
        """Return the first offset in the current page, or None before opening.

        Args:
            now: World clock time in Unix seconds.
            offer_count: Number of offers in the requested shop type.

        Returns:
            An offset into the sorted offers, or None when no page is active.
        """
        if now < self.starts_at or not offer_count:
            return None
        page_count = (offer_count + self.page_size - 1) // self.page_size
        period = (int(now) - self.starts_at) // self.period_seconds
        return (period % page_count) * self.page_size


@dataclass(frozen=True)
class CommonLimitShop:
    starting_silver: int
    offers: dict[int, LimitOffer]
    weekly_quota: bool = False
    starting_zhenbao_coin: int | None = None
    rotation: ShopRotation | None = None
    _indices_by_type: dict[int, tuple[int, ...]] = field(init=False, repr=False, compare=False)
    _positions: dict[int, int] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        """Index all offers by shop type and number their positions for rotation."""
        groups = defaultdict(list)
        for index in sorted(self.offers):
            groups[self.offers[index].shop_type].append(index)
        object.__setattr__(self, "_indices_by_type", {kind: tuple(indices) for kind, indices in groups.items()})
        positions = {}
        if self.rotation is not None:
            positions = {index: position for indices in groups.values() for position, index in enumerate(indices)}
        object.__setattr__(self, "_positions", positions)

    def snapshot(self, database, role, shop_type, now, *, bought=False):
        """Report eligible offers and their current personal purchase limits.

        Use the captured catalog sentinel for offers without a countdown.

        Args:
            database: SQLite connection used for the current purchase or read.
            role: Authenticated character receiving the list.
            shop_type: Requested shop represented in the client protocol.
            now: World clock time in Unix seconds.
            bought: Whether the list follows a committed purchase.
        Returns:
            A snapshot with parallel fields in the same offer order.
        """
        indices = self._indices_by_type.get(shop_type, ())
        if self.rotation is not None:
            start = self.rotation.page_start(now, len(indices))
            indices = () if start is None else indices[start : start + self.rotation.page_size]
        available = {index: offer for index in indices if (offer := self.offers[index]).available(role["level"], now)}
        if not available:
            return integer(11, bought)

        goods = json.dumps(list(available))
        if self.weekly_quota:
            counts = dict(
                database.execute(
                    "SELECT goods_index, quantity FROM global_common_limit_weekly_purchases "
                    "WHERE character_id = ? AND week_start = ? AND goods_index IN (SELECT value FROM json_each(?))",
                    (role["id"], monday_utc_start(now), goods),
                )
            )
        else:
            counts = dict(
                database.execute(
                    "SELECT goods_index, quantity FROM global_common_limit_purchases "
                    "WHERE character_id = ? AND goods_index IN (SELECT value FROM json_each(?))",
                    (role["id"], goods),
                )
            )
        fields = []
        for index, offer in available.items():
            remaining = NO_EXPIRY if offer.expires_at == NO_EXPIRY else int(offer.expires_at - now)
            values = (
                offer.shop_type,
                offer.item_id,
                offer.tab_type,
                offer.currency,
                offer.price,
                max(0, offer.limit - counts.get(index, 0)),
                index,
                index,
                remaining,
                0,
            )
            fields.extend(integer(tag, value) for tag, value in enumerate(values, 1))
        return b"".join(fields) + integer(11, bought)

    def buy(self, database, role, bag, index, count, quote, *, now):
        """Update the wallet, item and personal quota in the same transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role: Authenticated character buying the offer.
            bag: Backpack profile for item and capacity rules.
            index: Goods index sent by the client.
            count: Number of units requested.
            quote: Client's total expected cost in the offer currency.
            now: World clock time in Unix seconds.
        Returns:
            The trade and updated offer snapshot, or None on rejection.
        Raises:
            IntegrityError: A wallet, inventory, or quota write was skipped.
        """
        offer = self.offers.get(index)
        if (
            offer is None
            or not offer.available(role["level"], now)
            or not 1 <= count <= MAX_PURCHASE_QUANTITY
            or count * offer.price != quote
            or not positive_item_integer(quote)
        ):
            return None
        if self.rotation is not None:
            start = self.rotation.page_start(now, len(self._indices_by_type[offer.shop_type]))
            if start is None or not start <= self._positions[index] < start + self.rotation.page_size:
                return None
        role_id = role["id"]
        week_start = monday_utc_start(now) if self.weekly_quota else None
        if self.weekly_quota:
            row = database.execute(
                """
                SELECT quantity FROM global_common_limit_weekly_purchases
                WHERE character_id = ? AND goods_index = ? AND week_start = ?
            """,
                (role_id, index, week_start),
            ).fetchone()
        else:
            row = database.execute(
                """
                SELECT quantity FROM global_common_limit_purchases WHERE character_id = ? AND goods_index = ?
            """,
                (role_id, index),
            ).fetchone()
        purchased = (row[0] if row else 0) + count
        initial = self.starting_zhenbao_coin if offer.currency == ZHENBAO_COIN else self.starting_silver
        balance = wallet_balance(database, role_id, offer.currency, initial) - quote
        if purchased > offer.limit or balance < 0:
            return None
        slots = add_items(database, role_id, bag, offer.item_id, count)
        if slots is None:
            return None
        save_wallet_balance(database, role_id, offer.currency, balance)
        if self.weekly_quota:
            saved = database.execute(
                """
                INSERT INTO global_common_limit_weekly_purchases
                    (character_id, goods_index, week_start, quantity) VALUES (?, ?, ?, ?)
                ON CONFLICT (character_id, goods_index, week_start)
                DO UPDATE SET quantity = excluded.quantity
            """,
                (role_id, index, week_start, purchased),
            )
        else:
            saved = database.execute(
                """
                INSERT INTO global_common_limit_purchases (character_id, goods_index, quantity) VALUES (?, ?, ?)
                ON CONFLICT (character_id, goods_index) DO UPDATE SET quantity = excluded.quantity
            """,
                (role_id, index, purchased),
            )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the limited shop quota")
        return Trade(slots, offer.currency, balance), self.snapshot(database, role, offer.shop_type, now, bought=True)


def parse_common_limit_shop(config, bag):
    """Load an authored catalog and validate its reference items.

    An offer can expire at a positive Unix timestamp or use -1 for no sale
    deadline. The purchase quota is checked independently of that deadline.

    Args:
        config: Optional dictionary with offers and starting balances.
        bag: The game's backpack profile for resolving offered items.

    Returns:
        The parsed catalog, or None when no catalog was configured.

    Raises:
        ValueError: A catalog or offer has unsupported fields or values.
    """
    if config is None:
        return None
    if (
        bag is None
        or not isinstance(config, dict)
        or config.keys() - {"starting_silver", "starting_zhenbao_coin", "offers", "weekly_quota", "rotation"}
        or not {"starting_silver", "offers"} <= config.keys()
        or type(config.get("weekly_quota", False)) is not bool
    ):
        raise ValueError("Common Limit Shop requires a backpack, starting silver and offers")
    rotation = None
    if "rotation" in config:
        settings = config["rotation"]
        if (
            not isinstance(settings, dict)
            or settings.keys() != {"starts_at", "page_size", "period_seconds"}
            or any(type(value) is not int for value in settings.values())
            or settings["starts_at"] < 0
            or settings["page_size"] < 1
            or settings["period_seconds"] < 1
        ):
            raise ValueError("Invalid Common Limit Shop rotation")
        rotation = ShopRotation(**settings)
    silver, entries = config["starting_silver"], config["offers"]
    if type(silver) is not int or not 0 <= silver <= MAX_BALANCE or not isinstance(entries, dict) or not entries:
        raise ValueError("Invalid Common Limit Shop balance or offers")
    offers = {}
    required_fields = LimitOffer.__dataclass_fields__.keys() - {"currency"}
    for key, entry in entries.items():
        if not isinstance(entry, dict) or entry.keys() - {"currency"} != required_fields:
            raise ValueError("Invalid Common Limit Shop offer")
        currency = entry.get("currency", SILVER_COIN)
        expires_at = entry["expires_at"]
        if (
            type(currency) is not int
            or currency not in (SILVER_COIN, ZHENBAO_COIN)
            or not all(
                positive_item_integer(entry[key]) for key in ("shop_type", "item_id", "price", "limit", "min_level")
            )
            or type(entry["tab_type"]) is not int
            or not 0 <= entry["tab_type"] < 2**31
            or type(expires_at) is not int
            or not (expires_at == NO_EXPIRY or 0 < expires_at < 2**53)
            or entry["item_id"] not in bag.items
        ):
            raise ValueError("Invalid Common Limit Shop offer")
        offers[configured_id(key)] = LimitOffer(**entry)
    starting_zhenbao = config.get("starting_zhenbao_coin")
    if "starting_zhenbao_coin" in config:
        if type(starting_zhenbao) is not int or not 0 <= starting_zhenbao <= CURRENCY_BALANCE_LIMITS[ZHENBAO_COIN]:
            raise ValueError("Invalid Common Limit Shop starting_zhenbao_coin balance")
    elif any(offer.currency == ZHENBAO_COIN for offer in offers.values()):
        raise ValueError("ZhenBaoCoin offers require an explicit starting_zhenbao_coin balance")
    return CommonLimitShop(silver, offers, config.get("weekly_quota", False), starting_zhenbao, rotation)


def common_limit_arguments(payload, count):
    """Decode consecutive varint fields in the query or purchase request."""
    tags = dict.fromkeys(range(1, count + 1), 0)
    try:
        fields = list(scalar_fields(payload, wire_types=tags))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == count and values.keys() == tags.keys():
        return tuple(values[tag] for tag in tags)
