"""Exercise tournament reward receipts on the same connection as backpack grants."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db import gifts, inventory
from pwm.db.accounts import Accounts


def test_ignored_receipt_rolls_back_the_award_and_preserves_eligibility(tmp_path):
    """Never expose a second reward opportunity after a committed award."""
    engine = Accounts(tmp_path / "pearls.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(34), (45)")
        connection.exec_driver_sql(gifts.TOURNAMENT_SCHEMA)
        connection.exec_driver_sql(inventory.BAG_SCHEMA)
    with pytest.raises(sqlite3.IntegrityError, match="receipt"), Session(engine) as db, db.begin():
        db.connection().exec_driver_sql("INSERT INTO global_bag VALUES(12,34,0,6006,1,1)")
        db.connection().exec_driver_sql(
            "CREATE TRIGGER skip_award BEFORE INSERT ON global_tournament_lottery BEGIN SELECT RAISE(IGNORE); END"
        )
        gifts.claim_pearl(db, 34, 6006)
    with Session(engine) as db, db.begin():
        assert db.connection().exec_driver_sql("SELECT count(*) FROM global_bag").scalar_one() == 0
        assert not gifts.claimed_pearl(db, 34)
        db.connection().exec_driver_sql("INSERT INTO global_bag VALUES(12,34,0,6006,1,1)")
        gifts.claim_pearl(db, 34, 6006)
    with Session(engine) as db:
        assert gifts.claimed_pearl(db, 34)
        assert not gifts.claimed_pearl(db, 45)
