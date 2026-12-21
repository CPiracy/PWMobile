"""Check the PWMobile management entry point."""

import json
import socket
import subprocess
from queue import Queue
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
from rich.text import Text
from typer.testing import CliRunner

from pwm import cli


def test_start_preserves_server_options(monkeypatch, tmp_path):
    """Pass the database, HTTP port and additional listener arguments unchanged."""
    from unittest.mock import Mock

    start = Mock()
    monkeypatch.setattr(cli, "start_world", start)
    path = tmp_path / "test world.db"
    result = CliRunner().invoke(cli.app, ["--database", str(path), "--api-port", "0", "--", "--party-follow"])
    assert result.exit_code == 0, result.output
    start.assert_called_once_with(
        ["--party-follow"],
        database=path,
        api_port=0,
        game_port=None,
        allow_registration=False,
        cdn_root=None,
        cdn_port=None,
    )


@pytest.mark.parametrize("port", ["--api-port", "--game-port", "--cdn-port"])
def test_port_out_of_range_never_starts_world(monkeypatch, port):
    """Reject invalid ports before opening the database.

    Args:
        monkeypatch: Replace the server entry point for this invocation.
        port: Port option that must appear in the diagnostic.
    """
    monkeypatch.setattr(cli, "start_world", lambda *args, **kwargs: pytest.fail("unexpected launch"))
    result = CliRunner().invoke(cli.app, ["--database", "test.db", port, "65536"])
    assert result.exit_code == 2
    assert port in Text.from_ansi(result.output).plain


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--cdn-port", "8080"], "--cdn-root"),
        (["--cdn-root", "."], "--database"),
        (["--cdn-root", "missing"], "--cdn-root"),
        (["--game-port", "8060"], "port"),
    ],
)
def test_invalid_settings_leave_database_untouched(tmp_path, args, message, monkeypatch):
    """Reject incomplete or conflicting settings before starting the server.

    Args:
        tmp_path: Isolated directory for the candidate database.
        args: Incomplete or conflicting command options.
        message: Required diagnostic text without terminal formatting.
        monkeypatch: Run in the isolated directory.
    """
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli.app, ["--database", "data.db", *args])
    assert result.exit_code == 2, result.output
    assert message in Text.from_ansi(result.output).plain
    assert not (tmp_path / "data.db").exists()


@pytest.mark.parametrize("full", [False, True], ids=["api", "api-game-cdn"])
def test_installed_command_starts_world_outside_project(tmp_path, full):
    """Run the installed command with either one or three local listeners."""
    database = tmp_path / "test world.db"
    command = ["pwm", "--database", str(database), "--api-port", "0", "--allow-registration"]
    if full:
        resources = tmp_path / "cdn files"
        resources.mkdir()
        (resources / "version.txt").write_bytes(b"test")
        (tmp_path / "scene.json").write_text('{"class_id": 11, "spawn": [1, 2, 3]}', encoding="utf-8")
        (tmp_path / "mask.bin").write_bytes(b"\x01")
        command += ["--cdn-root", str(resources), "--cdn-port", "0", "--game-port", "0"]
        command += ["--", "--game-scene", "scene.json", "--game-send-mask-file", "mask.bin"]
    with subprocess.Popen(command, cwd=tmp_path, stdout=subprocess.PIPE, text=True) as process:
        ready = Queue()
        count = 3 if full else 1

        def read_addresses():
            """Read only the startup addresses before the server starts logging requests."""
            for _ in range(count):
                ready.put(process.stdout.readline().strip())

        Thread(target=read_addresses, daemon=True).start()
        try:
            addresses = [ready.get(timeout=15) for _ in range(count)]
            api = addresses[-2] if full else addresses[0]
            assert api.startswith("http://localhost:"), addresses
            with urlopen(f"{api}/bootstrap", timeout=5) as response:
                assert json.load(response)["world"] == "lab"
            assert database.stat().st_size > 0
            if full:
                cdn, _, game = addresses
                assert game.startswith("tcp://127.0.0.1:")
                with socket.create_connection(("127.0.0.1", int(game.rsplit(":", 1)[1])), timeout=5):
                    pass
                with urlopen(f"{cdn}/version.txt", timeout=5) as response:
                    assert response.read() == b"test"
                with pytest.raises(HTTPError) as error:
                    urlopen(f"{cdn}/%2e%2e/scene.json", timeout=5)
                assert error.value.code == 404
        finally:
            process.terminate()
