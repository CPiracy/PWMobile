"""Check plot ownership and settlement transactions with a direct ORM session."""

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pwm.db import homestead as store
from pwm.db.query import run_ddl


def test_competing_plots_and_rollback():
    """Check plot ownership and undo only the second settlement.

    The first resident keeps the occupied plot. Rolling back a different
    resident's move returns the settlement count from two to one.
    """
    with Session(create_engine("sqlite://")) as db:
        run_ddl(db, "CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY, profession INTEGER, sex INTEGER)")
        run_ddl(db, "INSERT INTO global_roles VALUES(41,7,1),(42,5,0)")
        run_ddl(db, store.PERSONAL_HOME_SCHEMA)
        run_ddl(db, store.HOME_SETTLEMENT_SCHEMA)
        assert not store.settle(db, 41, 5, 1)
        for role in (41, 42):
            store.assign(db, role)
            home = store.personal_home(db, role)
            store.assign(db, role)
            assert store.personal_home(db, role) == home
            assert store.personal_home_owner(db, home) == role
            assert store.free_home_settlement(db, home)
        assert store.settle(db, 42, 5, 1)
        db.commit()
        assert not store.settle(db, 41, 5, 1)
        assert not store.settle(db, 42, 4, 0)
        assert not store.free_home_settlement(db, home)
        assert store.settle(db, 41, 5, 0)
        assert store.counts(db) == {5: 2}
        assert list(store.occupied(db, 5)) == [(0, store.personal_home(db, 41), 7, 1), (1, home, 5, 0)]
        db.rollback()
        assert store.counts(db) == {5: 1}
        assert store.personal_home_owner(db, 2**64 - 1) is None
