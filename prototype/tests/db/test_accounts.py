"""Exercise the SQLite upgrade and registration boundary against real files."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from pwm.db.accounts import Accounts
from pwm.db.campaign import Guide


def test_upgrade_preserves_legacy_owners_and_reopens(tmp_path):
    """Existing characters retain their local owner after repeated startup."""
    path = tmp_path / "existing.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, name_key TEXT UNIQUE)")
        db.execute("INSERT INTO characters VALUES(7, 'Archer', 'archer')")
    store = Accounts(path)
    store.upgrade()
    assert not store.register("local", b"salt", b"digest")
    assert store.register("guest", b"salt", b"digest")
    reopened = Accounts(path)
    reopened.upgrade()
    assert reopened.credentials("guest") == (b"salt", b"digest")
    assert reopened.identifiers() == {"guest"}
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT id, account_id FROM characters").fetchall() == [(7, "local")]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_registration_race_keeps_one_complete_record(tmp_path):
    """Concurrent registration must never replace a previously committed record."""
    store = Accounts(tmp_path / "race.db")
    store.upgrade()
    attempts = [bytes([index]) for index in range(6)]
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda value: store.register("guest", value, value), attempts))
    assert results.count(True) == 1
    winner = attempts[results.index(True)]
    assert store.credentials("guest") == (winner, winner)


def test_failed_upgrade_leaves_existing_schema_unmodified(tmp_path):
    """An interrupted migration must roll back DDL as well as inserted rows."""
    path = tmp_path / "conflict.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE characters(name TEXT)")
    with pytest.raises(sqlite3.OperationalError):
        Accounts(path).upgrade()
    with closing(sqlite3.connect(path)) as db:
        assert [row[1] for row in db.execute("PRAGMA table_info(characters)")] == ["name"]
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("characters",)]


def test_character_owner_and_creation_boundary(tmp_path):
    """Keep character names, initial role state and ownership in one transaction."""
    store = Accounts(tmp_path / "characters.db")
    store.upgrade()
    with pytest.raises(RuntimeError, match="abort"):
        with store.new_character("first", "Mage") as (role, db):
            db.add(Guide(character_id=role["id"]))
            db.flush()
            raise RuntimeError("abort")
    assert store.characters("first") == []
    with store.new_character("second", "  Mage  ") as (role, db):
        assert db.get(Guide, role["id"]) is None
    assert store.characters("second") == [role] == [{"id": 1, "name": "Mage"}]
    with pytest.raises(sqlite3.IntegrityError), store.new_character("first", "mAgE"):
        pytest.fail("A duplicate name reached the role initializer")
    assert store.characters("first") == []


@pytest.mark.parametrize(
    "schema",
    [
        "CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT)",
        "CREATE TABLE characters(id INTEGER, name TEXT, name_key TEXT UNIQUE)",
        "CREATE TABLE characters(id INT PRIMARY KEY, name TEXT, name_key TEXT UNIQUE)",
        "CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, name_key TEXT UNIQUE) WITHOUT ROWID",
        "CREATE TABLE characters(id INTEGER PRIMARY KEY DESC, name TEXT, name_key TEXT UNIQUE)",
        "CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, name_key TEXT)",
        """
        CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, name_key TEXT);
        CREATE UNIQUE INDEX names ON characters(name_key) WHERE id < 10;
        """,
        "CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, name_key TEXT, UNIQUE(name_key, name))",
        "CREATE TABLE registered_accounts(id TEXT PRIMARY KEY)",
        "CREATE TABLE registered_accounts(id TEXT, salt BLOB, password_hash BLOB)",
        "CREATE TABLE met_guide(character_id INTEGER)",
    ],
)
def test_incompatible_tables_roll_back_version_and_schema(tmp_path, schema):
    path = tmp_path / "incompatible.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(schema)
        before = list(db.iterdump())
    with pytest.raises(sqlite3.OperationalError, match="Incompatible"):
        Accounts(path).upgrade()
    with closing(sqlite3.connect(path)) as db:
        assert list(db.iterdump()) == before


def test_recheck_existing_revision_and_explicit_unique_index(tmp_path):
    path = tmp_path / "current.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, name_key TEXT);
            CREATE UNIQUE INDEX owners ON characters(name_key);
            INSERT INTO characters VALUES (7, 'Archer', 'archer');
        """)
    Accounts(path).upgrade()
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP INDEX owners")
    with pytest.raises(sqlite3.OperationalError, match="name_key"):
        Accounts(path).upgrade()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT id, account_id FROM characters").fetchall() == [(7, "local")]


def test_unknown_revision_is_a_startup_error_without_changing_database(tmp_path):
    path = tmp_path / "newer.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE alembic_version(version_num VARCHAR(32) PRIMARY KEY);
            INSERT INTO alembic_version VALUES ('0002_newer');
        """)
        before = list(db.iterdump())
    with pytest.raises(sqlite3.OperationalError, match="0002_newer"):
        Accounts(path).upgrade()
    with closing(sqlite3.connect(path)) as db:
        assert list(db.iterdump()) == before


@pytest.mark.parametrize("table", ["registered_accounts", "characters"])
def test_skipped_identity_is_never_confirmed(tmp_path, table):
    """Refuse an ignored insert before reporting registration or initializing another role.

    Args:
        tmp_path: Isolated world database.
        table: Identity record whose insert is skipped by SQLite.
    """
    path = tmp_path / "skipped.db"
    store = Accounts(path)
    store.upgrade()
    assert store.register("owner", b"salt", b"digest")
    with store.new_character("owner", "Mage") as (first, _):
        assert first["id"] == 1
    with closing(sqlite3.connect(path)) as db:
        db.execute(f"CREATE TRIGGER skip BEFORE INSERT ON {table} BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(sqlite3.OperationalError):
        if table == "registered_accounts":
            store.register("guest", b"other", b"verifier")
        else:
            with store.new_character("owner", "Ranger"):
                pytest.fail("A missing identity reached the role initializer")
    reopened = Accounts(path)
    assert reopened.identifiers() == {"owner"}
    assert reopened.characters("owner") == [first]
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TRIGGER skip")
    assert reopened.register("guest", b"other", b"verifier")
    with reopened.new_character("owner", "Ranger") as (second, _):
        assert second == {"id": 2, "name": "Ranger"}
