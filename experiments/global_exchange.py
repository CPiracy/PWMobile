"""Daily settlement for the static Hero's Order exchange."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from global_inventory import add_items, positive_item_integer
from global_shop import CURRENCY_BALANCE_LIMITS, GLORY_COIN, Trade, save_wallet_balance, wallet_balance
from global_wire import integer


EXCHANGE_BUY = 10668
EXCHANGE_COUNT = 12204
HERO_OFFER = 1
EXCHANGE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_exchange_counts (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        day INTEGER NOT NULL,
        purchased INTEGER NOT NULL CHECK (purchased > 0),
        PRIMARY KEY (character_id, day)
    )
"""


@dataclass(frozen=True)
class HeroExchange:
    starting_glory_coins: int
    day_start_hour_utc: int
    item_id: int
    price: int
    daily_limit: int
    max_purchase: int
    min_level: int
    bound: bool

    def day(self, now):
        return (int(now) - self.day_start_hour_utc * 3600) // 86400

    def purchased(self, database, role_id, day):
        saved = database.execute("""
            SELECT purchased FROM global_exchange_counts WHERE character_id = ? AND day = ?
        """, (role_id, day)).fetchone()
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
        if offer_id != HERO_OFFER or not 1 <= count <= self.max_purchase or role["level"] < self.min_level:
            return None
        role_id = role["id"]
        purchased = self.purchased(database, role_id, day) + count
        balance = wallet_balance(database, role_id, GLORY_COIN, self.starting_glory_coins) - self.price * count
        if purchased > self.daily_limit or balance < 0:
            return None
        slots = add_items(database, role_id, bag, self.item_id, count, bound=self.bound)
        if slots is None:
            return None
        save_wallet_balance(database, role_id, GLORY_COIN, balance)
        saved = database.execute("""
            INSERT INTO global_exchange_counts (character_id, day, purchased) VALUES (?, ?, ?)
            ON CONFLICT (character_id, day) DO UPDATE SET purchased = excluded.purchased
        """, (role_id, day, purchased))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the daily exchange count")
        return Trade(slots, GLORY_COIN, balance), purchased


def parse_exchange(config, bag):
    if config is None:
        return None
    if not isinstance(config, dict) or config.keys() != {"starting_glory_coins", "day_start_hour_utc", "offers"} or bag is None:
        raise ValueError("Hero's Order exchange requires a backpack, GloryCoins, a UTC reset hour and one offer")
    balance, hour, offers = (config[key] for key in ("starting_glory_coins", "day_start_hour_utc", "offers"))
    if (type(balance) is not int or not 0 <= balance <= CURRENCY_BALANCE_LIMITS[GLORY_COIN]
            or type(hour) is not int or not 0 <= hour < 24):
        raise ValueError("Invalid Hero's Order balance or UTC reset hour")
    if not isinstance(offers, dict) or offers.keys() != {str(HERO_OFFER)}:
        raise ValueError("Hero's Order exchange requires offer 1")
    offer = offers[str(HERO_OFFER)]
    required = {"item_id", "price", "daily_limit", "max_purchase", "min_level", "bound"}
    if (not isinstance(offer, dict) or offer.keys() != required or type(offer["bound"]) is not bool
            or not all(positive_item_integer(offer[key]) for key in required - {"bound"})
            or offer["item_id"] not in bag.items or offer["max_purchase"] > offer["daily_limit"]):
        raise ValueError("Invalid Hero's Order item, price or eligibility")
    return HeroExchange(balance, hour, **offer)


def exchange_count_message(purchased):
    return integer(1, 0) + integer(2, HERO_OFFER) + integer(3, purchased)
