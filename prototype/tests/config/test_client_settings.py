"""Verify the optional client API policy in authored server settings."""

import pytest
from pydantic import ValidationError

from pwm.config.documents import ConfigFiles
from pwm.config.models import ClientSettings, Server, Settings


def test_client_opt_in(tmp_path):
    """Existing documents stay unchanged and never enable client access implicitly."""
    path = tmp_path / "server.toml"
    files = ConfigFiles.create(path, Settings(server=Server(api_port=0)))
    before = path.read_bytes()
    assert files.model.server.client is None
    assert b"client" not in before
    files.save()
    assert path.read_bytes() == before


def test_client_defaults(tmp_path):
    """Only the public display name is needed to enable the client API."""
    path = tmp_path / "world.toml"
    path.write_text("[server.client]\nname = 'Мир 42'\n", encoding="utf-8")
    files = ConfigFiles.load([path])
    assert files.model.server.client.model_dump() == {
        "name": "Мир 42",
        "access_seconds": 3600,
        "refresh_seconds": 2592000,
        "challenge_seconds": 120,
        "attempt_limit": 10,
        "cooldown_seconds": 60,
    }
    before = path.read_bytes()
    files.save()
    assert path.read_bytes() == before


def test_client_round_trip(tmp_path):
    """Edit a named server and a timeout in separate source documents."""
    path = tmp_path / "local.toml"
    policy = tmp_path / "policy.toml"
    client = ClientSettings(name="A" * 80, access_seconds=600, attempt_limit=3)
    files = ConfigFiles.create(path, Settings(server=Server(client=client)))
    assert files.model.server.client == client
    assert "[server.client]" in path.read_text()
    policy.write_bytes(b"server.client.refresh_seconds = 172800 # days\r\n")
    files = ConfigFiles.load([path, policy])
    files.model.server.client.name = "World 7"
    files.model.server.client.refresh_seconds = 259200
    files.save()
    assert policy.read_bytes() == b"server.client.refresh_seconds = 259200 # days\r\n"
    assert ConfigFiles.load([policy, path]).model == files.model


@pytest.mark.parametrize("name", ["", " ", " World", "World ", "Bad\nName", "Bad\x00Name", "A" * 81, "A\u200bB", 2])
def test_bad_name(name):
    """Reject missing text, invisible controls and labels needing trimming."""
    with pytest.raises(ValidationError):
        ClientSettings(name=name)


@pytest.mark.parametrize(
    ("field", "limit"),
    [
        ("access_seconds", 86400),
        ("refresh_seconds", 365 * 86400),
        ("challenge_seconds", 900),
        ("attempt_limit", 100),
        ("cooldown_seconds", 86400),
    ],
)
def test_client_limits(field, limit):
    """Validate both interval boundaries and reject implicit type changes."""
    client = ClientSettings(name="World", **{field: 1})
    setattr(client, field, limit)
    for invalid in [True, "1", 1.0, 0, -1, limit + 1]:
        with pytest.raises(ValidationError):
            setattr(client, field, invalid)
        assert getattr(client, field) == limit


@pytest.mark.parametrize("field", ["password", "key", "accounts", "accounts_file", "tls_key", "other"])
def test_client_extra_fields(tmp_path, field):
    """The diagnostic identifies the setting without echoing its rejected value."""
    path = tmp_path / "invalid.toml"
    path.write_text(f"[server.client]\nname='World'\n{field}='unexpected-value'\n")
    with pytest.raises(ValueError, match=rf"invalid\.toml.*server\.client\.{field}") as error:
        ConfigFiles.load([path])
    assert "unexpected-value" not in str(error.value)
    assert "unexpected-value" not in str(error.value.__cause__)
    invalid = {"name": "World", field: "unexpected-value"}
    for model, values in [(ClientSettings, invalid), (Server, {"client": invalid})]:
        with pytest.raises(ValidationError) as direct:
            model.model_validate(values)
        assert "unexpected-value" not in str(direct.value)


def test_empty_client_block(tmp_path):
    """Reject an incomplete opt-in rather than silently disabling the feature."""
    path = tmp_path / "invalid.toml"
    path.write_text("[server.client]\n")
    with pytest.raises(ValueError, match=r"invalid\.toml.*server\.client\.name"):
        ConfigFiles.load([path])
