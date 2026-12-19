"""Exercise the local login projection and recorded character creation bytes."""

import pytest
from protocol.examples import example_body
from protocol.fixture_fields import blob, integer

from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import creation_result
from pwm.protocol.roles import created_role, game_ticket, role_request


def test_project_local_ticket():
    """Only field six represents a ticket in the local world."""
    assert game_ticket(integer(1, 0) + blob(6, b"example") + blob(7, b"other")) == b"example"
    assert game_ticket(blob(7, b"other")) is None
    assert game_ticket(blob(6, b"example")[:-1]) is None


def test_normal_branch_ticket_in_token_field():
    """The normal Unity branch names the account in six and tickets in seven."""
    ticket = b"a" * 32
    assert game_ticket(blob(6, b"local") + blob(7, ticket)) == ticket
    assert game_ticket(blob(6, ticket) + blob(7, b"ignored")) == ticket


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


@pytest.mark.parametrize(
    "fields,expected",
    [
        ({1: b"Example"}, {}),
        (
            {1: b"Example", 2: 0, 3: 9, 4: 2**64 - 1, 5: 2**64 - 2**31, 6: 55},
            {"f3": 0, "f4": 9, "f6": -1, "f7": -(2**31), "f8": 55},
        ),
    ],
)
def test_lab_creation_uses_shared_signed_response(fields, expected):
    """Keep absent visual fields absent and recover signed appearance IDs in the shared response.

    Args:
        fields: Lab creation fields in their unsigned wire representation.
        expected: Optional numeric fields expected after signed conversion.
    """
    data = creation_result({"id": 2**54, "name": "Example"}, fields, [9, 8, 9])
    model = command_type(10005)
    assert model.FromString(data) == model(f1=0, f2="Example", f5=2**54, f10=[9, 8, 9], **expected)
