"""Manage synthetic local checkout orders and wallet receipts."""

from dataclasses import dataclass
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
        first_bonus INTEGER NOT NULL DEFAULT 0 CHECK (first_bonus >= 0),
        balance_after_refund INTEGER CHECK (
            balance_after_refund IS NULL OR (balance_after_refund >= 0 AND state = 'confirmed')
        ),
        PRIMARY KEY (character_id, order_id),
        CHECK ((state = 'confirmed') = (balance_after IS NOT NULL))
    )
"""


@dataclass(frozen=True)
class TestRechargeCatalog:
    products: dict[str, int]
    first_bonus: int = 0


def create_test_recharge_schema(database):
    """Initialize checkout storage and preserve receipts from older profiles.

    Args:
        database: SQLite connection in the caller's schema transaction.
    """
    database.execute(TEST_RECHARGE_SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(lab_test_recharges)")}
    if "first_bonus" not in columns:
        database.execute("""
            ALTER TABLE lab_test_recharges ADD COLUMN first_bonus INTEGER NOT NULL DEFAULT 0 CHECK (first_bonus >= 0)
        """)
    if "balance_after_refund" not in columns:
        database.execute("""
            ALTER TABLE lab_test_recharges ADD COLUMN balance_after_refund INTEGER
                CHECK (balance_after_refund IS NULL OR (balance_after_refund >= 0 AND state = 'confirmed'))
        """)


def parse_test_recharges(config):
    """Validate the authored catalog used by the local test checkout.

    An empty catalog keeps pending orders and receipts available when test
    products are retired.

    Args:
        config: Flat product catalog, or a catalog with products and an optional first bonus.

    Returns:
        The validated checkout profile, or None if disabled.

    Raises:
        ValueError: The catalog, identifier, credit, or bonus is invalid.
    """
    if config is None:
        return None
    if not isinstance(config, dict):
        raise ValueError("Invalid local test recharge catalog")
    products = config
    bonus = 0
    if isinstance(config.get("products"), dict):
        if config.keys() - {"products", "first_bonus"}:
            raise ValueError("Invalid local test recharge catalog")
        products = config["products"]
        if "first_bonus" in config:
            bonus = config["first_bonus"]
            if type(bonus) is not int or not 1 <= bonus <= MAX_BALANCE:
                raise ValueError("Invalid local test recharge first bonus")
    if any(
        not isinstance(product, str) or not IDENTIFIER.fullmatch(product)
        or type(amount) is not int or not 1 <= amount <= MAX_BALANCE
        for product, amount in products.items()
    ):
        raise ValueError("Invalid local test recharge catalog")
    return TestRechargeCatalog(dict(products), bonus)


def refund_test_recharge(database, role_id, order, receipt, initial):
    """Reverse a confirmed test order once while preserving its original receipt.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Character whose wallet received the order.
        order: Stored checkout row with the original credit and bonus.
        receipt: Original order receipt to include in the refund response.
        initial: Default wallet balance before the role receives a credit.

    Returns:
        The refund receipt and whether the wallet changed.

    Raises:
        RuleError: The order was never confirmed or the balance cannot cover it.
        IntegrityError: A required order or wallet write did not affect one row.
    """
    require(order["state"] == "confirmed", "test_recharge_not_confirmed")
    balance = order["balance_after_refund"]
    if balance is not None:
        return receipt | {"state": "refunded", "balance_after_refund": balance}, False

    balance = wallet_balance(database, role_id, BOUND_INGOTS, initial) - order["amount"] - order["first_bonus"]
    require(balance >= 0, "insufficient_test_recharge_balance")
    save_wallet_balance(database, role_id, BOUND_INGOTS, balance)
    updated = database.execute("""
        UPDATE lab_test_recharges SET balance_after_refund = ?
        WHERE character_id = ? AND order_id = ? AND state = 'confirmed' AND balance_after_refund IS NULL
    """, (balance, role_id, order["order_id"]))
    if updated.rowcount != 1:
        raise IntegrityError("Could not save test recharge refund")
    return receipt | {"state": "refunded", "balance_after_refund": balance}, True


def apply_test_recharge(database, account_id, role_id, request, catalog, initial):
    """Start, cancel, confirm or refund an order for the role's test wallet.

    Record the product credit at order creation so catalog changes do not
    affect in-flight orders. Evaluate the configured first bonus when the
    account confirms an order. Persist both credits with the final state in
    the caller's write transaction and replay the recorded result on retry.

    Args:
        database: SQLite connection in the caller's write transaction.
        account_id: Identity from the authenticated local session.
        role_id: Game role that owns the order and wallet.
        request: Action, order identifier, and product when starting an order.
        catalog: Current synthetic product credits and first-bonus amount.
        initial: Default wallet balance before the role receives a credit.

    Returns:
        The visible order state and whether the wallet changed.

    Raises:
        RuleError: The request, order, role, or balance is ineligible.
        IntegrityError: A required order or wallet write did not affect one row.
    """
    action, order_id, product = request.get("action"), request.get("order_id"), request.get("product")
    expected = {"action", "order_id", "product"} if action == "start" else {"action", "order_id"}
    require(action in ("start", "cancel", "confirm", "refund") and request.keys() == expected
            and isinstance(order_id, str) and IDENTIFIER.fullmatch(order_id), "invalid_test_recharge", 400)
    if action == "start":
        require(isinstance(product, str) and IDENTIFIER.fullmatch(product), "invalid_test_recharge", 400)
    require(database.execute("""
        SELECT 1 FROM characters JOIN global_roles ON global_roles.character_id = characters.id
        WHERE characters.id = ? AND account_id = ?
    """, (role_id, account_id)).fetchone() is not None, "character_not_found", 404)

    order = database.execute("""
        SELECT order_id, product, amount, state, balance_after, first_bonus, balance_after_refund FROM lab_test_recharges
        WHERE character_id = ? AND order_id = ?
    """, (role_id, order_id)).fetchone()
    if order is None:
        require(action == "start", "test_recharge_not_found", 404)
        amount = catalog.products.get(product)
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
    if order["first_bonus"]:
        receipt["first_bonus"] = order["first_bonus"]
    if action == "start":
        if order["balance_after_refund"] is not None:
            return receipt | {"state": "refunded", "balance_after_refund": order["balance_after_refund"]}, False
        return receipt, False
    if action == "refund":
        return refund_test_recharge(database, role_id, order, receipt, initial)

    state = "confirmed" if action == "confirm" else "cancelled"
    require(order["state"] in ("pending", state), "test_recharge_already_finalized")
    if order["state"] == state:
        return receipt, False
    balance = None
    first_bonus = 0
    if action == "confirm":
        if catalog.first_bonus and database.execute("""
            SELECT 1 FROM characters JOIN lab_test_recharges ON lab_test_recharges.character_id = characters.id
            WHERE characters.account_id = ? AND lab_test_recharges.state = 'confirmed' LIMIT 1
        """, (account_id,)).fetchone() is None:
            first_bonus = catalog.first_bonus
        balance = wallet_balance(database, role_id, BOUND_INGOTS, initial) + order["amount"] + first_bonus
        require(balance <= MAX_BALANCE, "wallet_balance_limit")
        save_wallet_balance(database, role_id, BOUND_INGOTS, balance)
        receipt["balance_after"] = balance
        if first_bonus:
            receipt["first_bonus"] = first_bonus
    updated = database.execute("""
        UPDATE lab_test_recharges SET state = ?, balance_after = ?, first_bonus = ?
        WHERE character_id = ? AND order_id = ? AND state = 'pending'
    """, (state, balance, first_bonus, role_id, order_id))
    if updated.rowcount != 1:
        raise IntegrityError("Could not finalize test recharge order")
    receipt["state"] = state
    return receipt, balance is not None
