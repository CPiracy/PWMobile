"""Verify lossless scalar validation against narrow and wide wire types."""

import pytest

from pwm.protocol.catalog import single_values
from pwm.protocol.global_wire import blob, integer
from pwm.protocol.roles import role_request

OVERFLOW = b"\xff" * 9 + b"\x03"
WRAPPED_ZERO = b"\x80" * 9 + b"\x02"


@pytest.mark.parametrize("suffix", [OVERFLOW, WRAPPED_ZERO])
def test_overwide_optional_fields_do_not_wrap(suffix):
    body = blob(1, b"Example") + integer(2, 0) + integer(3, 1)
    for tag in (4, 5, 6, 7, 9):
        with pytest.raises(ValueError):
            role_request(body + bytes([tag << 3]) + suffix)


def test_presentation_bytes_and_maximum_uint64_are_not_overflow():
    body = blob(1, b"Example") + integer(2, 0) + integer(3, 1) + blob(10, OVERFLOW)
    assert role_request(body)[0] == "Example"
    assert single_values(13022, integer(1, 2**64 - 1)) == {1: 2**64 - 1}
    assert single_values(13022, b"\x08" + OVERFLOW) is None


def test_overflow_in_nested_message_is_not_a_valid_unsigned_id():
    nested = b"\x08" + OVERFLOW + integer(2, 1)
    assert single_values(12064, blob(1, nested) + integer(2, 0), nested=True) is None
