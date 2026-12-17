"""Exercise inventory receipts across the world session and the SQLite utilities."""

import sqlite3
from contextlib import closing

import pytest

from pwm.db import inventory
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game.global_inventory import BAG_SPLIT_RECEIPTS_SCHEMA


def test_receipts_share_storage_and_rollback(tmp_path):
    """Reuse request IDs per owner and keep skipped writes out of the replay history."""
    path = tmp_path / "store.db"
    engine = Accounts(path).engine
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO global_roles VALUES (1), (2)")
        db.execute(BAG_SPLIT_RECEIPTS_SCHEMA)
        inventory.save_receipt(db, 1, "same", "first", "{}")
    with transaction(engine, write=True) as db:
        assert tuple(inventory.load_receipt(db, 1, "same")) == ("first", "{}")
        assert inventory.load_receipt(db, 2, "same") is None
        inventory.save_receipt(db, 2, "same", "second", "[]")
        db.connection().exec_driver_sql(
            "CREATE TRIGGER skip BEFORE INSERT ON global_bag_split_receipts BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        inventory.save_receipt(db, 1, "other", "third", "{}")
    with closing(sqlite3.connect(path)) as db:
        assert inventory.load_receipt(db, 2, "same") == ("second", "[]")
        assert inventory.load_receipt(db, 1, "other") is None
