"""Settle a configured local exchange of Gold Coin for Silver Coin."""

from dataclasses import dataclass

from global_shop import GOLD_COIN, MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from global_wire import scalar_fields


REQUEST = 12878
RESULT = 11952


@dataclass(frozen=True)
class CoinExchange:
    rate: int
    fee: int

    def settle(self, database, role_id, defaults, amount):
        """Convert gold to silver within the caller's write transaction.

        Args:
            database: SQLite connection in the write transaction.
            role_id: Role whose wallet is changing.
            defaults: Starting balances for missing wallet rows.
            amount: Number of gold coins to spend.

        Returns:
            Both saved balances, or None if either balance would be out of range.

        Raises:
            sqlite3.Error: A wallet row could not be saved.
        """
        if not 1 <= amount <= MAX_BALANCE:
            return None
        gold = wallet_balance(database, role_id, GOLD_COIN, defaults[GOLD_COIN]) - amount
        silver = wallet_balance(database, role_id, SILVER_COIN, defaults[SILVER_COIN]) + amount * self.rate - self.fee
        if gold < 0 or silver > MAX_BALANCE:
            return None
        save_wallet_balance(database, role_id, GOLD_COIN, gold)
        save_wallet_balance(database, role_id, SILVER_COIN, silver)
        return {GOLD_COIN: gold, SILVER_COIN: silver}


def parse_profile(config):
    """Validate the authored conversion rate and flat silver fee.

    Args:
        config: JSON object with rate and fee, or None to disable settlement.

    Returns:
        The coin exchange, or None if disabled.

    Raises:
        ValueError: The profile would yield an invalid credit.
    """
    if config is None:
        return None
    if not isinstance(config, dict) or config.keys() != {"rate", "fee"}:
        raise ValueError("Currency exchange requires a rate and fee")
    rate, fee = config["rate"], config["fee"]
    if type(rate) is not int or type(fee) is not int or not 0 <= fee < rate <= MAX_BALANCE:
        raise ValueError("Currency exchange needs a positive rate and a fee below that rate")
    return CoinExchange(rate, fee)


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
