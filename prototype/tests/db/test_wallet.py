"""Exercise wallet updates in a normal world and in a caller-owned SQLite transaction."""

import sqlite3
from contextlib import closing

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.db.wallet import Wallet, save_wallet_balance, wallet_balance
from pwm.game.global_shop import initialize_wallet


def test_wallet_does_not_commit_its_caller(tmp_path):
    """Distinguish a stored zero from an absent balance and roll back both owners."""
    path = tmp_path / "wallet.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO global_roles VALUES (1), (2)")
        initialize_wallet(db, {})
        db.commit()
        engine = Accounts(path).engine
        with transaction(engine, write=True) as session:
            save_wallet_balance(session, 1, 10, 0)
            assert wallet_balance(session, 1, 10, 73) == 0
            assert wallet_balance(session, 2, 10, 73) == 73
            assert wallet_balance(session, 1, 11, 42) == 42
            assert wallet_balance(db, 1, 10, 73) == 73
        with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as session:
            save_wallet_balance(session, 1, 10, 99)
            save_wallet_balance(session, 2, 10, -1)
        assert wallet_balance(db, 1, 10, 73) == 0
        save_wallet_balance(db, 1, 10, 44)
        assert wallet_balance(db, 1, 10, 73) == 44
        db.rollback()
        with transaction(engine) as session:
            assert session.get(Wallet, (1, 10)).balance == 0
            assert session.get(Wallet, (2, 10)) is None
