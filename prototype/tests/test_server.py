"""Check the prototype management entry point."""

import pytest
from typer.testing import CliRunner

import server


def test_start_preserves_server_options(monkeypatch, tmp_path):
    """Pass the database, HTTP port and additional listener arguments unchanged."""
    args = []
    monkeypatch.setattr(server, "start_world", args.extend)
    path = str(tmp_path / "test world.sqlite3")
    result = CliRunner().invoke(server.app, ["--state", path, "--port", "0", "--", "--party-follow"])
    assert result.exit_code == 0, result.output
    assert args == ["--state", path, "--port", "0", "--party-follow"]


def test_port_out_of_range_never_starts_world(monkeypatch):
    """Reject invalid ports before opening the database."""
    monkeypatch.setattr(server, "start_world", lambda args: pytest.fail("unexpected launch"))
    result = CliRunner().invoke(server.app, ["--state", "test.sqlite3", "--port", "65536"])
    assert result.exit_code == 2
