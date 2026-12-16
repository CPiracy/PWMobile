"""Check strict Protobuf decoding before NPC purchases, sales, buyback and exchange."""

import pytest

from pwm.game.global_exchange import EXCHANGE_BUY
from pwm.game.global_shop import MAX_BALANCE, SHOP_BUY, SHOP_BUYBACK, SHOP_SELL, shop_arguments
from pwm.protocol.global_wire import blob, integer


@pytest.mark.parametrize(
    "opcode, arguments",
    [
        (SHOP_BUY, (37, 0, 999)),
        (SHOP_SELL, (0, MAX_BALANCE)),
        (SHOP_BUYBACK, (37, MAX_BALANCE)),
        (EXCHANGE_BUY, (1, 49)),
    ],
)
def test_shop_request_requires_each_varint_exactly_once(opcode, arguments):
    """Preserve zero, 64-bit GUIDs and arbitrary field order without accepting lossy decoding."""
    fields = [integer(tag, value) for tag, value in enumerate(arguments, 1)]
    payload = b"".join(fields)
    assert shop_arguments(opcode, payload) == arguments
    assert shop_arguments(opcode, b"".join(reversed(fields))) == arguments
    for i, field in enumerate(fields):
        assert shop_arguments(opcode, payload + field) is None
        assert shop_arguments(opcode, b"".join(fields[:i] + fields[i + 1 :])) is None
    for extra in (integer(4, 1), blob(1, b""), b"\x80"):
        assert shop_arguments(opcode, payload + extra) is None
    for invalid in (-1, 2**32 + arguments[0]):
        assert shop_arguments(opcode, integer(1, invalid) + b"".join(fields[1:])) is None


def test_shop_arguments_reject_unrecognized_command():
    assert shop_arguments(0, integer(1, 0) + integer(2, 1)) is None
