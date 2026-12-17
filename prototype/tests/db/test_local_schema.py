"""Exercise upgrades against real legacy SQLite layouts and caller-owned transactions."""

import sqlite3
from contextlib import closing

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pwm.db.query import table_columns, table_exists, table_sql
from pwm.db.transaction import transaction
from pwm.game import (
    local_campaign,
    local_friends,
    local_guild,
    local_partners,
    local_party,
    local_round,
    local_shared_instance,
)


def initialize(database):
    """Run the same seven steps and order as the local world."""
    for module in (
        local_campaign,
        local_friends,
        local_partners,
        local_guild,
        local_party,
        local_round,
        local_shared_instance,
    ):
        module.initialize(database)


@pytest.fixture
def legacy(tmp_path):
    """An old invitation, accepted memberships and a dated private round."""
    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO characters VALUES (?)", [(1,), (2,), (3,)])
        db.execute(
            "CREATE TABLE local_friend_messages (id INTEGER PRIMARY KEY, sender_id INTEGER, recipient_id INTEGER, request_id TEXT, text TEXT)"
        )
        db.execute("INSERT INTO local_friend_messages VALUES (1, 1, 2, 'id', 'Hello')")
        db.execute(
            "CREATE TABLE local_partnerships (id INTEGER PRIMARY KEY, proposer_id INTEGER, recipient_id INTEGER, accepted INTEGER)"
        )
        db.execute("INSERT INTO local_partnerships VALUES (9, 1, 2, 1)")
        db.execute("CREATE TABLE local_guilds (id INTEGER PRIMARY KEY, name TEXT, leader_id INTEGER)")
        db.execute("INSERT INTO local_guilds VALUES (10,'Birds',1),(20,'Fish',2)")
        db.execute(
            "CREATE TABLE local_guild_relationships (guild_id INTEGER, character_id INTEGER, accepted INTEGER, can_invite INTEGER, PRIMARY KEY(guild_id, character_id))"
        )
        db.execute("INSERT INTO local_guild_relationships VALUES (10,1,1,1),(20,2,1,1),(10,3,0,0)")
        db.execute(
            "CREATE TABLE local_guild_pacts (id INTEGER PRIMARY KEY, first_guild_id INTEGER, second_guild_id INTEGER, proposed_by INTEGER, status TEXT)"
        )
        db.execute("INSERT INTO local_guild_pacts VALUES (11,10,20,10,'pending')")
        db.execute("CREATE TABLE parties (id INTEGER PRIMARY KEY, leader_id INTEGER)")
        db.execute("INSERT INTO parties VALUES (1,1)")
        db.execute("CREATE TABLE party_members (character_id INTEGER PRIMARY KEY, party_id INTEGER)")
        db.execute("INSERT INTO party_members VALUES (1,1),(2,1)")
        db.execute("CREATE TABLE party_match_queue (character_id INTEGER)")
        db.execute("INSERT INTO party_match_queue VALUES (3)")
        db.execute(
            "CREATE TABLE local_rounds (id INTEGER PRIMARY KEY, first_id INTEGER, second_id INTEGER, deadline INTEGER, first_score INTEGER, second_score INTEGER, finished INTEGER)"
        )
        db.execute("INSERT INTO local_rounds VALUES (42,1,2,180,1,0,0)")
    return path


def verify(db):
    """Check defaults and return the stable IDs that must survive another initialization."""
    assert db.execute("SELECT text,audio FROM local_friend_messages").fetchone() == ("Hello", None)
    assert db.execute("SELECT id,accepted,expires_at,accepted_at FROM local_partnerships").fetchone() == (
        9,
        1,
        None,
        None,
    )
    assert db.execute("SELECT id,status,kind FROM local_guild_pacts").fetchone() == (11, "pending", "pact")
    assert db.execute(
        "SELECT can_invite, can_withdraw, storage_officer, accepted_at FROM local_guild_relationships WHERE character_id=1"
    ).fetchone() == (1, 0, 0, None)
    assert db.execute("SELECT membership_id FROM local_guild_relationships WHERE character_id=3").fetchone() == (None,)
    assert db.execute("SELECT leader_id, match_destination, leadership_revision, is_group FROM parties").fetchone() == (
        1,
        None,
        0,
        0,
    )
    assert not table_exists(db, "party_match_queue")
    assert db.execute(
        "SELECT id,deadline,first_score,ball_version,ball_position,preparation_seconds,starts_at FROM local_rounds"
    ).fetchone() == (42, 180, 1, None, 0, 0, None)
    assert table_exists(db, "campaign_requests")
    assert table_exists(db, "party_loot")
    assert "ON DELETE RESTRICT" in table_sql(db, "global_guild_storage")
    ids = db.execute(
        "SELECT membership_id FROM local_guild_relationships WHERE accepted=1 ORDER BY character_id"
    ).fetchall()
    ids += db.execute("SELECT membership_id FROM party_members ORDER BY character_id").fetchall()
    assert len(set(ids)) == 4
    assert all(len(value) == 32 for (value,) in ids)
    return ids


@pytest.mark.parametrize("backend", ["sqlite", "session", "world"])
def test_repeat_upgrade(legacy, backend):
    """Reopening the database never replaces an existing membership."""
    engine = create_engine(f"sqlite:///{legacy}")
    try:
        upgrades = []
        for _ in range(2):
            if backend == "sqlite":
                with closing(sqlite3.connect(legacy)) as db:
                    initialize(db)
                    assert not db.in_transaction
            elif backend == "session":
                with Session(engine) as db:
                    initialize(db)
                    db.commit()
            else:
                with transaction(engine, write=True) as db:
                    initialize(db)
            with closing(sqlite3.connect(legacy)) as check:
                upgrades.append(verify(check))
        assert upgrades[0] == upgrades[1]
    finally:
        engine.dispose()


@pytest.mark.parametrize("backend", ["sqlite", "session", "world"])
def test_outer_rollback(legacy, backend):
    """Rollback removes new DDL, reverses backfills and restores the discarded queue."""
    engine = create_engine(f"sqlite:///{legacy}")
    try:
        if backend == "sqlite":
            with closing(sqlite3.connect(legacy)) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT INTO characters VALUES (4)")
                initialize(db)
                verify(db)
                db.rollback()
        elif backend == "session":
            with Session(engine) as db:
                initialize(db)
                assert table_exists(db, "party_loot")
                db.rollback()
        else:
            with pytest.raises(RuntimeError, match="abort"):
                with transaction(engine, write=True) as db:
                    initialize(db)
                    db.connection().exec_driver_sql("INSERT INTO characters VALUES (4)")
                    raise RuntimeError("abort")
        with closing(sqlite3.connect(legacy)) as db:
            assert not table_exists(db, "campaign_state")
            assert not table_exists(db, "party_loot")
            assert "audio" not in table_columns(db, "local_friend_messages")
            assert "accepted_at" not in table_columns(db, "local_partnerships")
            assert "membership_id" not in table_columns(db, "local_guild_relationships")
            assert "membership_id" not in table_columns(db, "party_members")
            assert "ball_position" not in table_columns(db, "local_rounds")
            assert db.execute("SELECT character_id FROM party_match_queue").fetchall() == [(3,)]
            assert db.execute("SELECT count(*) FROM characters").fetchone() == (3,)
    finally:
        engine.dispose()


def test_standalone_upgrade_failure(legacy):
    """A failed membership backfill restores the original schema and leaves SQLite reusable."""
    with closing(sqlite3.connect(legacy)) as db:
        db.execute("""CREATE TRIGGER reject_update BEFORE UPDATE ON local_guild_relationships
                    BEGIN SELECT RAISE(ABORT, 'reject backfill'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="reject backfill"):
            local_guild.initialize(db)
        assert not db.in_transaction
        assert not table_exists(db, "global_guild_storage")
        assert "can_withdraw" not in table_columns(db, "local_guild_relationships")
        db.execute("DROP TRIGGER reject_update")
        local_guild.initialize(db)
        assert db.execute("SELECT COUNT(membership_id) FROM local_guild_relationships").fetchone() == (2,)


def test_session_joins_caller_connection(legacy):
    """An existing physical transaction remains owned by the connection, even on first session use."""
    engine = create_engine(f"sqlite:///{legacy}")
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            with Session(connection) as db:
                local_friends.initialize(db)
                assert "audio" in table_columns(db, "local_friend_messages")
                db.commit()
            connection.rollback()
        with closing(sqlite3.connect(legacy)) as check:
            assert "audio" not in table_columns(check, "local_friend_messages")
    finally:
        engine.dispose()
