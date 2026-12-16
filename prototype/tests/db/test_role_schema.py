"""Exercise populated SQLite worlds as they adopt the role schema revision."""

import sqlite3
from contextlib import closing

import pytest

from pwm.db.accounts import Accounts


def test_upgrade_only_existing_role_tables_and_preserve_rows(tmp_path):
    """Add optional game data to a legacy world even before a TCP listener starts."""
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, name_key TEXT UNIQUE);
            INSERT INTO characters VALUES(13,'Anya','anya');
            CREATE TABLE global_roles(
                character_id INTEGER PRIMARY KEY, sex INTEGER NOT NULL, profession INTEGER NOT NULL,
                hair INTEGER NOT NULL, face INTEGER NOT NULL, body INTEGER NOT NULL,
                x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL
            );
            INSERT INTO global_roles VALUES(13,0,1,7,0,5,0.5,-1,6);
            CREATE TABLE global_role_stats(
                character_id INTEGER PRIMARY KEY, level INTEGER NOT NULL, hp INTEGER, max_hp INTEGER,
                mp INTEGER, max_mp INTEGER, experience INTEGER, strength INTEGER,
                dexterity INTEGER, vitality INTEGER, magic INTEGER
            );
            INSERT INTO global_role_stats VALUES(13,11,45,50,40,44,124,3,7,8,2);
        """)
    accounts = Accounts(path)
    accounts.upgrade()
    accounts.upgrade()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT x, appearance, ground_profile, scene_class, scene_instance, skill_soul, divinity FROM global_roles"
        ).fetchone() == (0.5, b"", None, None, None, None, None)
        assert db.execute("SELECT level, experience, luck FROM global_role_stats").fetchone() == (11, 124, None)
        assert db.execute("SELECT account_id FROM characters").fetchone() == ("local",)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE global_roles SET skill_soul = -1")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE global_role_stats SET luck = 2147483648")


def test_account_upgrade_does_not_create_game_features(tmp_path):
    """Keep the game schema optional for standalone HTTP deployments."""
    path = tmp_path / "only-http.db"
    Accounts(path).upgrade()
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute("SELECT name FROM sqlite_schema WHERE name LIKE 'global_role%'").fetchall()
