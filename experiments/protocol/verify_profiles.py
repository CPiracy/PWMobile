"""Opt-in pytest plugin to verify selected request profiles with the local TCP client."""

from functools import wraps
from pathlib import Path
from unittest.mock import patch

import pytest
from protocol.examples import PROFILES

from pwm.protocol.catalog import command_type
from pwm.protocol.catalog import request as decode


def source(item):
    """Use only the checked-in module and function name, never parameter values."""
    return f"{Path(item.path).stem}::{item.originalname or item.name}"


def pytest_collection_modifyitems(config, items):
    """Run only the referenced local tests and reject a partial selection."""
    selected = []
    others = []
    for item in items:
        (selected if source(item) in PROFILES else others).append(item)
    missing = PROFILES.keys() - {source(item) for item in selected}
    if missing:
        raise pytest.UsageError(f"Missing profile sources: {sorted(missing)}")
    config.hook.pytest_deselected(items=others)
    items[:] = selected


def fingerprint(message):
    """Compare field paths without retaining identifiers, text or repeated values."""
    paths = set()
    for field, value in message.ListFields():
        paths.add((field.number,))
        if field.message_type is not None:
            for child in value if field.is_repeated else (value,):
                paths.update((field.number, *path) for path in fingerprint(child))
    return paths


@pytest.fixture(autouse=True)
def verify_profile(request):
    """Require each profile to occur in its selected test, ignoring malformed requests."""
    from test_global_game import Client

    pending = {
        int(key): fingerprint(command_type(int(key))(**fields))
        for key, fields in PROFILES[source(request.node)].items()
    }
    send = Client.send

    @wraps(send)
    def checked(client, number, body=b""):
        send(client, number, body)
        if number in pending and number != 10002:
            model = decode(number, body, strict=True)
            if model is not None and fingerprint(model) == pending[number]:
                del pending[number]

    with patch.object(Client, "send", checked):
        yield
    assert not pending, f"Missing request profiles: {sorted(pending)}"
