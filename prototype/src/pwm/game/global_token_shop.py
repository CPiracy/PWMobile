"""Persistent purchases during a saved Global TokenExchangeShop event."""

from dataclasses import dataclass
from datetime import datetime

from pwm.db import token_shop
from pwm.db.token_shop import TOKEN_COUNT_SCHEMA as TOKEN_COUNT_SCHEMA
from pwm.db.token_shop import TOKEN_WALLET_SCHEMA as TOKEN_WALLET_SCHEMA
from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_mall import DATE_FORMAT, shop_date
from pwm.game.global_shop import MAX_BALANCE, YUANBAO, save_wallet_balance, wallet_balance
from pwm.protocol.catalog import command_type, unsigned_arguments

TOKEN_SHOP_BUY = 10400
TOKEN_SHOP_STATE = 10443
TOKEN_SHOP_REQUEST = 11431
TOKEN_SHOP_BUY_COINS = 12824
OPEN_TOKEN_SHOP = 1345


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
        return level >= self.min_level and self.schedule_state(now) == "active"

    def schedule_state(self, now):
        """Describe event availability independently of the character level.

        Args:
            now: World time in Unix seconds.

        Returns:
            The operator override or the position relative to the inclusive window.
        """
        if not self.enabled:
            return "disabled"
        date = shop_date(now)
        if date < self.start:
            return "upcoming"
        return "expired" if date > self.end else "active"

    def wallet(self, database, role_id):
        """Read the available coins and the total bought this event."""
        return token_shop.wallet(database, role_id, self.version)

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
        token_shop.save_wallet(database, role_id, self.version, coins, purchased)

    def status(self, database, role_id):
        """Report the token wallet and counters for this version of the shop.

        Args:
            database: Transaction owned by the calling operation.
            role_id: ID of the affected character.

        Returns:
            Serialized balance and purchase history.
        """
        coins, purchased_coins = self.wallet(database, role_id)
        counts = [0] * (self.max_save_index + 2)
        for index, count in token_shop.counts(database, role_id, self.version).items():
            if 0 <= index <= self.max_save_index:
                counts[index] = count
        counts[-1] = purchased_coins
        return command_type(TOKEN_SHOP_STATE)(f1=counts, f2=coins).SerializeToString()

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

    def buy_offer(self, database, role, bag, goods_id, count, quoted_cost, *, grant=add_items):
        """Debit event coins, grant the item and update its purchase count.

        Args:
            database: Connection in the caller's write transaction.
            role: Character record for the buyer.
            bag: Backpack profile for the purchased item.
            goods_id: Identifier of the requested offer.
            count: Number of offer units requested.
            quoted_cost: Total cost confirmed by the client.
            grant: Deliver the order in the coin transaction.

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
        purchased = token_shop.counts(database, role_id, self.version, index=offer.save_index)
        bought = purchased.get(offer.save_index, 0) + count
        if bought > offer.count_limit or coins < quoted_cost:
            return None
        slots = grant(database, role_id, bag, offer.item_id, offer.stack * count)
        if slots is None:
            return None
        self.save_wallet(database, role_id, coins - quoted_cost, bought_coins)
        token_shop.save_count(database, role_id, self.version, offer.save_index, bought)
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


def token_shop_arguments(message, payload, *, decoded=None):
    """Read the exact number of arguments for buying tokens or redeeming an offer.

    Args:
        message: Token shop purchase command.
        payload: Unmasked Protobuf payload.
        decoded: Model supplied by the dispatcher.

    Returns:
        Nonnegative arguments in field order, or None for invalid input.
    """
    count = 1 if message == TOKEN_SHOP_BUY_COINS else 3
    return unsigned_arguments(message, payload, count, decoded=decoded)
