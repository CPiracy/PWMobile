"""Settle configured local exchanges for Silver Coin."""

from dataclasses import dataclass

from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_shop import (
    GOLD_COIN,
    MAX_BALANCE,
    SILVER_COIN,
    SILVER_INGOTS,
    YUANBAO,
    save_wallet_balance,
    wallet_balance,
)
from pwm.protocol.global_wire import scalar_fields

REQUEST = 12878
RESULT = 11952
SILVER_INGOT_RATE = 600
GOLD_INGOT_RATE = 6000


@dataclass(frozen=True)
class CoinExchange:
    rate: int
    fee: int
    allow_silver_ingots: bool = False
    allow_gold_ingots: bool = False
    silver_per_ingot: int = GOLD_INGOT_RATE

    def settle(self, database, role_id, defaults, source, amount):
        """Convert a supported source to Silver Coin within a write transaction.

        Args:
            database: SQLite connection in the write transaction.
            role_id: Role whose wallet is changing.
            defaults: Starting balances for missing wallet rows.
            source: Wallet currency to spend.
            amount: Number of units to spend.

        Returns:
            Both saved balances, or None if the source is disabled or a balance is invalid.

        Raises:
            sqlite3.Error: A wallet row could not be saved.
        """
        if not 1 <= amount <= MAX_BALANCE:
            return None
        if source == GOLD_COIN:
            credit = amount * self.rate - self.fee
        elif source == SILVER_INGOTS and self.allow_silver_ingots:
            credit = amount * SILVER_INGOT_RATE
        elif source == YUANBAO and self.allow_gold_ingots:
            credit = amount * self.silver_per_ingot
        else:
            return None
        remaining = wallet_balance(database, role_id, source, defaults[source]) - amount
        silver = wallet_balance(database, role_id, SILVER_COIN, defaults[SILVER_COIN]) + credit
        if remaining < 0 or silver > MAX_BALANCE:
            return None
        save_wallet_balance(database, role_id, source, remaining)
        save_wallet_balance(database, role_id, SILVER_COIN, silver)
        return {source: remaining, SILVER_COIN: silver}


def ingot_rate(value):
    """Resolve the shared Gold Ingot rate for exchange and listing fees.

    Args:
        value: Optional silver amount per Gold Ingot.

    Returns:
        The validated rate or the legacy rate when omitted.

    Raises:
        ValueError: If the amount is outside the item integer range.
    """
    if value is None:
        return GOLD_INGOT_RATE
    if not positive_item_integer(value):
        raise ValueError("Invalid silver_per_ingot")
    return value


def parse_profile(config, *, silver_per_ingot=None):
    """Validate the authored conversion rate and flat silver fee.

    Args:
        config: JSON object with rate, fee and optional ingot flags,
            or None to disable settlement.
        silver_per_ingot: Optional shared Gold Ingot rate.

    Returns:
        The coin exchange, or None if disabled.

    Raises:
        ValueError: The profile would yield an invalid credit.
    """
    if config is None:
        return None
    if not isinstance(config, dict) or config.keys() - {"allow_silver_ingots", "allow_gold_ingots"} != {"rate", "fee"}:
        raise ValueError("Currency exchange requires a rate and fee")
    rate, fee = config["rate"], config["fee"]
    if type(rate) is not int or type(fee) is not int or not 0 <= fee < rate <= MAX_BALANCE:
        raise ValueError("Currency exchange needs a positive rate and a fee below that rate")
    allow_silver_ingots = config.get("allow_silver_ingots", False)
    if type(allow_silver_ingots) is not bool:
        raise ValueError("Currency exchange allow_silver_ingots must be a boolean")
    allow_gold_ingots = config.get("allow_gold_ingots", False)
    if type(allow_gold_ingots) is not bool:
        raise ValueError("Currency exchange allow_gold_ingots must be a boolean")
    return CoinExchange(rate, fee, allow_silver_ingots, allow_gold_ingots, ingot_rate(silver_per_ingot))


def request_fields(payload):
    """Decode the four required varint fields and validate the reply index.

    Args:
        payload: Decoded request packet body.

    Returns:
        Source, target, amount and index, or None for an uncorrelatable request.
    """
    wire_types = dict.fromkeys((1, 2, 3, 4), 0)
    try:
        fields = list(scalar_fields(payload, wire_types=wire_types))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == len(wire_types) and values.keys() == wire_types.keys() and values[4] < 2**32:
        return values[1], values[2], values[3], values[4]
    return None
