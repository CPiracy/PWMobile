"""Check legacy lot migration and receipt preservation with SQLAlchemy."""

import sqlite3

import pytest
from sqlalchemy import column, select, table
from sqlalchemy.orm import Session

from pwm.db import listings, market, resale
from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl, table_columns, table_sql


@pytest.mark.parametrize(
    ("initialize", "lots", "sales", "added"),
    [
        (listings.initialize_auction, "global_auction_lots", "lab_auction_sales", "delivered_to_bag"),
        (market.initialize_market, "global_market_lots", "global_market_deals", "approval_due"),
    ],
)
def test_legacy_relisting(tmp_path, initialize, lots, sales, added):
    """Allow a second listing while retaining sales, triggers, indexes and the high water mark."""
    engine = Accounts(tmp_path / "resale.db").engine
    with Session(engine) as db, db.begin():
        run_ddl(db, f"CREATE TABLE {lots} (id INTEGER PRIMARY KEY AUTOINCREMENT, source_guid INTEGER NOT NULL UNIQUE)")
        run_ddl(db, f"CREATE TABLE {sales} (lot_id INTEGER PRIMARY KEY REFERENCES {lots}(id), price INTEGER)")
        run_ddl(db, f"CREATE INDEX by_price ON {sales}(price)")
        run_ddl(db, f"INSERT INTO {lots} VALUES(1,42),(99,28)")
        run_ddl(db, f"DELETE FROM {lots} WHERE id=99")
        run_ddl(db, f"INSERT INTO {sales} VALUES(1,700)")
        run_ddl(db, "CREATE TABLE audit (entry INTEGER)")
        run_ddl(db, f"CREATE TRIGGER observe AFTER INSERT ON {lots} BEGIN INSERT INTO audit VALUES(NEW.id); END")
        initialize(db)
    with Session(engine) as db, db.begin():
        initialize(db)
        assert added in table_columns(db, sales)
        assert "NOT NULL UNIQUE" not in table_sql(db, lots)
        run_ddl(db, f"INSERT INTO {lots}(source_guid) VALUES(42)")
        assert db.scalar(select(table("audit", column("entry")).c.entry)) == 100
        assert db.scalar(select(table(sales, column("price")).c.price)) == 700
        catalog = table("sqlite_schema", column("name"))
        assert db.scalar(select(catalog.c.name).where(catalog.c.name == "by_price")) == "by_price"


def test_relisting_failure_preserves_original_tables(tmp_path):
    """Undo a partial schema rebuild without aborting the caller's transaction."""
    engine = Accounts(tmp_path / "rollback.db").engine
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE lots (id INTEGER PRIMARY KEY AUTOINCREMENT, source_guid INTEGER NOT NULL UNIQUE)")
        run_ddl(db, "CREATE TABLE sales (id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO lots VALUES(1,42)")
        run_ddl(db, "CREATE TEMP TABLE saved_lots (id INTEGER)")
        with pytest.raises(sqlite3.OperationalError, match="saved_lots already exists"):
            resale.allow_relisting(db, "lots", "sales")
        assert "NOT NULL UNIQUE" in table_sql(db, "lots")
        run_ddl(db, "DROP TABLE temp.saved_lots")
        resale.allow_relisting(db, "lots", "sales")
        run_ddl(db, "INSERT INTO lots(source_guid) VALUES(42)")
