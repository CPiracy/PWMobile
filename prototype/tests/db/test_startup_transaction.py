"""Keep each optional HTTP and TCP schema upgrade in its owner's transaction."""

import socket
import sqlite3
from contextlib import closing
from threading import Event, Thread

import pytest
import test_global_game as fixture
from sqlalchemy import select
from sqlalchemy.orm import Session

from pwm.api import local_world
from pwm.db import roles
from pwm.db.accounts import Character
from pwm.db.query import table_exists
from pwm.game import global_game, storage


def test_http_startup_rolls_back_earlier_features_when_last_migration_fails(tmp_path, monkeypatch):
    """Do not leave a partially installed campaign in an otherwise valid account database."""
    path = tmp_path / "campaign.db"
    create_trade = local_world.trade.initialize

    def reject(database):
        """Refuse the last module after it has already added its tables."""
        create_trade(database)
        assert table_exists(database, "campaign_state")
        assert table_exists(database, "local_trades")
        raise RuntimeError("trade migration")

    with monkeypatch.context() as context:
        context.setattr(local_world.trade, "initialize", reject)
        with pytest.raises(RuntimeError, match="trade migration"):
            local_world.LocalWorldServer(path, port=0, accounts=fixture.ACCOUNTS)
    with closing(sqlite3.connect(path)) as db:
        assert not table_exists(db, "campaign_state")
        assert not table_exists(db, "local_trades")
    with local_world.LocalWorldServer(path, port=0, accounts=fixture.ACCOUNTS) as world:
        with world.transaction() as db:
            assert table_exists(db, "campaign_state")
            assert table_exists(db, "local_trades")


def test_game_startup_can_use_the_orm_before_publishing_the_listener(tmp_path, monkeypatch):
    """Allow mapped reads during restoration and roll back all earlier game DDL on failure."""
    path = tmp_path / "game.db"

    def reject(database, pack):
        """Perform an ORM read against a just-created table before rejecting the profile."""
        assert isinstance(database, Session)
        assert database.scalar(select(roles.Role.character_id)) is None
        raise RuntimeError("invalid active item")

    with local_world.LocalWorldServer(path, port=0, accounts=fixture.ACCOUNTS) as world:
        with monkeypatch.context() as context:
            context.setattr(storage, "initialize_artifacts", reject)
            with pytest.raises(RuntimeError, match="invalid active item"):
                global_game.GlobalGameServer(
                    world, 0, global_game.Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK
                )
        with world.transaction() as db:
            assert not table_exists(db, "global_roles")
            assert not table_exists(db, "global_role_stats")
            assert table_exists(db, "party_members")
        with global_game.GlobalGameServer(
            world, 0, global_game.Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK
        ):
            with world.transaction() as db:
                assert table_exists(db, "global_roles")
                assert table_exists(db, "global_role_stats")


def test_engine_rolls_back_mapped_writes_on_the_world_connection(tmp_path):
    """The maintenance interface must not impose SQLite autocommit on ORM transactions."""
    with local_world.LocalWorldServer(tmp_path / "engine.db", port=0, accounts=fixture.ACCOUNTS) as world:
        with closing(world.connect()) as connection:
            assert connection.isolation_level is None
            assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with Session(world.account_store.engine) as session:
            with pytest.raises(RuntimeError, match="undo character"), session.begin():
                session.add(Character(id=13, name="Rune", name_key="rune", account_id="local"))
                session.flush()
                raise RuntimeError("undo character")
        assert world.account_store.characters("local") == []


def test_http_close_waits_for_the_last_write_even_after_client_disconnect(tmp_path, monkeypatch):
    """Allow an accepted request to finish and release its SQLite file before shutdown returns."""
    writing, release, closing_server, closed = Event(), Event(), Event(), Event()
    path = tmp_path / "round.db"
    with local_world.LocalWorldServer(path, port=0, accounts=fixture.ACCOUNTS) as world:

        def finish_request(request, address):
            """Keep the request's write transaction open while the listener closes."""
            with world.account_store.new_character("local", "Scout"):
                writing.set()
                if not release.wait(10):
                    raise RuntimeError("owner did not release transaction")

        def stop():
            """Report the exact point where the caller could replace the world file."""
            closing_server.set()
            world.server_close()
            closed.set()

        monkeypatch.setattr(world, "finish_request", finish_request)
        with socket.create_connection(world.server_address, timeout=5):
            world.process_request(*world.get_request())
            assert writing.wait(5)
        worker = Thread(target=stop)
        worker.start()
        try:
            assert closing_server.wait(5)
            assert not closed.wait(0.2)
        finally:
            release.set()
            worker.join(10)
        assert closed.is_set()
        assert world.account_store.characters("local") == [{"id": 1, "name": "Scout"}]
    path.rename(path.with_suffix(".offline"))
