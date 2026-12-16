"""Exercise the local login projection and recorded character creation bytes."""

import pytest
from protocol.examples import example_body

from pwm.protocol.global_wire import blob, integer
from pwm.protocol.roles import created_role, game_ticket, role_request


def test_project_local_ticket():
    """Only field six represents a ticket in the local world."""
    assert game_ticket(integer(1, 0) + blob(6, b"example") + blob(7, b"other")) == b"example"
    assert game_ticket(blob(7, b"other")) is None
    assert game_ticket(blob(6, b"example")[:-1]) is None


def test_creation_wire_order():
    """Preserve response field order and tolerate unrelated optional request fields."""
    payload = example_body(10004, "appearance")
    name, fields, appearance = role_request(payload + integer(99, 1))
    assert created_role({"id": 1, "name": name}, fields, appearance) == example_body(10005, "created")


@pytest.mark.parametrize("extra", [integer(2, 2**32), integer(7, 2**32), integer(7, 0) * 4097, blob(4, b"bad")])
def test_role_wire_overflow(extra):
    """Reject invalid data before Protobuf can narrow it into range."""
    with pytest.raises(ValueError):
        role_request(blob(1, b"Example") + integer(2, 0) + integer(3, 1) + extra)
