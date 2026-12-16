"""Confirm and refund synthetic checkout orders with a plain SQLAlchemy session."""

from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import lab_test_recharges as checkout
from pwm.game.global_shop import WALLET_SCHEMA


def test_account_receipts(tmp_path):
    """Count first bonuses once and keep refunds out of the weekly total."""
    engine = Accounts(tmp_path / "checkout.db").engine
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE characters (id INTEGER PRIMARY KEY, account_id TEXT)")
        run_ddl(db, "INSERT INTO characters VALUES (1,'local'),(2,'local')")
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1),(2)")
        run_ddl(db, WALLET_SCHEMA)
        run_ddl(db, checkout.WEEKLY_REWARD_SCHEMA)
        checkout.create_test_recharge_schema(db)
        catalog = checkout.TestRechargeCatalog({"paper": 12}, first_bonus=3)

        def order(role_id, action, **extra):
            """Use the same order identifier on two independent roles."""
            request = {"order_id": "paper-order", "action": action, **extra}
            return checkout.apply_test_recharge(db, "local", role_id, request, catalog, 0, 1000)

        for role, expected in ((1, 15), (2, 12)):
            order(role, "start", product="paper")
            receipt, changed = order(role, "confirm")
            assert changed and receipt["balance_after"] == expected
            assert order(role, "confirm") == (receipt, False)
        assert checkout.weekly_snapshot(db, "local", 1000) == (0, 24, 24)
        assert checkout.weekly_snapshot(db, "local", 1001) == (0, 24, 0)
        refund, changed = order(1, "refund")
        assert changed and refund["balance_after_refund"] == 0
        assert order(1, "refund") == (refund, False)
        assert checkout.weekly_snapshot(db, "local", 1000) == (0, 12, 12)
