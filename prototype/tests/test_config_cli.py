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
    second.write_text('[server]\ncdn_root="assets"\ncdn_port=0\n[economy]\nsilver_per_ingot=4321')
    args = ["--config", str(second), "--config", str(first), "--api-port", "0", "--no-allow-registration"]
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    values = start.call_args.kwargs
    assert values["database"] == tmp_path / "data.db"
    assert values["api_port"] == values["cdn_port"] == 0
    assert values["allow_registration"] is False
    assert values["cdn_root"] == public
    assert values["settings"].economy.silver_per_ingot == 4321


@pytest.mark.parametrize("line", ["database=2", "api_port=99999", "allow_registration=1", "unknown=0"])
def test_bad_file_reports_path_before_opening_database(tmp_path, line):
    """Resolve and validate all launch settings before starting any listener."""
    config = tmp_path / "bad.toml"
    config.write_text("[server]\n" + line)
    path = tmp_path / "data.db"
    result = CliRunner().invoke(cli.app, ["--config", str(config), "--database", str(path)])
    assert result.exit_code == 2
    assert "bad.toml" in result.output
    assert not path.exists()


def test_reject_unsupported_pickup_policy(tmp_path):
    """Report unsupported pickup policies before opening the world."""
    config = tmp_path / "policy.toml"
    config.write_text("[game]\npickup_protection_seconds=30")
    result = CliRunner().invoke(cli.app, ["--config", str(config)])
    assert result.exit_code == 2
    assert "pickup_protection_seconds" in result.output
