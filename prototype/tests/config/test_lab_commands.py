"""Compare documented lab commands without loading credentials or game resources."""

import shlex
from pathlib import Path

import pytest

from pwm.config.convert import convert_legacy
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import parse_options


@pytest.mark.parametrize(
    "command",
    [
        "--state world.sqlite3 --allow-registration",
        "--state world.sqlite3",
        "--state world.sqlite3 --accounts-file accounts.json",
        "--state world.sqlite3 --accounts-file accounts.json --port 8061",
        "--state world.sqlite3 --accounts-file accounts.json --round-seasons seasons.json",
        "--state world.sqlite3 --port 18061",
        "--state world.sqlite3 --allow-registration --port 8061 --tls-cert chain.pem --tls-key world.key "
        "--game-port 3345 --game-send-mask-file mask.bin --game-scene etherblade.json",
        "--state world.sqlite3 --allow-registration --port 8061 --tls-cert chain.pem --tls-key world.key "
        "--game-port 3345 --game-send-mask-file mask.bin --game-scene scenes/11.json "
        "--game-extra-scene scenes/12.json --game-world-chat-cooldown 0",
        "--state local.db --allow-registration --port 8060 --game-port 3345 --game-scene scene.json "
        "--game-send-mask-file mask.bin",
        "--state local.db --allow-registration --port 0 --game-port 0 --game-scene scene.json "
        "--game-send-mask-file mask.bin",
        "--state local.db --allow-registration --game-port 0 --game-scene room.json "
        "--game-quest exercise.json --game-send-mask-file mask.bin",
    ],
)
def test_command_conversion(tmp_path, monkeypatch, command):
    """Compare every parser option after moving configuration away from the original directory."""
    original = tmp_path / "original lab"
    original.mkdir()
    monkeypatch.chdir(original)
    target = tmp_path / "world.toml"
    argv = shlex.split(command)
    convert_legacy(target, argv)
    source = parse_options(
        argv, database=None, api_port=8060, game_port=None, allow_registration=False, require_game=False
    )[1]
    for key, value in vars(source).items():
        if isinstance(value, Path):
            setattr(source, key, value.resolve())
        elif isinstance(value, list):
            setattr(source, key, [item.resolve() for item in value])
    monkeypatch.chdir(tmp_path)
    files = ConfigFiles.load([target])
    server = files.model.server
    converted = parse_options(
        [],
        database=(target.parent / server.database).resolve(),
        api_port=server.api_port,
        game_port=server.game_port,
        allow_registration=server.allow_registration,
        require_game=False,
        scenario=resolve_scenario(files),
    )[1]
    assert converted == source
    assert not list(original.iterdir())


def test_no_implicit_memory_file(tmp_path):
    """A reserved SQLite name cannot become a persistent database on migration."""
    target = tmp_path / "world.toml"
    with pytest.raises(ValueError, match=":memory:"):
        convert_legacy(target, ["--state", ":memory:"])
    assert not target.exists()


def test_checked_database(tmp_path):
    """Reject the same reserved name in manual configurations."""
    target = tmp_path / "world.toml"
    target.write_text('[server]\ndatabase=":memory:"')
    with pytest.raises(ValueError, match="server.database.*:memory:"):
        ConfigFiles.load([target])
