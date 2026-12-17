"""Validate exact order requests before any payment or delivery."""

import pytest

from pwm.protocol.catalog import command_type, request, unsigned_arguments
from pwm.protocol.global_wire import integer


@pytest.mark.parametrize(
    ("command", "args"),
    [
        (10148, (4, 2, 0, 500)),
        (12878, (1, 2, 1000, 2**32 - 1)),
        (11120, (17, 1, 700)),
        (10941, (1, 3, 7, 0)),
        (12824, (2,)),
    ],
)
def test_orders_require_unambiguous_nonnegative_values(command, args):
    """Restore argument order by tag and reject duplicate, extra, negative or overflowing values.

    Args:
        command: Order type selecting the numeric schema.
        args: Expected nonnegative arguments in ascending tag order.
    """
    packet = b"".join(integer(field, value) for field, value in reversed(list(enumerate(args, 1))))
    assert unsigned_arguments(command, packet, len(args), decoded=request(command, packet)) == args
    for extra in (integer(1, args[0]), integer(27, 0)):
        assert unsigned_arguments(command, packet + extra, len(args)) is None
    assert unsigned_arguments(command, command_type(command)(f1=-1).SerializeToString(), 1) is None
    assert unsigned_arguments(command, integer(1, 2**32 + 1), 1) is None
