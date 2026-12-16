"""Redeem authored local vouchers into the saved test wallet."""

import re
from hashlib import sha256
from sqlite3 import IntegrityError

from pwm.game.global_shop import BOUND_INGOTS, MAX_BALANCE, save_wallet_balance, wallet_balance
from pwm.game.local_rules import require

VOUCHER_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
VOUCHER_SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_voucher_receipts (
        code_digest BLOB PRIMARY KEY NOT NULL,
        account_id TEXT NOT NULL,
        character_id INTEGER NOT NULL,
        amount INTEGER NOT NULL CHECK (amount > 0),
        balance_after INTEGER NOT NULL CHECK (balance_after >= amount)
    )
"""


def parse_vouchers(config):
    """Validate a local voucher catalog before opening the listener.

    An empty catalog keeps receipt replay available after offers are retired.

    Args:
        config: Mapping of exact codes to positive amounts, or None to disable the feature.

    Returns:
        The credit indexed by code digest, or None when disabled.

    Raises:
        ValueError: A code or amount is invalid.
    """
    if config is None:
        return None
    if not isinstance(config, dict):
        raise ValueError("A local voucher catalog must be a JSON object")
    vouchers = {}
    for code, amount in config.items():
        if (
            not isinstance(code, str)
            or not VOUCHER_CODE.fullmatch(code)
            or type(amount) is not int
            or not 1 <= amount <= MAX_BALANCE
        ):
            raise ValueError("Invalid local voucher code or amount")
        vouchers[sha256(code.encode("ascii")).digest()] = amount
    return vouchers


def redeem(database, account_id, role_id, code, vouchers, initial):
    """Credit a local voucher once or return its saved receipt.

    Verify the role and look up a receipt before checking the current catalog
    so an interrupted request can be retried after the offer is removed.
    The caller holds a write transaction across the wallet and receipt writes.

    Args:
        database: SQLite connection in the caller's write transaction.
        account_id: Account in the active local session.
        role_id: Role that receives the credit.
        code: Voucher submitted by the account.
        vouchers: Current voucher credits by code digest.
        initial: Default balance before a wallet row is written.

    Returns:
        The receipt and whether a new credit was committed by this operation.

    Raises:
        RuleError: The code, role, or resulting balance is ineligible.
        IntegrityError: A required database write did not affect one row.
    """
    require(isinstance(code, str) and VOUCHER_CODE.fullmatch(code), "invalid_voucher_code", 400)
    owned = database.execute(
        """
        SELECT 1 FROM characters JOIN global_roles ON global_roles.character_id = characters.id
        WHERE characters.id = ? AND account_id = ?
    """,
        (role_id, account_id),
    ).fetchone()
    require(owned is not None, "character_not_found", 404)

    digest = sha256(code.encode("ascii")).digest()
    previous = database.execute(
        """
        SELECT account_id, character_id, amount, balance_after FROM lab_voucher_receipts WHERE code_digest = ?
    """,
        (digest,),
    ).fetchone()
    if previous is not None:
        require(
            (previous["account_id"], previous["character_id"]) == (account_id, role_id), "voucher_not_available", 404
        )
        amount, balance = previous["amount"], previous["balance_after"]
    else:
        amount = vouchers.get(digest)
        require(amount is not None, "voucher_not_available", 404)
        balance = wallet_balance(database, role_id, BOUND_INGOTS, initial) + amount
        require(balance <= MAX_BALANCE, "wallet_balance_limit")
        save_wallet_balance(database, role_id, BOUND_INGOTS, balance)
        saved = database.execute(
            """
            INSERT INTO lab_voucher_receipts (code_digest, account_id, character_id, amount, balance_after)
            VALUES (?, ?, ?, ?, ?)
        """,
            (digest, account_id, role_id, amount, balance),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save voucher receipt")
    return {
        "character_id": role_id,
        "currency": "bound_ingots",
        "amount": amount,
        "balance_after": balance,
    }, previous is None
