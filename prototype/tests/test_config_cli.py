"""Exercise the combined command line and multi-document launch contract."""

from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from pwm import cli


def test_launch_from_split_configuration(monkeypatch, tmp_path):
    """CLI values win and relative paths belong to their defining files."""
    start = Mock()
    monkeypatch.setattr(cli, "start_world", start)
    first = tmp_path / "custom.toml"
    first.write_text('[server]\ndatabase="data.db"\napi_port=8111\nallow_registration=true')
    public = tmp_path / "assets"
    public.mkdir()
    second = tmp_path / "extra.toml"
    second.write_text(
        '[server]\ncdn_root="assets"\ncdn_port=0\n[economy]\nsilver_per_ingot=4321\ndelivery.event="mail"'
    )
    args = ["--config", str(second), "--config", str(first), "--api-port", "0", "--no-allow-registration"]
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    values = start.call_args.kwargs
    assert values["database"] == tmp_path / "data.db"
    assert values["api_port"] == values["cdn_port"] == 0
    assert values["allow_registration"] is False
    assert values["cdn_root"] == public
    assert values["settings"].economy.silver_per_ingot == 4321
    assert values["settings"].economy.delivery == {"event": "mail"}


@pytest.mark.parametrize(
    "line",
    [
        "database=2",
        "api_port=99999",
        "world_status=0",
        "world_status=true",
        'world_status="auto"',
        "allow_registration=1",
        "unknown=0",
    ],
)
def test_bad_file_reports_path_before_opening_database(tmp_path, line):
    """Resolve and validate all launch settings before starting any listener."""
    config = tmp_path / "bad.toml"
    config.write_text("[server]\n" + line)
    path = tmp_path / "data.db"
    result = CliRunner().invoke(cli.app, ["--config", str(config), "--database", str(path)])
    assert result.exit_code == 2
    assert "bad.toml" in result.output
    assert not path.exists()


def test_reject_negative_pickup_policy(tmp_path):
    """Report invalid pickup policies before opening the world."""
    config = tmp_path / "policy.toml"
    config.write_text("[game]\npickup_protection_seconds=-1")
    result = CliRunner().invoke(cli.app, ["--config", str(config)])
    assert result.exit_code == 2
    assert "pickup_protection_seconds" in result.output


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("quests.1.rewards", "[{items=[{id=1,quantity=1}]}]"),
    ],
)
def test_reserved_rule_diagnostic(tmp_path, monkeypatch, key, value):
    """Report the source of a valid editor rule that the runtime cannot honor."""
    start = Mock()
    monkeypatch.setattr(cli, "start_world", start)
    path = tmp_path / "future.toml"
    path.write_text(f'{key}={value}\nserver.database="demo.db"')
    result = CliRunner().invoke(cli.app, ["--config", str(path)])
    assert result.exit_code == 2
    assert "future.toml" in result.output and key.split(".")[0] in result.output
    start.assert_not_called()


def test_repeat_configuration_file_is_an_error_before_launch(tmp_path, monkeypatch):
    """Report a repeated document even if both CLI arguments resolve to the same path.

    Args:
        tmp_path: Temporary configuration directory.
        monkeypatch: Replace the server entry point so a bad invocation cannot start a listener.
    """
    path = tmp_path / "duplicate.toml"
    original = b'[server]\r\ndatabase="local.db" # world\r\n'
    path.write_bytes(original)
    start = Mock()
    monkeypatch.setattr(cli, "start_world", start)
    result = CliRunner().invoke(cli.app, ["--config", str(path), "--config", str(path)])
    assert result.exit_code == 2, result.output
    assert "duplicate.toml" in result.output and "Duplicate" in result.output
    assert path.read_bytes() == original
    start.assert_not_called()
