"""Settle configured local exchanges between virtual currencies."""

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
from pwm.protocol.catalog import single_values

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
    gold_coins_per_gold_ingot: int | None = None
    silver_ingots_per_gold_ingot: int | None = None

    @property
    def rates(self):
        """Return supported currency pairs mapped to their multiplier and flat fee.

        Returns:
            Conversion terms keyed by source and target currencies.
        """
        rates = {(GOLD_COIN, SILVER_COIN): (self.rate, self.fee)}
        if self.allow_silver_ingots:
            rates[SILVER_INGOTS, SILVER_COIN] = (SILVER_INGOT_RATE, 0)
        if self.allow_gold_ingots:
            rates[YUANBAO, SILVER_COIN] = (self.silver_per_ingot, 0)
            if self.gold_coins_per_gold_ingot is not None:
                rates[YUANBAO, GOLD_COIN] = (self.gold_coins_per_gold_ingot, 0)
            if self.silver_ingots_per_gold_ingot is not None:
                rates[YUANBAO, SILVER_INGOTS] = (self.silver_ingots_per_gold_ingot, 0)
        return rates

    @property
    def targets(self):
        """Return currencies available as exchange targets.

        Returns:
            Target currencies with at least one configured source.
        """
        return {target for _, target in self.rates}

    def settle(self, database, role_id, defaults, source, amount, *, target=SILVER_COIN):
        """Convert a supported currency pair within a write transaction.

        Args:
            database: SQLite connection in the write transaction.
            role_id: Role whose wallet is changing.
            defaults: Starting balances for missing wallet rows.
            source: Wallet currency to spend.
            amount: Number of units to spend.
            target: Wallet currency to receive.

        Returns:
            Both saved balances, or None if the pair is disabled or a balance is invalid.

        Raises:
            pwm.db.errors.Error: A wallet row could not be saved.
        """
        terms = self.rates.get((source, target))
        if terms is None or not 1 <= amount <= MAX_BALANCE:
            return None
        rate, fee = terms
        remaining = wallet_balance(database, role_id, source, defaults.get(source, 0)) - amount
        credit = wallet_balance(database, role_id, target, defaults.get(target, 0)) + amount * rate - fee
        if remaining < 0 or credit > MAX_BALANCE:
            return None
        save_wallet_balance(database, role_id, source, remaining)
        save_wallet_balance(database, role_id, target, credit)
        return {source: remaining, target: credit}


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
        config: JSON object with rate, fee and optional ingot flags and target rates,
            or None to disable settlement.
        silver_per_ingot: Optional shared Gold Ingot rate.

    Returns:
        The coin exchange, or None if disabled.

    Raises:
        ValueError: The profile would yield an invalid credit.
    """
    if config is None:
        return None
    target_rates = {"gold_coins_per_gold_ingot", "silver_ingots_per_gold_ingot"}
    optional = target_rates | {"allow_silver_ingots", "allow_gold_ingots"}
    if not isinstance(config, dict) or config.keys() - optional != {"rate", "fee"}:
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
    authored_rates = {name: config[name] for name in target_rates & config.keys()}
    if authored_rates and not allow_gold_ingots:
        raise ValueError("Gold Ingot target rates require allow_gold_ingots=true")
    if any(type(value) is not int or not 0 < value <= MAX_BALANCE for value in authored_rates.values()):
        raise ValueError("Gold Ingot target rates must be positive wallet amounts")
    return CoinExchange(
        rate, fee, allow_silver_ingots, allow_gold_ingots, ingot_rate(silver_per_ingot), **authored_rates
    )


def request_fields(payload, *, decoded=None):
    """Decode the four required varint fields and validate the reply index.

    Args:
        payload: Decoded request packet body.
        decoded: Optional request model from the dispatcher.

    Returns:
        Source, target, amount and index, or None for an uncorrelatable request.
    """
    values = single_values(REQUEST, payload, decoded=decoded)
    if values is None or values.keys() != {1, 2, 3, 4}:
        return None
    return values[1], values[2], values[3], values[4]
