"""Persistent purchases during a saved Global TokenExchangeShop event."""

from dataclasses import dataclass
from datetime import datetime
from sqlite3 import IntegrityError

from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_mall import DATE_FORMAT, shop_date
from pwm.game.global_shop import MAX_BALANCE, YUANBAO, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

TOKEN_SHOP_BUY = 10400
TOKEN_SHOP_STATE = 10443
TOKEN_SHOP_REQUEST = 11431
TOKEN_SHOP_BUY_COINS = 12824
OPEN_TOKEN_SHOP = 1345
TOKEN_WALLET_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_token_shop_wallet (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        version INTEGER NOT NULL,
        coins INTEGER NOT NULL CHECK (coins >= 0),
        purchased INTEGER NOT NULL CHECK (purchased >= 0),
        PRIMARY KEY (character_id, version)
    )
"""
TOKEN_COUNT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_token_shop_counts (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        version INTEGER NOT NULL,
        save_index INTEGER NOT NULL,
        purchased INTEGER NOT NULL CHECK (purchased > 0),
        PRIMARY KEY (character_id, version, save_index)
    )
"""


@dataclass(frozen=True)
class TokenOffer:
    goods_id: int
    save_index: int
    item_id: int
    stack: int
    count_limit: int
    min_level: int
    price: int


@dataclass(frozen=True)
class TokenShop:
    version: int
    start: int
    end: int
    min_level: int
    starting_yuanbao: int
    coin_price: int
    coin_limit: int
    token_limit: int
    max_save_index: int
    offer: TokenOffer
    enabled: bool = True

    def open(self, level, now):
        """Check whether the character can use the current event shop.

        Args:
            level: Character level.
            now: Server time as a Unix timestamp.

        Returns:
            Whether the flag, minimum level and calendar window allow access.
        """
        return self.enabled and level >= self.min_level and self.start <= shop_date(now) <= self.end

    def wallet(self, database, role_id):
        row = database.execute(
            """
            SELECT coins, purchased FROM global_token_shop_wallet WHERE character_id = ? AND version = ?
        """,
            (role_id, self.version),
        ).fetchone()
        return tuple(row) if row is not None else (0, 0)

    def save_wallet(self, database, role_id, coins, purchased):
        """Store the event balance and its coin purchase count together.

        Args:
            database: Connection in the caller's write transaction.
            role_id: Role whose event wallet is changing.
            coins: Available event coins after the operation.
            purchased: Number of coins bought during this event version.

        Raises:
            IntegrityError: The event wallet row was not written.
        """
        saved = database.execute(
            """
            INSERT INTO global_token_shop_wallet (character_id, version, coins, purchased) VALUES (?, ?, ?, ?)
            ON CONFLICT (character_id, version) DO UPDATE SET coins = excluded.coins, purchased = excluded.purchased
        """,
            (role_id, self.version, coins, purchased),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the token shop wallet")

    def status(self, database, role_id):
        coins, purchased_coins = self.wallet(database, role_id)
        counts = [0] * (self.max_save_index + 2)
        for index, count in database.execute(
            """
            SELECT save_index, purchased FROM global_token_shop_counts WHERE character_id = ? AND version = ?
        """,
            (role_id, self.version),
        ):
            if 0 <= index <= self.max_save_index:
                counts[index] = count
        counts[-1] = purchased_coins
        return b"".join(integer(1, count) for count in counts) + integer(2, coins)

    def buy_coins(self, database, role_id, count):
        """Exchange the local YuanBao wallet for event coins within the caller's transaction."""
        coins, purchased = self.wallet(database, role_id)
        if not positive_item_integer(count) or purchased + count > self.coin_limit or coins + count > self.token_limit:
            return None
        balance = wallet_balance(database, role_id, YUANBAO, self.starting_yuanbao) - self.coin_price * count
        if balance < 0:
            return None
        self.save_wallet(database, role_id, coins + count, purchased + count)
        save_wallet_balance(database, role_id, YUANBAO, balance)
        return balance

    def buy_offer(self, database, role, bag, goods_id, count, quoted_cost):
        """Debit event coins, grant the item and update its purchase count.

        Args:
            database: Connection in the caller's write transaction.
            role: Character record for the buyer.
            bag: Backpack profile for the purchased item.
            goods_id: Identifier of the requested offer.
            count: Number of offer units requested.
            quoted_cost: Total cost confirmed by the client.

        Returns:
            Changed backpack slots or None when the purchase is ineligible.

        Raises:
            IntegrityError: A required write was skipped.
        """
        offer = self.offer
        if (
            goods_id != offer.goods_id
            or role["level"] < offer.min_level
            or not positive_item_integer(count)
            or count > offer.count_limit
            or count * offer.price != quoted_cost
        ):
            return None
        role_id = role["id"]
        coins, bought_coins = self.wallet(database, role_id)
        saved = database.execute(
            """
            SELECT purchased FROM global_token_shop_counts WHERE character_id = ? AND version = ? AND save_index = ?
        """,
            (role_id, self.version, offer.save_index),
        ).fetchone()
        bought = (saved[0] if saved else 0) + count
        if bought > offer.count_limit or coins < quoted_cost:
            return None
        slots = add_items(database, role_id, bag, offer.item_id, offer.stack * count)
        if slots is None:
            return None
        self.save_wallet(database, role_id, coins - quoted_cost, bought_coins)
        saved = database.execute(
            """
            INSERT INTO global_token_shop_counts (character_id, version, save_index, purchased) VALUES (?, ?, ?, ?)
            ON CONFLICT (character_id, version, save_index) DO UPDATE SET purchased = excluded.purchased
        """,
            (role_id, self.version, offer.save_index, bought),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the token shop purchase count")
        return slots


def parse_token_shop(config, bag):
    """Load a configured event shop and validate its offer against the bag.

    Args:
        config: Event profile, optionally disabled with a boolean flag.
        bag: Backpack profile containing the offered item.

    Returns:
        The validated shop, or None when no event profile is configured.

    Raises:
        ValueError: The profile contains invalid settings or incompatible items.
    """
    if config is None:
        return None
    keys = TokenShop.__dataclass_fields__.keys() - {"enabled"}
    if not isinstance(config, dict) or config.keys() - {"enabled"} != keys or bag is None:
        raise ValueError("Token Exchange requires a backpack, an event window and its offer")
    if type(config.get("enabled", True)) is not bool:
        raise ValueError("Token Exchange enabled flag must be a boolean")
    excluded = {"offer", "starting_yuanbao", "start", "end", "max_save_index"}
    if (
        not all(positive_item_integer(config[key]) for key in keys - excluded)
        or type(config["starting_yuanbao"]) is not int
        or not 0 <= config["starting_yuanbao"] <= MAX_BALANCE
        or type(config["max_save_index"]) is not int
        or not 0 <= config["max_save_index"] < 100
        or config["coin_limit"] > config["token_limit"]
    ):
        raise ValueError("Invalid Token Exchange prices, limits or wallet")
    for date in (config["start"], config["end"]):
        if type(date) is not int or len(str(date)) != 14:
            raise ValueError("Token Exchange dates must use YYYYMMDDHHMMSS")
        datetime.strptime(str(date), DATE_FORMAT)
    if config["start"] > config["end"]:
        raise ValueError("Token Exchange end precedes its start")
    offer = config["offer"]
    required = TokenOffer.__dataclass_fields__.keys()
    if (
        not isinstance(offer, dict)
        or offer.keys() != required
        or not all(positive_item_integer(offer[key]) for key in required - {"save_index"})
        or type(offer["save_index"]) is not int
        or not 0 <= offer["save_index"] <= config["max_save_index"]
        or offer["item_id"] not in bag.items
    ):
        raise ValueError("Invalid Token Exchange offer")
    return TokenShop(**(config | {"offer": TokenOffer(**offer)}))


def token_shop_arguments(message, payload):
    fields = {1: 0} if message == TOKEN_SHOP_BUY_COINS else {1: 0, 2: 0, 3: 0}
    try:
        values = list(scalar_fields(payload, wire_types=fields))
    except (IndexError, ValueError):
        return None
    parsed = dict(values)
    if len(values) == len(fields) and parsed.keys() == fields.keys():
        return tuple(parsed[index] for index in fields)
