"""Check achievement receipts and wallet writes in a plain SQLAlchemy session."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_achievements as awards
from pwm.game.global_shop import SILVER_COIN, WALLET_SCHEMA, wallet_balance


def test_achievement_credit_and_receipt_rollback(tmp_path):
    """Retry a failed credit exactly once without affecting another role."""
    engine = Accounts(tmp_path / "achievements.db").engine
    record = awards.LevelRecord(7, 5, silver=25)
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE characters (id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO characters VALUES(1),(2)")
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1),(2)")
        for ddl in (awards.CLAIMS_SCHEMA, awards.POINT_CLAIMS_SCHEMA, WALLET_SCHEMA):
            run_ddl(db, ddl)
        run_ddl(db, "CREATE TRIGGER skip BEFORE INSERT ON global_achievement_claims BEGIN SELECT RAISE(IGNORE); END")
    with Session(engine) as db:
        with pytest.raises(sqlite3.IntegrityError), db.begin():
            awards.claim_record_reward(db, 1, None, record, starting_silver=100)
        with db.begin():
            assert wallet_balance(db, 1, SILVER_COIN, 100) == 100
            run_ddl(db, "DROP TRIGGER skip")
            assert awards.claim_record_reward(db, 1, None, record, starting_silver=100) == ((), 125)
        with db.begin():
            assert awards.claim_record_reward(db, 1, None, record, starting_silver=100) is None
            assert awards.claimed_records(db, 1) == {7}
            assert awards.claimed_records(db, 2) == set()
            assert wallet_balance(db, 1, SILVER_COIN, 100) == 125
