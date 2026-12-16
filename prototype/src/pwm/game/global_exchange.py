"""Daily settlement for static reward exchanges."""

from dataclasses import dataclass
from sqlite3 import Error, IntegrityError

from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_shop import (
    BOUNTY_ORDERS,
    CURRENCY_BALANCE_LIMITS,
    GLORY_COIN,
    HONOR_COIN,
    Trade,
    save_wallet_balance,
    wallet_balance,
)
from pwm.game.global_shop import EXCHANGE_BUY as EXCHANGE_BUY
from pwm.game.global_world_time import reset_hour_override, world_day
from pwm.protocol.global_wire import integer

EXCHANGE_COUNT = 12204
HERO_OFFER = 1
STONE_OFFERS = {8: (2, HONOR_COIN, 2000), 102: (4, BOUNTY_ORDERS, 2033)}
EXCHANGE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_exchange_counts (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        day INTEGER NOT NULL,
        offer_id INTEGER NOT NULL,
        purchased INTEGER NOT NULL CHECK (purchased > 0),
        PRIMARY KEY (character_id, day, offer_id)
    )
"""


def create_exchange_schema(database):
    """Preserve pre-existing Hero purchases when adding independent offer counters."""
    database.execute(EXCHANGE_SCHEMA)
    if "offer_id" in {row[1] for row in database.execute("PRAGMA table_info(global_exchange_counts)")}:
        return
    database.execute("SAVEPOINT migrate_exchange")
    try:
        database.execute("ALTER TABLE global_exchange_counts RENAME TO global_hero_counts")
        database.execute(EXCHANGE_SCHEMA)
        database.execute(
            """
            INSERT INTO global_exchange_counts (character_id, day, offer_id, purchased)
            SELECT character_id, day, ?, purchased FROM global_hero_counts
        """,
            (HERO_OFFER,),
        )
        database.execute("DROP TABLE global_hero_counts")
    except Error:
        database.execute("ROLLBACK TO migrate_exchange")
        raise
    finally:
        database.execute("RELEASE migrate_exchange")


@dataclass(frozen=True)
class Offer:
    currency: int
    item_id: int
    price: int
    daily_limit: int
    max_purchase: int
    min_level: int
    bound: bool


@dataclass(frozen=True)
class DailyExchange:
    starting_glory_coins: int
    day_start_hour_utc: int | None
    offers: dict[int, Offer]

    def day(self, now):
        return world_day(now, hour_utc=self.day_start_hour_utc)

    def purchased(self, database, role_id, day, offer_id):
        saved = database.execute(
            """
            SELECT purchased FROM global_exchange_counts WHERE character_id = ? AND day = ? AND offer_id = ?
        """,
            (role_id, day, offer_id),
        ).fetchone()
        return saved[0] if saved else 0

    def buy(self, database, role, bag, offer_id, count, day):
        """Settle a purchase within the caller's write transaction.

        Args:
            database: SQLite connection used for the transaction.
            role: Character record for the buyer.
            bag: Backpack profile for the purchased items.
            offer_id: Client's exchange offer identifier.
            count: Number of items requested.
            day: Purchase period calculated by the exchange.

        Returns:
            The trade and new daily count, or None if the purchase is ineligible.

        Raises:
            IntegrityError: A purchase write was skipped.
        """
        offer = self.offers.get(offer_id)
        if not offer or not 1 <= count <= offer.max_purchase or role["level"] < offer.min_level:
            return None
        role_id = role["id"]
        purchased = self.purchased(database, role_id, day, offer_id) + count
        initial = self.starting_glory_coins if offer.currency == GLORY_COIN else 0
        balance = wallet_balance(database, role_id, offer.currency, initial) - offer.price * count
        if purchased > offer.daily_limit or balance < 0:
            return None
        slots = add_items(database, role_id, bag, offer.item_id, count, bound=offer.bound)
        if slots is None:
            return None
        save_wallet_balance(database, role_id, offer.currency, balance)
        saved = database.execute(
            """
            INSERT INTO global_exchange_counts (character_id, day, offer_id, purchased) VALUES (?, ?, ?, ?)
            ON CONFLICT (character_id, day, offer_id) DO UPDATE SET purchased = excluded.purchased
        """,
            (role_id, day, offer_id, purchased),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the daily exchange count")
        return Trade(slots, offer.currency, balance), purchased


def parse_exchange(config, bag):
    if config is None:
        return None
    if (
        not isinstance(config, dict)
        or bag is None
        or config.keys() - {"day_start_hour_utc"} != {"starting_glory_coins", "offers"}
    ):
        raise ValueError("Hero's Order exchange requires a backpack, GloryCoins and daily offers")
    balance, hour, offers = config["starting_glory_coins"], reset_hour_override(config), config["offers"]
    if type(balance) is not int or not 0 <= balance <= CURRENCY_BALANCE_LIMITS[GLORY_COIN]:
        raise ValueError("Invalid Hero's Order balance or UTC reset hour")
    allowed = {str(HERO_OFFER), *map(str, STONE_OFFERS)}
    if not isinstance(offers, dict) or str(HERO_OFFER) not in offers or offers.keys() - allowed:
        raise ValueError("Expected Hero's Order and optional daily stone offers")
    required = {"item_id", "price", "daily_limit", "max_purchase", "min_level", "bound"}
    parsed = {}
    for key, offer in offers.items():
        if (
            not isinstance(offer, dict)
            or offer.keys() != required
            or type(offer["bound"]) is not bool
            or not all(positive_item_integer(offer[field]) for field in required - {"bound"})
            or offer["item_id"] not in bag.items
            or offer["max_purchase"] > offer["daily_limit"]
        ):
            raise ValueError("Invalid daily exchange item, price or eligibility")
        offer_id = int(key)
        currency = GLORY_COIN
        if offer_id in STONE_OFFERS:
            _, currency, item = STONE_OFFERS[offer_id]
            if offer["item_id"] != item or not offer["bound"]:
                raise ValueError("Invalid bound stone exchange item")
        parsed[offer_id] = Offer(currency, **offer)
    return DailyExchange(balance, hour, parsed)


def exchange_count_message(offer_id, purchased):
    return integer(1, 0) + integer(2, offer_id) + integer(3, purchased)
