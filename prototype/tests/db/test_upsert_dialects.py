"""Verify feature writes use the active SQLAlchemy dialect."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from sqlalchemy import create_mock_engine
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session
from sqlalchemy.sql.dml import Insert

from pwm.db import activeness, books, ground_items, titles, wallet
from pwm.db.query import upsert


@pytest.mark.parametrize(
    ("driver", "insert_type"),
    [("sqlite", sqlite.Insert), ("postgresql", postgresql.Insert)],
)
def test_feature_conflict_statements_compile_for_bound_database(monkeypatch, driver, insert_type):
    """Compile the actual repository operations without a live database."""
    bind = create_mock_engine(f"{driver}://", lambda *args, **kwargs: None)
    statements = []

    with Session(bind) as session:

        def execute(statement):
            statements.append(statement)
            return SimpleNamespace(rowcount=1)

        monkeypatch.setattr(session, "execute", execute)
        wallet.save_wallet_balance(session, 1, 2, 0)
        activeness.increment(session, 1, 100)
        titles.award_title(session, 1, 7, 100)
        books.set_first_slot(session, 1, 100)
        activeness.claim(session, 1, 100, 8)
        ground_items.add_contribution(session, 1, (11, 1, 25, 1), 8, 3)

    assert all(isinstance(statement, insert_type) for statement in statements[:4])
    assert type(statements[4]) is Insert
    sql = [str(statement.compile(dialect=bind.dialect)) for statement in statements]
    assert "ON CONFLICT (character_id, currency_type) DO UPDATE SET balance = excluded.balance" in sql[0]
    assert "ON CONFLICT (character_id, day) DO UPDATE SET defeats = " in sql[1]
    assert "ON CONFLICT (character_id, title_id) DO NOTHING" in sql[2]
    assert "SELECT " in sql[3] and "ON CONFLICT (character_id) DO UPDATE SET book_id = excluded.book_id" in sql[3]
    assert "ON CONFLICT" not in sql[4]
    function = "coalesce" if driver == "postgresql" else "ifnull"
    assert f"{function}(party_id, 0)" in sql[5]


def test_offline_upsert_uses_sqlite_insert():
    """Keep the caller's raw SQLite connection usable by profile tools."""
    with closing(sqlite3.connect(":memory:")) as connection:
        assert isinstance(upsert(connection, wallet.Wallet), sqlite.Insert)


def test_contribution_conflict_matches_legacy_index():
    """Accumulate hits by party without resetting the original bonus."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE party_members (character_id INTEGER PRIMARY KEY, party_id INTEGER)")
        db.execute(ground_items._CONTRIBUTION_SCHEMA)
        db.execute(
            "CREATE UNIQUE INDEX global_drop_contributor ON global_drop_contributions "
            "(scene_class, scene_instance, actor_id, generation, character_id, ifnull(party_id, 0))"
        )
        for party in (None, 42):
            if party is not None:
                db.execute("INSERT INTO party_members VALUES (1, ?)", (party,))
            ground_items.add_contribution(db, 1, (11, 1, 25, 1), 8, 3)
            ground_items.add_contribution(db, 1, (11, 1, 25, 1), 5, 0)
        rows = db.execute("SELECT party_id, amount, opening_bonus FROM global_drop_contributions ORDER BY id")
        assert rows.fetchall() == [(None, 13, 3), (42, 13, 3)]


def test_unsupported_dialect_cannot_fall_back_to_sqlite():
    """Reject unsupported conflict semantics before executing any write."""
    bind = create_mock_engine("mysql://", lambda *args, **kwargs: None)
    with Session(bind) as session, pytest.raises(NotImplementedError, match="mysql"):
        upsert(session, wallet.Wallet)
