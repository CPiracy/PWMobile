"""Preserve repeated argument order and reject ambiguous singular fields."""

import pytest

from pwm.game.global_card_formation import CARD_OPERATION
from pwm.protocol.catalog import field_values, single_values
from pwm.protocol.global_wire import blob, integer


@pytest.mark.parametrize("tail", [b"", integer(1, 1), integer(4, 2**32 + 1), blob(4, b"\x01")])
def test_card_coordinates_remain_ordered_and_unpacked(tail):
    """Preserve interleaved card coordinates in arrival order and require unpacked integers.

    Args:
        tail: Empty for valid coordinates, otherwise a duplicate selector, overflow or packed value.
    """
    payload = integer(4, 3) + integer(2, 7) + integer(4, 1) + integer(1, 1) + tail
    assert single_values(CARD_OPERATION, payload) is None
    expected = None if tail else {1: 1, 2: 7, 4: (3, 1)}
    assert field_values(CARD_OPERATION, payload) == expected


@pytest.mark.parametrize(
    ("command", "body", "expected"),
    [
        (10361, integer(1, 0) * 2, {1: 0}),
        (11600, integer(1, 0) * 2, {1: 0}),
        (12802, integer(1, 16) + integer(2, 0) + integer(1, 120), {1: 120, 2: 0}),
        (12802, integer(1, 120) + integer(2, 0) + integer(1, 16), {1: 16, 2: 0}),
        (12802, integer(2, 4) + integer(1, 16) + integer(2, 2), {1: 16, 2: 2}),
        (12802, integer(1, 16) + integer(1, 2**32 + 120), None),
        (12802, integer(1, 16) + blob(1, b"x"), None),
        (12802, integer(1, 16) + integer(3, 0), None),
        (CARD_OPERATION, integer(4, 3) + integer(4, 1), None),
    ],
)
def test_last_scalar_is_opt_in_for_read_only_queries(command, body, expected):
    """Retain the final selector without accepting narrowed or repeated-list arguments.

    Args:
        command: Standings request or a control with a repeated field.
        body: Encoded selectors, including duplicate or invalid input.
        expected: Read-only projection, or None for a rejected request.
    """
    assert single_values(command, body) is None
    assert field_values(command, body, last_scalar_wins=True) == expected
