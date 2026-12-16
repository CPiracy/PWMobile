"""Ordinary Global limited offers in the authored bound-ingot wallet."""

from dataclasses import dataclass
from math import ceil
from sqlite3 import IntegrityError

from pwm.game.global_common_limit_shop import common_limit_arguments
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
from pwm.protocol.global_wire import integer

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
PURCHASE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_limit_shop_purchases (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        goods_index INTEGER NOT NULL,
        day INTEGER NOT NULL,
        quantity INTEGER NOT NULL CHECK(quantity > 0),
        PRIMARY KEY(character_id, goods_index)
    )
"""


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


@dataclass(frozen=True)
class LimitShop:
    """Serve the versioned catalogue and settle eligible bound-ingot purchases."""

    version: int
    starting_bound_ingots: int
    offers: dict[int, DailyLimitOffer]

    def snapshot(self, database, role_id, now, *, bought=False):
        """Encode columns in the same offer order expected by the client.

        Args:
            database: Connection reading committed or in-transaction quotas.
            role_id: Character receiving the catalogue.
            now: World clock time in Unix seconds.
            bought: Whether this snapshot follows a successful purchase.

        Returns:
            Encoded 10158 body containing only currently available offers.
        """
        counts = dict(
            database.execute(
                "SELECT goods_index, quantity FROM global_limit_shop_purchases WHERE character_id = ? AND day = ?",
                (role_id, world_day(now)),
            )
        )
        fields = [integer(1, self.version)]
        for index, offer in sorted(self.offers.items()):
            if now >= offer.expires_at:
                continue
            timer = ceil(offer.expires_at - now) if offer.shop_type in TIMED_SHOP_TYPES else int(now)
            row = (
                offer.item_id,
                offer.stack,
                BOUND_INGOTS,
                offer.price,
                offer.discount,
                max(0, offer.limit - counts.get(index, 0)),
                -1,
                index,
                offer.show_sort,
                timer,
                DAILY,
            )
            fields.extend(integer(tag, value) for tag, value in enumerate(row, start=2))
            fields.extend(
                integer(tag, value) for tag, value in enumerate((0, offer.shop_type, offer.max_level, -1), start=14)
            )
        return b"".join(fields) + integer(13, bought)

    def buy(self, database, role, bag, payload, *, now):
        """Write item, wallet and daily quota as one local purchase.

        Args:
            database: Connection in the caller's immediate transaction.
            role: Authenticated character, including its level in this transaction.
            bag: Backpack profile for the configured items.
            payload: Proposed catalogue version, offer, quantity and payment mode.
            now: World clock time in Unix seconds.

        Returns:
            The trade and its catalogue update, or None for a refusal.

        Raises:
            IntegrityError: A purchase write did not persist.
        """
        if (order := common_limit_arguments(payload, 4)) is None:
            return None
        version, index, count, buy_type = order
        offer = self.offers.get(index)
        if (
            version != self.version
            or offer is None
            or now >= offer.expires_at
            or buy_type != ONLY_BOUND
            or role["level"] > offer.max_level
            or not 1 <= count <= MAX_PURCHASE_QUANTITY
        ):
            return None
        role_id = role["id"]
        day = world_day(now)
        previous = database.execute(
            """
            SELECT quantity FROM global_limit_shop_purchases
            WHERE character_id = ? AND goods_index = ? AND day = ?
        """,
            (role_id, index, day),
        ).fetchone()
        quantity = (previous[0] if previous is not None else 0) + count
        balance = wallet_balance(database, role_id, BOUND_INGOTS, self.starting_bound_ingots) - count * offer.discount
        if quantity > offer.limit or balance < 0:
            return None
        slots = add_items(database, role_id, bag, offer.item_id, offer.stack * count)
        if slots is None:
            return None
        save_wallet_balance(database, role_id, BOUND_INGOTS, balance)
        if (
            database.execute(
                """
            INSERT INTO global_limit_shop_purchases(character_id, goods_index, day, quantity)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(character_id, goods_index) DO UPDATE SET day = excluded.day, quantity = excluded.quantity
        """,
                (role_id, index, day, quantity),
            ).rowcount
            != 1
        ):
            raise IntegrityError("Could not save the ordinary limited shop quota")
        return Trade(slots, BOUND_INGOTS, balance), self.snapshot(database, role_id, now, bought=True)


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
    if bag is None or not isinstance(config, dict) or config.keys() != {"version", "starting_bound_ingots", "offers"}:
        raise ValueError("A Limit Shop requires a backpack, catalogue version, balance and offers")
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
    required_fields = DailyLimitOffer.__dataclass_fields__.keys() - {"max_level"}
    for key, entry in entries.items():
        if not isinstance(entry, dict) or entry.keys() - {"max_level"} != required_fields:
            raise ValueError("Invalid daily Limit Shop offer fields")
        max_level = entry.get("max_level", MAX_ROLE_LEVEL)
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
            or not 0 < entry["expires_at"] < 2**53
            or entry["item_id"] not in bag.items
        ):
            raise ValueError("Invalid daily Limit Shop offer")
        index = 0 if key == "0" else configured_id(key)
        offers[index] = DailyLimitOffer(**entry)
    return LimitShop(version, balance, offers)
