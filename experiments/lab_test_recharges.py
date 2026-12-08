"""Manage synthetic local checkout orders and wallet receipts."""

import re
from sqlite3 import IntegrityError

from global_shop import BOUND_INGOTS, MAX_BALANCE, save_wallet_balance, wallet_balance
from local_rules import require


IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
TEST_RECHARGE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_test_recharges (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        order_id TEXT NOT NULL,
        product TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK (amount > 0),
        state TEXT NOT NULL CHECK (state IN ('pending', 'cancelled', 'confirmed')),
        balance_after INTEGER CHECK (balance_after >= amount),
        PRIMARY KEY (character_id, order_id),
        CHECK ((state = 'confirmed') = (balance_after IS NOT NULL))
    )
"""


def parse_test_recharges(config):
    """Validate the authored catalog used by the local test checkout.

    An empty catalog keeps pending orders and receipts available when test
    products are retired.

    Args:
        config: Mapping of product identifiers to positive credits, or None.

    Returns:
        A copy of the validated catalog, or None if disabled.

    Raises:
        ValueError: The catalog, identifier, or credit is invalid.
    """
    if config is None:
        return None
    if not isinstance(config, dict) or any(
        not isinstance(product, str) or not IDENTIFIER.fullmatch(product)
        or type(amount) is not int or not 1 <= amount <= MAX_BALANCE
        for product, amount in config.items()
    ):
        raise ValueError("Invalid local test recharge catalog")
    return dict(config)


def apply_test_recharge(database, account_id, role_id, request, catalog, initial):
    """Start, cancel or complete an order for the role's test wallet.

    Record the product credit at order creation so catalog changes do not
    affect in-flight orders. Persist the final state and credit in the same
    caller-owned write transaction. Replay the saved result after a retry.

    Args:
        database: SQLite connection in the caller's write transaction.
        account_id: Identity from the authenticated local session.
        role_id: Game role that owns the order and wallet.
        request: Action, order identifier, and product when starting an order.
        catalog: Current synthetic product credits.
        initial: Default wallet balance before the role receives a credit.

    Returns:
        The visible order state and whether a new wallet credit was applied.

    Raises:
        RuleError: The request, order, role, or balance is ineligible.
        IntegrityError: A required order or wallet write did not affect one row.
    """
    action, order_id, product = request.get("action"), request.get("order_id"), request.get("product")
    expected = {"action", "order_id", "product"} if action == "start" else {"action", "order_id"}
    require(action in ("start", "cancel", "confirm") and request.keys() == expected
            and isinstance(order_id, str) and IDENTIFIER.fullmatch(order_id), "invalid_test_recharge", 400)
    if action == "start":
        require(isinstance(product, str) and IDENTIFIER.fullmatch(product), "invalid_test_recharge", 400)
    require(database.execute("""
        SELECT 1 FROM characters JOIN global_roles ON global_roles.character_id = characters.id
        WHERE characters.id = ? AND account_id = ?
    """, (role_id, account_id)).fetchone() is not None, "character_not_found", 404)

    order = database.execute("""
        SELECT order_id, product, amount, state, balance_after FROM lab_test_recharges
        WHERE character_id = ? AND order_id = ?
    """, (role_id, order_id)).fetchone()
    if order is None:
        require(action == "start", "test_recharge_not_found", 404)
        amount = catalog.get(product)
        require(amount is not None, "test_recharge_product_not_found", 404)
        inserted = database.execute("""
            INSERT INTO lab_test_recharges (character_id, order_id, product, amount, state)
            VALUES (?, ?, ?, ?, 'pending')
        """, (role_id, order_id, product, amount))
        if inserted.rowcount != 1:
            raise IntegrityError("Could not save test recharge order")
        return {"order_id": order_id, "product": product, "amount": amount, "state": "pending"}, False

    if action == "start":
        require(order["product"] == product, "test_recharge_order_reused")
    receipt = {"order_id": order_id, "product": order["product"], "amount": order["amount"], "state": order["state"]}
    if order["balance_after"] is not None:
        receipt["balance_after"] = order["balance_after"]
    if action == "start":
        return receipt, False

    state = "confirmed" if action == "confirm" else "cancelled"
    require(order["state"] in ("pending", state), "test_recharge_already_finalized")
    if order["state"] == state:
        return receipt, False
    balance = None
    if action == "confirm":
        balance = wallet_balance(database, role_id, BOUND_INGOTS, initial) + order["amount"]
        require(balance <= MAX_BALANCE, "wallet_balance_limit")
        save_wallet_balance(database, role_id, BOUND_INGOTS, balance)
        receipt["balance_after"] = balance
    updated = database.execute("""
        UPDATE lab_test_recharges SET state = ?, balance_after = ?
        WHERE character_id = ? AND order_id = ? AND state = 'pending'
    """, (state, balance, role_id, order_id))
    if updated.rowcount != 1:
        raise IntegrityError("Could not finalize test recharge order")
    receipt["state"] = state
    return receipt, balance is not None
