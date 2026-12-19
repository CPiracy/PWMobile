"""Check legacy lot migration and receipt preservation with SQLAlchemy."""

import sqlite3
from contextlib import closing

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


@pytest.mark.parametrize(
    "definition",
    [
        "source_guid integer NOT NULL UNIQUE",
        "source_guid INTEGER NOT NULL  UNIQUE",
        "[source_guid] INTEGER NOT NULL UNIQUE",
        "`source_guid` INTEGER NOT NULL UNIQUE",
        '"source_guid" INTEGER\n    NOT NULL unique',
        "source_guid INTEGER NOT NULL UNIQUE",
    ],
)
def test_relisting_preserves_other_constraints_and_defaults(tmp_path, definition):
    """Limit a legacy table rebuild to the declared source column.

    Args:
        tmp_path: Temporary database directory.
        definition: A legacy column declaration with different SQL formatting.
    """
    engine = Accounts(tmp_path / "listing.db").engine
    with Session(engine) as db, db.begin():
        run_ddl(
            db,
            f"""CREATE TABLE lots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                previous_source_guid INTEGER NOT NULL UNIQUE,
                {definition},
                note TEXT DEFAULT 'source_guid INTEGER NOT NULL UNIQUE'
            )""",
        )
        run_ddl(db, "CREATE TABLE sales (id INTEGER PRIMARY KEY REFERENCES lots(id))")
        run_ddl(db, "INSERT INTO lots(previous_source_guid, source_guid) VALUES(7, 42)")
        run_ddl(db, "INSERT INTO sales VALUES(1)")
        resale.allow_relisting(db, "lots", "sales")
        run_ddl(db, "INSERT INTO lots(previous_source_guid, source_guid) VALUES(8, 42)")
        lots = table("lots", column("id"), column("note"))
        assert db.scalars(select(lots.c.note).order_by(lots.c.id)).all() == ["source_guid INTEGER NOT NULL UNIQUE"] * 2
        with pytest.raises(sqlite3.IntegrityError):
            run_ddl(db, "INSERT INTO lots(previous_source_guid, source_guid) VALUES(7, 43)")
        assert db.scalar(select(table("sales", column("id")).c.id)) == 1


def test_relisting_ignores_a_declaration_inside_a_literal_or_comment(tmp_path):
    """Leave a current lot table intact even when notes describe the old column.

    Args:
        tmp_path: Temporary database directory.
    """
    with closing(sqlite3.connect(tmp_path / "notes.db")) as db:
        db.execute(
            """CREATE TABLE lots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_guid INTEGER NOT NULL,
                note TEXT DEFAULT 'old (source_guid INTEGER NOT NULL UNIQUE)',
                [info (source_guid INTEGER NOT NULL UNIQUE)] TEXT,
                `info2 (source_guid INTEGER NOT NULL UNIQUE)` TEXT,
                batch INTEGER /* prior (source_guid INTEGER NOT NULL UNIQUE) */
            )"""
        )
        before = table_sql(db, "lots")
        resale.allow_relisting(db, "lots", "sales")
        assert table_sql(db, "lots") == before


@pytest.mark.parametrize("sequence", ["", "AUTOINCREMENT"])
def test_offline_relisting_preserves_receipts_and_extension_columns(tmp_path, sequence):
    """Upgrade an offline profile twice without losing receipt links or custom fields.

    Args:
        tmp_path: Temporary directory for the legacy profile.
        sequence: Whether the profile tracks the highest allocated lot ID.
    """
    with closing(sqlite3.connect(tmp_path / "offline.db")) as db:
        db.executescript(
            f"""
            PRAGMA foreign_keys=ON;
            CREATE TABLE lots (id INTEGER PRIMARY KEY {sequence}, source_guid INTEGER NOT NULL UNIQUE, note TEXT);
            CREATE TABLE sales (id INTEGER PRIMARY KEY REFERENCES lots(id), price INTEGER);
            INSERT INTO lots VALUES (1, 42, 'legacy');
            INSERT INTO sales VALUES (1, 700);
            """
        )
        resale.allow_relisting(db, "lots", "sales")
        resale.allow_relisting(db, "lots", "sales")
        db.execute("INSERT INTO lots(source_guid) VALUES (42)")
        assert db.execute("SELECT note, price FROM lots JOIN sales USING (id)").fetchall() == [("legacy", 700)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
