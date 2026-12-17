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
