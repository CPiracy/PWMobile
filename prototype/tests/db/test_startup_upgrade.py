"""Preserve an older world's schema until every requested listener can start."""

import sqlite3
import ssl
from contextlib import closing
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from pwm.api.client import ClientWorldServer
from pwm.api.local_world import LocalWorldServer
from pwm.cli import app
from pwm.config.models import Settings
from pwm.game.global_game import GlobalGameServer, Scene


@pytest.fixture
def legacy(tmp_path):
    """Prepare a registered player and a character at revision 0001.

    Args:
        tmp_path: Empty directory for the world.

    Returns:
        Path of the previous release's world file.
    """
    path = tmp_path / "world.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE alembic_version(version_num VARCHAR(32) PRIMARY KEY);
            INSERT INTO alembic_version VALUES ('0001_accounts');
            CREATE TABLE registered_accounts(id TEXT PRIMARY KEY, salt BLOB NOT NULL, password_hash BLOB NOT NULL);
            INSERT INTO registered_accounts VALUES ('explorer', X'01', X'02');
            CREATE TABLE characters(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
                account_id TEXT NOT NULL DEFAULT 'local'
            );
            INSERT INTO characters VALUES (7, 'Old Owner', 'old owner', 'explorer');
            CREATE INDEX characters_by_account ON characters(account_id, id);
            CREATE TABLE met_guide(character_id INTEGER PRIMARY KEY REFERENCES characters(id));
            INSERT INTO met_guide VALUES (7);
        """)
    return path


def snapshot(path):
    """Inspect schema and rows after all startup connections have closed.

    Args:
        path: The world file to inspect.

    Returns:
        Stable SQL statements for the complete file.
    """
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        return list(db.iterdump())


def test_conflicting_account_rolls_back_world_upgrade(legacy):
    """Keep the original file usable after a failed account check.

    Args:
        legacy: World created with the previous account schema.
    """
    before = snapshot(legacy)
    with pytest.raises(ValueError, match="registered account id"):
        LocalWorldServer(legacy, accounts={"explorer": "k" * 32}, port=0)
    assert snapshot(legacy) == before

    with LocalWorldServer(legacy, port=0) as world:
        assert world.account_store.characters("explorer") == [{"id": 7, "name": "Old Owner"}]
    assert any("0002_role_columns" in sql for sql in snapshot(legacy))


def test_invalid_client_enrollment_rolls_back_world_upgrade(legacy):
    """Do not advance the world revision when HTTPS enrollment fails.

    Args:
        legacy: World with one pre-registered character owner.
    """
    before = snapshot(legacy)
    settings = Settings(server={"client": {"name": "Lesson"}})
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with pytest.raises(ValueError, match="Unknown account"):
        ClientWorldServer(legacy, settings=settings, port=0, tls=tls, factors={"other": "A" * 32})
    assert snapshot(legacy) == before

    with ClientWorldServer(legacy, settings=settings, port=0, tls=tls, factors={"explorer": "A" * 32}) as server:
        assert server.sign_ins.accounts == {"explorer"}
    after = snapshot(legacy)
    with pytest.raises(ValueError, match="factor"):
        LocalWorldServer(legacy, port=0)
    assert snapshot(legacy) == after


@pytest.mark.parametrize("reason", ["port", "mail"])
def test_failed_game_start_preserves_the_original_world(legacy, monkeypatch, reason):
    """Roll back the HTTP schema if the requested TCP service cannot start.

    Args:
        legacy: World with an existing role and the previous account schema.
        monkeypatch: Suppress ambient diagnostic credentials during the launch.
        reason: Listener binding failure or invalid mail recipient.
    """
    monkeypatch.delenv("PWM_LAB_ACCESS_KEY", raising=False)
    before = snapshot(legacy)
    config = legacy.with_suffix(".toml")
    (legacy.parent / "mask.bin").write_bytes(b"synthetic")
    profile = """
[server]
database = "world.db"
api_port = 0
game_port = 0

[scenario.inputs]
send_mask_file = "mask.bin"

[scenario.profiles.scene]
class_id = 11
spawn = [1, 2, 3]
"""
    args = ["--config", str(config)]
    delivery = """
[[scenario.profiles.mail]]
guid = 11
role_id = 404
writer = "Test"
content = "Test"
sent_at = 1
"""
    config.write_text(profile + (delivery if reason == "mail" else ""))
    with patch.object(LocalWorldServer, "serve_forever") as serve:
        if reason == "port":
            with patch.object(GlobalGameServer, "server_bind", side_effect=OSError("port unavailable")):
                refused = CliRunner().invoke(app, args)
            assert "port unavailable" in refused.output
        else:
            refused = CliRunner().invoke(app, args)
            assert "recipient" in refused.output
        assert refused.exit_code == 2, refused.output
        serve.assert_not_called()
        assert "localhost:" not in refused.output
        assert snapshot(legacy) == before

        config.write_text(profile)
        started = CliRunner().invoke(app, args)
        assert started.exit_code == 0, started.output
        serve.assert_called_once()
        assert "tcp://127.0.0.1:" in started.output
    assert any("0002_role_columns" in sql for sql in snapshot(legacy))


def test_deferred_upgrade_error_closes_both_listeners(legacy):
    """Release both bound sockets if SQLite rejects the final startup commit.

    Args:
        legacy: Previous world with an extra deferred constraint.
    """
    with closing(sqlite3.connect(legacy)) as db:
        db.executescript("""
            CREATE TABLE audit(role_id INTEGER REFERENCES characters(id) DEFERRABLE INITIALLY DEFERRED);
            CREATE TRIGGER invalid_role AFTER UPDATE ON alembic_version
            BEGIN INSERT INTO audit VALUES (-1); END;
        """)
    before = snapshot(legacy)
    opened = []

    def bind_game(world, *, startup_database):
        """Keep socket references so garbage collection cannot hide a listener leak.

        Args:
            world: HTTP server that owns the transaction.
            startup_database: Open session containing the upgrade.

        Returns:
            Newly bound game service.
        """
        game = GlobalGameServer(world, 0, Scene(11, (1, 2, 3)), send_mask=b"x", startup_database=startup_database)
        opened.extend((world.socket, game.socket))
        return game

    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        LocalWorldServer(legacy, port=0, start_game=bind_game)
    assert [sock.fileno() for sock in opened] == [-1, -1]
    assert snapshot(legacy) == before
