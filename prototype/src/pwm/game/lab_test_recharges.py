"""Manage synthetic local checkout orders and wallet receipts."""

import re
from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game.global_inventory import MAX_ITEM_INTEGER, add_items, positive_item_integer
from pwm.game.global_shop import BOUND_INGOTS, MAX_BALANCE, save_wallet_balance, wallet_balance
from pwm.game.global_world_time import world_week_start
from pwm.game.local_rules import require
from pwm.protocol.catalog import command_type, only_argument, request, single_values

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
OPEN_WEEKLY_REWARD = 1082
RECHARGE_REQUEST = 12151
CLAIM_WEEKLY_REWARD = 12869
SYNC_WEEKLY_REWARD = 11476
SYNC_ACCOUNT_RECHARGES = 10705
SECONDS_PER_WEEK = 7 * 86_400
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
        confirmed_at REAL,
        PRIMARY KEY (character_id, order_id),
        CHECK ((state = 'confirmed') = (balance_after IS NOT NULL))
    )
"""
WEEKLY_REWARD_SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_test_recharge_weekly_claims (
        account_id TEXT NOT NULL,
        week_start INTEGER NOT NULL,
        tab_id INTEGER NOT NULL CHECK (tab_id > 0),
        PRIMARY KEY (account_id, week_start)
    )
"""


@dataclass(frozen=True)
class WeeklyBonus:
    tab_id: int
    total_charge: int
    week_charge: int
    item_id: int
    quantity: int


@dataclass(frozen=True)
class TestRechargeCatalog:
    products: dict[str, int]
    first_bonus: int = 0
    weekly_bonus: WeeklyBonus | None = None


def is_ordinary_recharge_request(payload, *, decoded=None):
    """Recognize a well-formed ordinary Recharge catalog selection.

    Args:
        payload: Protobuf fields for the product type, ID, count and optional parameter.
        decoded: Optional request model from the dispatcher.

    Returns:
        Whether the selection names a positive product and count of type zero.
    """
    values = single_values(RECHARGE_REQUEST, payload, decoded=decoded)
    return (
        values is not None
        and values.get(1) == 0
        and positive_item_integer(values.get(2))
        and positive_item_integer(values.get(3))
    )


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
    if "confirmed_at" not in columns:
        database.execute("ALTER TABLE lab_test_recharges ADD COLUMN confirmed_at REAL")


def parse_test_recharges(config, bag):
    """Validate the authored catalog used by the local test checkout.

    An empty catalog keeps pending orders and receipts available when test
    products are retired.

    Args:
        config: Flat product catalog, or structured products with optional bonuses.
        bag: Backpack catalog defining the optional weekly item reward.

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
    weekly = None
    if isinstance(config.get("products"), dict):
        if config.keys() - {"products", "first_bonus", "weekly_bonus"}:
            raise ValueError("Invalid local test recharge catalog")
        products = config["products"]
        if "first_bonus" in config:
            bonus = config["first_bonus"]
            if type(bonus) is not int or not 1 <= bonus <= MAX_BALANCE:
                raise ValueError("Invalid local test recharge first bonus")
        if "weekly_bonus" in config:
            fields = config["weekly_bonus"]
            if (
                not isinstance(fields, dict)
                or fields.keys() != {"tab_id", "total_charge", "week_charge", "item_id", "quantity"}
                or not all(positive_item_integer(value) for value in fields.values())
                or bag is None
                or fields["item_id"] not in bag.items
            ):
                raise ValueError("Invalid local test recharge weekly bonus")
            weekly = WeeklyBonus(**fields)
    if any(
        not isinstance(product, str)
        or not IDENTIFIER.fullmatch(product)
        or type(amount) is not int
        or not 1 <= amount <= MAX_BALANCE
        for product, amount in products.items()
    ):
        raise ValueError("Invalid local test recharge catalog")
    return TestRechargeCatalog(dict(products), bonus, weekly)


def week_start(now):
    """Select the quota week for a checkout timestamp.

    Args:
        now: Checkout clock in seconds.

    Returns:
        Unix second at which the current quota week started.
    """
    return world_week_start(int(now))


def weekly_snapshot(database, account_id, week):
    """Read the claim and net test purchase counters in one database snapshot.

    Count the confirmed product credit before bonuses. Undated legacy receipts
    count toward the total, while weekly credit requires a confirmation date.

    Args:
        database: SQLite connection for the authenticated local account.
        account_id: Account owning the test orders and the weekly claim.
        week: Start of the authored Monday UTC interval.

    Returns:
        The claimed tab ID, total eligible credit, and current weekly credit.
    """
    row = database.execute(
        """
        SELECT COALESCE((SELECT tab_id FROM lab_test_recharge_weekly_claims
                         WHERE account_id = :account AND week_start = :week), 0),
               MIN(COALESCE(SUM(MIN(amount, :limit)), 0), :limit),
               MIN(COALESCE(SUM(MIN(amount, :limit)) FILTER (
                   WHERE confirmed_at >= :week AND confirmed_at < :next_week
               ), 0), :limit)
        FROM lab_test_recharges AS order_row JOIN characters ON characters.id = order_row.character_id
        WHERE characters.account_id = :account AND state = 'confirmed' AND balance_after_refund IS NULL
    """,
        {"account": account_id, "week": week, "next_week": week + SECONDS_PER_WEEK, "limit": MAX_ITEM_INTEGER},
    )
    return tuple(row.fetchone())


def weekly_packet(snapshot):
    """Encode claimed tab and weekly credit for the authored Global profile."""
    tab_id, _, credit = snapshot
    return command_type(SYNC_WEEKLY_REWARD)(f1=tab_id, f2=credit).SerializeToString()


def claim_weekly_bonus(database, account_id, role_id, week, bonus, bag, payload, *, decoded=None):
    """Grant the selected item and record one claim per account in the same transaction.

    Args:
        database: SQLite connection holding the caller's write transaction.
        account_id: Account owning the checkout history and reward.
        role_id: Current role owned by the account.
        week: Start of the authored Monday UTC interval.
        bonus: Configured test tab, charge thresholds, and reward item.
        bag: Backpack catalog for the configured reward item.
        payload: Protobuf request containing the selected test tab ID.
        decoded: Optional request model from the dispatcher.

    Returns:
        The changed backpack slots and the current weekly snapshot.

    Raises:
        IntegrityError: A reward item or claim record could not be saved.
    """
    claimed, total, credit = weekly_snapshot(database, account_id, week)
    if decoded is None:
        decoded = request(CLAIM_WEEKLY_REWARD, payload)
    if (
        claimed
        or total < bonus.total_charge
        or credit < bonus.week_charge
        or decoded is None
        or only_argument(decoded, payload) != bonus.tab_id
    ):
        return {}, (claimed, total, credit)
    slots = add_items(database, role_id, bag, bonus.item_id, bonus.quantity)
    if slots is None:
        return {}, (claimed, total, credit)
    saved = database.execute(
        """
        INSERT INTO lab_test_recharge_weekly_claims (account_id, week_start, tab_id) VALUES (?, ?, ?)
    """,
        (account_id, week, bonus.tab_id),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the test recharge weekly reward")
    return slots, (bonus.tab_id, total, credit)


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
    updated = database.execute(
        """
        UPDATE lab_test_recharges SET balance_after_refund = ?
        WHERE character_id = ? AND order_id = ? AND state = 'confirmed' AND balance_after_refund IS NULL
    """,
        (balance, role_id, order["order_id"]),
    )
    if updated.rowcount != 1:
        raise IntegrityError("Could not save test recharge refund")
    return receipt | {"state": "refunded", "balance_after_refund": balance}, True


def apply_test_recharge(database, account_id, role_id, request, catalog, initial, now):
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
        now: World clock time in Unix seconds when this checkout action executes.

    Returns:
        The visible order state and whether the wallet changed.

    Raises:
        RuleError: The request, order, role, or balance is ineligible.
        IntegrityError: A required order or wallet write did not affect one row.
    """
    action, order_id, product = request.get("action"), request.get("order_id"), request.get("product")
    expected = {"action", "order_id", "product"} if action == "start" else {"action", "order_id"}
    require(
        action in ("start", "cancel", "confirm", "refund")
        and request.keys() == expected
        and isinstance(order_id, str)
        and IDENTIFIER.fullmatch(order_id),
        "invalid_test_recharge",
        400,
    )
    if action == "start":
        require(isinstance(product, str) and IDENTIFIER.fullmatch(product), "invalid_test_recharge", 400)
    require(
        database.execute(
            """
        SELECT 1 FROM characters JOIN global_roles ON global_roles.character_id = characters.id
        WHERE characters.id = ? AND account_id = ?
    """,
            (role_id, account_id),
        ).fetchone()
        is not None,
        "character_not_found",
        404,
    )

    order = database.execute(
        """
        SELECT order_id, product, amount, state, balance_after, first_bonus, balance_after_refund FROM lab_test_recharges
        WHERE character_id = ? AND order_id = ?
    """,
        (role_id, order_id),
    ).fetchone()
    if order is None:
        require(action == "start", "test_recharge_not_found", 404)
        amount = catalog.products.get(product)
        require(amount is not None, "test_recharge_product_not_found", 404)
        inserted = database.execute(
            """
            INSERT INTO lab_test_recharges (character_id, order_id, product, amount, state)
            VALUES (?, ?, ?, ?, 'pending')
        """,
            (role_id, order_id, product, amount),
        )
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
        if (
            catalog.first_bonus
            and database.execute(
                """
            SELECT 1 FROM characters JOIN lab_test_recharges ON lab_test_recharges.character_id = characters.id
            WHERE characters.account_id = ? AND lab_test_recharges.state = 'confirmed' LIMIT 1
        """,
                (account_id,),
            ).fetchone()
            is None
        ):
            first_bonus = catalog.first_bonus
        balance = wallet_balance(database, role_id, BOUND_INGOTS, initial) + order["amount"] + first_bonus
        require(balance <= MAX_BALANCE, "wallet_balance_limit")
        save_wallet_balance(database, role_id, BOUND_INGOTS, balance)
        receipt["balance_after"] = balance
        if first_bonus:
            receipt["first_bonus"] = first_bonus
    updated = database.execute(
        """
        UPDATE lab_test_recharges SET state = ?, balance_after = ?, first_bonus = ?, confirmed_at = ?
        WHERE character_id = ? AND order_id = ? AND state = 'pending'
    """,
        (state, balance, first_bonus, now if state == "confirmed" else None, role_id, order_id),
    )
    if updated.rowcount != 1:
        raise IntegrityError("Could not finalize test recharge order")
    receipt["state"] = state
    return receipt, balance is not None
