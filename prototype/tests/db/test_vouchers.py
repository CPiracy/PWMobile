"""Exercise role ownership and immutable voucher receipts with SQLAlchemy."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import lab_vouchers
from pwm.game.global_shop import BOUND_INGOTS, WALLET_SCHEMA, wallet_balance
from pwm.game.local_rules import RuleError


def test_redeem_replay(tmp_path):
    """Rollback a failed claim and let only the original role replay a retired offer."""
    engine = Accounts(tmp_path / "vouchers.db").engine
    vouchers = lab_vouchers.parse_vouchers({"demo": 7})
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE characters (id INTEGER PRIMARY KEY, account_id TEXT)")
        run_ddl(db, "INSERT INTO characters VALUES (1,'local'),(2,'local')")
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1),(2)")
        run_ddl(db, WALLET_SCHEMA)
        run_ddl(db, lab_vouchers.VOUCHER_SCHEMA)
        run_ddl(db, "CREATE TRIGGER skip BEFORE INSERT ON lab_voucher_receipts BEGIN SELECT RAISE(IGNORE); END")
    with Session(engine) as db:
        with pytest.raises(sqlite3.IntegrityError), db.begin():
            lab_vouchers.redeem(db, "local", 1, "demo", vouchers, 0)
        with db.begin():
            assert wallet_balance(db, 1, BOUND_INGOTS, 0) == 0
            run_ddl(db, "DROP TRIGGER skip")
            receipt, created = lab_vouchers.redeem(db, "local", 1, "demo", vouchers, 0)
            assert created and receipt["balance_after"] == 7
        with db.begin():
            assert lab_vouchers.redeem(db, "local", 1, "demo", {}, 0) == (receipt, False)
            with pytest.raises(RuleError):
                lab_vouchers.redeem(db, "local", 2, "demo", vouchers, 0)
            assert wallet_balance(db, 1, BOUND_INGOTS, 0) == 7
