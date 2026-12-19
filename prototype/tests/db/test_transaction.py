"""Exercise the same connection across role operations and failed writes."""

import sqlite3

import pytest
import test_global_game as fixture
from sqlalchemy import insert, update

from pwm.api.local_world import LocalWorldServer
from pwm.db.roles import Role, Stats, owned_role
from pwm.db.transaction import transaction, write_contention
from pwm.game.global_game import GlobalGameServer, Scene


@pytest.mark.parametrize("source", ["store", "engine"])
def test_read_your_writes_and_rollback(tmp_path, source):
    """Keep the caller's snapshot, account scope and transaction on a failed update."""
    with (
        LocalWorldServer(tmp_path / "roles.db", port=0, accounts=fixture.ACCOUNTS) as world,
        GlobalGameServer(
            world, 0, Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK, starting_stats=fixture.LAB_STARTING_STATS
        ) as game,
    ):
        game.create_role("local", "First", {2: 0, 3: 1, 6: -1}, [0, 2**32 - 1])
        original = game.roles("local")[0]
        role_id = original["id"]
        store = world.account_store if source == "store" else world.account_store.engine
        with pytest.raises(sqlite3.IntegrityError), transaction(store, write=True) as database:
            database.execute(update(Stats).where(Stats.character_id == role_id).values(level=71))
            assert owned_role(database, "local", role_id) == original | {"level": 71}
            assert owned_role(database, "second", role_id) is None
            assert game.role("local", role_id) == original
            database.execute(update(Stats).where(Stats.character_id == role_id).values(level=None))
        with transaction(store) as database:
            assert owned_role(database, "local", role_id) == original


def test_create_role_in_joined_session(tmp_path):
    """Observe role creation through its session before any other reader can see it."""
    with (
        LocalWorldServer(tmp_path / "characters.db", port=0, accounts=fixture.ACCOUNTS) as world,
        GlobalGameServer(world, 0, Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK),
    ):
        with world.account_store.new_character("local", "First") as (role, session):
            session.execute(
                insert(Role).values(
                    character_id=role["id"],
                    sex=0,
                    profession=1,
                    hair=0,
                    face=0,
                    body=0,
                    x=1.0,
                    y=2.0,
                    z=3.0,
                    appearance=b"",
                )
            )
            assert owned_role(session, "local", role["id"])["level"] == 1
            assert world.account_store.characters("local") == []
        assert world.account_store.characters("local") == [role]


@pytest.mark.parametrize(
    ("code", "other_connection", "shared_or_external"),
    [
        (sqlite3.SQLITE_BUSY, True, True),
        (sqlite3.SQLITE_BUSY_SNAPSHOT, True, True),
        (sqlite3.SQLITE_LOCKED, False, True),
        (sqlite3.SQLITE_LOCKED_SHAREDCACHE, False, True),
        (sqlite3.SQLITE_READONLY, False, False),
        (sqlite3.SQLITE_IOERR, False, False),
        (None, False, False),
    ],
)
def test_write_contention_keeps_movement_and_timer_policies_distinct(code, other_connection, shared_or_external):
    """Match extended SQLite error codes without suppressing unrelated failures.

    Args:
        code: Primary or extended failure category observed by the adapter.
        other_connection: Whether the handler can correct movement on a busy database.
        shared_or_external: Whether a timer or practice action can wait for the next update.
    """
    error = sqlite3.OperationalError("operation")
    if code is not None:
        error.sqlite_errorcode = code
    assert write_contention(error, include_locked=False) is other_connection
    assert write_contention(error) is shared_or_external
