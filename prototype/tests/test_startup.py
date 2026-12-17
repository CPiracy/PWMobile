"""Verify startup ordering with local files and loopback listeners."""

import socket
import subprocess
import sys
from contextlib import closing
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from pwm.api.local_world import LocalWorldServer
from pwm.cli import app
from pwm.game.global_game import GlobalGameServer, Scene


@pytest.mark.parametrize(
    "extra",
    [
        ["--game-port", "0"],
        ["--", "--game-world-id", "9999"],
        ["--", "--game-eidolon-missions", "absent.json"],
        ["--", "--game-sacred-book-first-slot-level", "15"],
        ["--game-port", "0", "--", "--game-scene", "missing.json", "--game-send-mask-file", "mask.bin"],
    ],
)
def test_incomplete_game_start_does_not_open_a_world_or_announce_cdn(tmp_path, extra):
    """Reject partial game configuration before opening SQLite or advertising listeners."""
    database = tmp_path / "world.db"
    cdn = tmp_path / "public"
    cdn.mkdir()
    args = ["--database", str(database), "--api-port", "0", "--cdn-port", "0", "--cdn-root", str(cdn)]
    with patch.object(LocalWorldServer, "serve_forever") as serve:
        result = CliRunner().invoke(app, [*args, "--allow-registration", *extra])
    assert result.exit_code == 2, result.output
    assert "http://localhost:" not in result.output
    assert not database.exists()
    serve.assert_not_called()


def test_failed_game_bind_never_delivers_startup_mail(tmp_path):
    """Check that the delivery is committed only on successful startup."""
    scene = Scene(11, (1, 2, 3))
    with LocalWorldServer(tmp_path / "world.db", port=0, allow_registration=True) as world:
        with GlobalGameServer(world, 0, scene, send_mask=b"x", mail=[]) as game:
            role = game.create_role("local", "TestOwner", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])
        letter = {"guid": 11, "role_id": role["id"], "writer": "Test", "content": "Test", "sent_at": 1, "silver": 17}
        with patch.object(GlobalGameServer, "server_bind", side_effect=OSError("port unavailable")):
            with pytest.raises(OSError, match="port unavailable"):
                GlobalGameServer(world, 0, scene, send_mask=b"x", mail=[letter])
        with closing(world.connect()) as db:
            assert db.execute("SELECT COUNT(*) FROM global_mail").fetchone()[0] == 0
        with GlobalGameServer(world, 0, scene, send_mask=b"x", mail=[letter]), closing(world.connect()) as db:
            assert tuple(db.execute("SELECT guid, silver FROM global_mail").fetchone()) == (11, 17)


def test_failed_game_initialization_releases_port(tmp_path):
    """Allow a new listener on the same address after a database validation error."""
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        port = available.getsockname()[1]
    scene = Scene(11, (1, 2, 3))
    missing = {"guid": 1, "role_id": 404, "writer": "Test", "content": "Test", "sent_at": 1}
    with LocalWorldServer(tmp_path / "world.db", port=0, allow_registration=True) as world:
        with pytest.raises(ValueError, match="recipient"):
            GlobalGameServer(world, port, scene, send_mask=b"x", mail=[missing])
        with GlobalGameServer(world, port, scene, send_mask=b"x") as game:
            assert game.server_address[1] == port


def test_sqlite_memory_mode_cannot_persist_between_world_connections():
    """Reject the private SQLite memory database before starting any listeners."""
    with patch.object(LocalWorldServer, "serve_forever") as serve:
        result = CliRunner().invoke(app, ["--database", ":memory:", "--api-port", "0", "--allow-registration"])
    assert result.exit_code == 2, result.output
    assert ":memory:" in result.output
    serve.assert_not_called()


def test_extra_help_does_not_announce_a_listener(tmp_path):
    """Show scenario help without starting the CDN or creating a database."""
    args = ["--database", str(tmp_path / "data.db"), "--cdn-root", str(tmp_path / "cdn"), "--cdn-port", "0"]
    (tmp_path / "cdn").mkdir()
    result = CliRunner().invoke(app, [*args, "--", "--help"])
    assert result.exit_code == 0, result.output
    assert "--game-scene" in result.output
    assert "http://localhost:" not in result.output
    assert not (tmp_path / "data.db").exists()


def test_api_only_server_does_not_load_game_listener(tmp_path):
    """Start the HTTP world in a fresh interpreter without importing the TCP server."""
    program = """
import sys
from pathlib import Path
from unittest.mock import patch

from pwm.api.local_world import LocalWorldServer
from pwm.runtime import start_world

with patch.object(LocalWorldServer, "serve_forever") as serve:
    start_world([], database=Path("api.db"), api_port=0, allow_registration=True)
    serve.assert_called_once()
assert "pwm.game.global_game" not in sys.modules
"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", program],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("http://localhost:")
    assert (tmp_path / "api.db").is_file()


def test_new_toml_world_needs_an_account_source_before_creating_sqlite(tmp_path, monkeypatch):
    """Leave a fresh directory untouched until registration is enabled explicitly.

    Args:
        tmp_path: Isolated directory containing only the launch document.
        monkeypatch: Remove ambient diagnostic credentials during the test.
    """
    monkeypatch.delenv("PWM_LAB_ACCESS_KEY", raising=False)
    config = tmp_path / "local.toml"
    config.write_text('[server]\ndatabase="data.db"\napi_port=0\nallow_registration=false\n')
    database = tmp_path / "data.db"
    args = ["--config", str(config)]
    with patch.object(LocalWorldServer, "serve_forever") as serve:
        rejected = CliRunner().invoke(app, args)
        assert rejected.exit_code == 2, rejected.output
        assert "--allow-registration" in rejected.output
        assert "http://localhost:" not in rejected.output
        serve.assert_not_called()
        assert not database.exists()

        started = CliRunner().invoke(app, [*args, "--allow-registration"])
        assert started.exit_code == 0, started.output
        assert "http://localhost:" in started.output
        serve.assert_called_once()
        assert database.is_file()
