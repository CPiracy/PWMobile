"""Preserve an older world's schema until every requested listener can start."""

import sqlite3
import ssl
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from threading import Event, Thread
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from pwm.api.client import ClientWorldServer
from pwm.api.local_world import LocalWorldServer
from pwm.cli import app
from pwm.config.models import Settings
from pwm.db import roles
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


@pytest.mark.parametrize("integrated", [False, True], ids=["http", "game"])
def test_upgrade_rejects_restored_backup_with_broken_foreign_keys(legacy, integrated):
    """Leave a migrated copy unchanged if saved references have no parent row."""
    backup = legacy.with_name("restored.db")
    with closing(sqlite3.connect(legacy)) as source, closing(sqlite3.connect(backup)) as target:
        source.execute("PRAGMA foreign_keys=OFF")
        with source:
            source.execute("INSERT INTO met_guide VALUES (8)")
        source.backup(target)
        assert target.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert target.execute("PRAGMA foreign_key_check").fetchall()
        before = sorted(target.iterdump())

    start_game = bind_storage_game if integrated else None
    with (
        pytest.raises(sqlite3.DatabaseError, match="Foreign key"),
        LocalWorldServer(backup, port=0, start_game=start_game) as world,
    ):
        if world.game is not None:
            world.game.server_close()
    with closing(sqlite3.connect(backup)) as target:
        assert sorted(target.iterdump()) == before
        assert target.execute("SELECT version_num FROM alembic_version").fetchone() == ("0001_accounts",)
        with target:
            target.execute("DELETE FROM met_guide WHERE character_id=8")

    with ExitStack() as stack:
        world = stack.enter_context(LocalWorldServer(backup, port=0, start_game=start_game))
        if integrated:
            stack.enter_context(world.game)
        assert world.account_store.characters("explorer") == [{"id": 7, "name": "Old Owner"}]
    assert any("0002_role_columns" in sql for sql in snapshot(backup))


def test_foreign_key_scan_runs_only_when_revision_changes(legacy):
    """Avoid a full validation scan when restarting the same migrated file."""
    checks = []
    connect = LocalWorldServer.connect

    def traced_connect(world):
        connection = connect(world)
        connection.set_trace_callback(
            lambda statement: checks.append(True) if statement.upper() == "PRAGMA FOREIGN_KEY_CHECK" else None
        )
        return connection

    with patch.object(LocalWorldServer, "connect", traced_connect):
        with LocalWorldServer(legacy, port=0):
            assert checks == [True]
        with LocalWorldServer(legacy, port=0):
            assert checks == [True]


def test_upgrade_with_empty_stats_restores_optional_parent(legacy):
    """Allow a partial but consistent game schema to install its missing parent."""
    with closing(sqlite3.connect(legacy)) as db:
        db.execute(roles.STATS_SCHEMA)
    with LocalWorldServer(legacy, port=0, start_game=bind_storage_game) as world, world.game:
        with world.transaction() as db:
            assert db.connection().exec_driver_sql("SELECT COUNT(*) FROM global_roles").scalar() == 0
    assert any("0002_role_columns" in sql for sql in snapshot(legacy))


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


@pytest.fixture
def launch_profile(legacy, monkeypatch):
    """Prepare a previous world with all three listeners enabled.

    Args:
        legacy: Path to the older database.
        monkeypatch: Suppress ambient diagnostic credentials during the launch.

    Returns:
        Path of a valid server configuration.
    """
    monkeypatch.delenv("PWM_LAB_ACCESS_KEY", raising=False)
    config = legacy.with_suffix(".toml")
    (legacy.parent / "public").mkdir()
    (legacy.parent / "mask.bin").write_bytes(b"synthetic")
    config.write_text("""
[server]
database = "world.db"
api_port = 0
game_port = 0
cdn_port = 0
cdn_root = "public"

[scenario.inputs]
send_mask_file = "mask.bin"

[scenario.profiles.scene]
class_id = 11
spawn = [1, 2, 3]
""")
    return config


@pytest.mark.parametrize("reason", ["port", "mail"])
def test_failed_game_start_preserves_the_original_world(legacy, launch_profile, reason):
    """Roll back the HTTP schema if the requested TCP service cannot start.

    Args:
        legacy: World with an existing role and the previous account schema.
        launch_profile: Valid world and CDN configuration.
        reason: Listener binding failure or invalid mail recipient.
    """
    before = snapshot(legacy)
    config = launch_profile
    profile = config.read_text()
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


@pytest.mark.parametrize(
    "fault_sql",
    [
        "SELECT RAISE(ABORT, 'reject migration');",
        "UPDATE alembic_version SET version_num = '0001_accounts';",
    ],
    ids=["statement-abort", "rewound-revision"],
)
def test_failed_wal_upgrade_preserves_committed_roles_and_revision(legacy, fault_sql):
    """Preserve committed rows after a synthetic migration failure under an active WAL reader.

    Args:
        legacy: Populated test database with a previous account schema.
        fault_sql: Injected SQLite trigger action rejecting or silently rewinding the revision update.
    """
    with closing(sqlite3.connect(legacy)) as writer:
        writer.executescript(
            """
            CREATE TABLE global_roles(
                character_id INTEGER PRIMARY KEY, sex INTEGER NOT NULL, profession INTEGER NOT NULL,
                hair INTEGER NOT NULL, face INTEGER NOT NULL, body INTEGER NOT NULL,
                x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL
            );
            INSERT INTO global_roles VALUES(7, 0, 4, 17, 5, 23, 1, 2, 3);
            """
        )
        writer.executescript(
            """
            CREATE TRIGGER reject_revision AFTER UPDATE ON alembic_version
            WHEN NEW.version_num = '0002_role_columns'
            BEGIN
                UPDATE characters SET name = 'Unexpected owner';
            """
            + fault_sql
            + " END;"
        )
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        with closing(sqlite3.connect(legacy)) as reader:
            reader.execute("BEGIN")
            assert reader.execute("SELECT x FROM global_roles").fetchone() == (1,)
            with writer:
                writer.execute("UPDATE global_roles SET x=4.25")
                writer.execute("UPDATE characters SET name='Saved Owner'")
            before = snapshot(legacy)
            assert legacy.with_name(legacy.name + "-wal").stat().st_size > 0

            with pytest.raises(sqlite3.DatabaseError), LocalWorldServer(legacy, port=0):
                pass
            assert snapshot(legacy) == before
            assert reader.execute("SELECT x FROM global_roles").fetchone() == (1,)
            assert reader.execute("SELECT version_num FROM alembic_version").fetchone() == ("0001_accounts",)

            with writer:
                writer.execute("DROP TRIGGER reject_revision")
            with LocalWorldServer(legacy, port=0) as world:
                assert world.account_store.characters("explorer") == [{"id": 7, "name": "Saved Owner"}]
                with closing(world.connect()) as current:
                    assert tuple(current.execute("SELECT x, appearance FROM global_roles").fetchone()) == (4.25, b"")
                    assert (
                        current.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0002_role_columns"
                    )


def test_deferred_upgrade_error_closes_both_listeners(legacy):
    """Release both bound sockets if SQLite rejects the final startup commit.

    Args:
        legacy: Previous world with an extra deferred constraint.
    """
    with closing(sqlite3.connect(legacy)) as db:
        db.executescript("""
            CREATE TABLE audit(role_id INTEGER REFERENCES characters(id) DEFERRABLE INITIALLY DEFERRED);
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
        startup_database.connection().exec_driver_sql("INSERT INTO audit VALUES (-1)")
        return game

    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        LocalWorldServer(legacy, port=0, start_game=bind_game)
    assert [sock.fileno() for sock in opened] == [-1, -1]
    assert snapshot(legacy) == before
    with closing(sqlite3.connect(legacy)) as handle:
        assert handle.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


@pytest.mark.parametrize("failure", [1, 2])
def test_unavailable_listener_thread_leaves_revision_intact(legacy, launch_profile, failure):
    """Stop without advancing the database if a requested worker cannot start.

    Args:
        legacy: Existing world still usable by the earlier release.
        launch_profile: Valid world and CDN configuration.
        failure: Index of the failed worker, starting at one.
    """
    before = snapshot(legacy)
    config = launch_profile
    workers = []
    start = Thread.start

    def start_worker(worker):
        """Refuse the selected worker and keep prior threads for the cleanup check.

        Args:
            worker: Thread created for a requested listener.
        """
        workers.append(worker)
        if len(workers) == failure:
            raise RuntimeError("can't start new thread")
        start(worker)

    with (
        patch.object(Thread, "start", start_worker),
        patch.object(LocalWorldServer, "serve_forever") as serve,
    ):
        result = CliRunner().invoke(app, ["--config", str(config)])

    assert result.exit_code != 0
    assert len(workers) == failure
    assert not any(worker.is_alive() for worker in workers)
    serve.assert_not_called()
    assert "localhost:" not in result.output
    assert snapshot(legacy) == before


@pytest.mark.parametrize("after_wake", [False, True])
def test_interrupted_worker_activation_stops_before_socket_close(legacy, launch_profile, after_wake):
    """Handle interruption just after waking a listener without leaving a busy worker.

    Args:
        legacy: Existing world to upgrade for this run.
        launch_profile: Valid world and CDN configuration.
        after_wake: Interrupt either side of the transfer to the worker.
    """
    signal = Event()
    wake = signal.set
    stopped = Event()
    sequence = []

    def interrupted():
        """Interrupt the main thread once and let cleanup complete the handoff."""
        if sequence:
            wake()
            return
        sequence.append("interrupt")
        if after_wake:
            wake()
        raise KeyboardInterrupt

    def serve():
        """Bound the test even if the shutdown callback was not registered."""
        if not stopped.wait(1):
            sequence.append("timeout")

    def shutdown():
        """Record shutdown before ExitStack can close the listener."""
        sequence.append("shutdown")
        stopped.set()

    with (
        patch("pwm.runtime.Event", side_effect=[Event(), signal]),
        patch.object(signal, "set", interrupted),
        patch.object(GlobalGameServer, "serve_forever", side_effect=serve),
        patch.object(GlobalGameServer, "shutdown", side_effect=shutdown),
        patch.object(LocalWorldServer, "serve_forever") as main,
    ):
        result = CliRunner().invoke(app, ["--config", str(launch_profile)])
    assert result.exit_code != 0
    assert sequence == ["interrupt", "shutdown"]
    main.assert_not_called()


def bind_storage_game(world, *, startup_database):
    """Bind a game listener sharing the world startup transaction.

    Args:
        world: Loopback API server.
        startup_database: Active session for both listeners.

    Returns:
        The bound game service.
    """
    return GlobalGameServer(world, 0, Scene(11, (1, 2, 3)), send_mask=b"x", startup_database=startup_database)


def test_integrated_world_reuses_wal_connections_and_releases_the_file(legacy):
    """Keep foreign keys and committed state across thread handoffs, shutdown and restart."""

    with LocalWorldServer(legacy, port=0, start_game=bind_storage_game) as world, world.game:

        def inspect_connection():
            """Return the checked connection for identity and disposal checks."""
            with world.transaction() as session:
                connection = session.connection().connection.driver_connection
                assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
                assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
                return connection

        first = inspect_connection()
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(inspect_connection).result(timeout=3) is first
        with world.account_store.new_character("explorer", "Second") as (role, _):
            assert role not in world.account_store.characters("explorer")
    with pytest.raises(sqlite3.ProgrammingError):
        first.execute("SELECT 1")
    moved = legacy.rename(legacy.with_name("reopened.db"))
    with LocalWorldServer(moved, port=0) as reopened:
        assert role in reopened.account_store.characters("explorer")


def test_integrated_pool_saturation_replies_then_recovers(tmp_path):
    """Report a retryable failure if all game connections remain checked out."""

    from test_local_world import TEST_KEY, request, short_pool_timeout

    from pwm.runtime import _reserve_worker

    with short_pool_timeout(), ExitStack() as stack:
        start = _reserve_worker(stack)
        world = stack.enter_context(
            LocalWorldServer(tmp_path / "world.db", TEST_KEY, port=0, start_game=bind_storage_game)
        )
        stack.enter_context(world.game)
        start(world)
        status, session = request(world.server_port, "POST", "/session", TEST_KEY)
        assert status == 201
        with ExitStack() as held:
            for _ in range(15):
                database = held.enter_context(world.transaction())
                assert database.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
            assert request(world.server_port, "GET", "/characters", session["token"]) == (
                503,
                {"error": "storage_unavailable"},
            )
        assert request(world.server_port, "GET", "/characters", session["token"]) == (200, {"characters": []})
