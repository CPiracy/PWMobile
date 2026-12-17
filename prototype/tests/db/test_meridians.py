"""Check manual progression using a regular SQLAlchemy transaction."""

import sqlite3
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_meridians as manuals


def test_collect_learn_and_upgrade(tmp_path):
    """Keep spare pages and the previous rank when a validated upgrade fails."""
    profile = manuals.MeridianProfile(7, 1, 10, 9531, {1: (1, ())}, page_item_id=9551)
    role = {"id": 1, "level": 10}
    page = SimpleNamespace(min_level=1, max_level=100)
    engine = Accounts(tmp_path / "manuals.db").engine
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1),(2)")
        for ddl in (manuals.SCHEMA, manuals.PAGE_SCHEMA, manuals.MANUAL_RANK_SCHEMA, manuals.MANUAL_LEARNING_SCHEMA):
            run_ddl(db, ddl)
        assert manuals.collect_pages(db, role, profile, page, 25) == 25
        assert manuals.learn_manual(db, 1, profile) is None
        assert manuals.collect_pages(db, role, profile, page, 36) == 36
        assert manuals.learn_manual(db, 1, profile) is not None
        run_ddl(db, "CREATE TRIGGER skip BEFORE INSERT ON global_meridian_manual_ranks BEGIN SELECT RAISE(IGNORE); END")
    with Session(engine) as db:
        with pytest.raises(sqlite3.IntegrityError), db.begin():
            manuals.upgrade_manual(db, 1, profile)
        with db.begin():
            assert manuals.manual_level(db, 1, profile) == 1
            assert manuals.points_for(db, 1, profile) == 31
            run_ddl(db, "DROP TRIGGER skip")
            assert manuals.upgrade_manual(db, 1, profile) is not None
        with db.begin():
            assert manuals.manual_level(db, 1, profile) == 2
            assert manuals.points_for(db, 1, profile) == 1
            assert manuals.manual_level(db, 2, profile) == 0
            assert manuals.points_for(db, 2, profile) == 0
