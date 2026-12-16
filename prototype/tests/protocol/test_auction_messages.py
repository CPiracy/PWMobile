"""Validate bid fields before applying any auction operation."""

import pytest

from pwm.game import global_auction as auction
from pwm.protocol.global_wire import integer


@pytest.mark.parametrize("guild", [False, True])
def test_bid_presence_and_reordering(guild):
    """Accept reordered fields and preserve explicit zeroes for guild bids."""
    values = {1: int(not guild), 2: (auction.MAX_BAG_GUID if guild else auction.LOT_GUID_BASE) + 1, 3: 7, 4: 0, 5: 9}
    fields = [integer(key, value) for key, value in values.items()]
    decode = auction.guild_bid_arguments if guild else lambda data: auction.arguments(auction.BUY, data)
    assert decode(b"".join(reversed(fields))) == values
    assert decode(b"".join(fields + fields[:1])) is None
    assert decode(b"".join(fields[1:])) is None
    assert decode(b"".join(fields) + integer(6, 1)) is None
    assert decode(b"".join(fields[:2] + [integer(3, 2**32 + 7)] + fields[3:])) is None


def test_record_request_has_no_fields():
    """Reject extraneous input instead of discarding it."""
    assert auction.arguments(auction.ASK_HISTORY, b"") == {}
    assert auction.arguments(auction.ASK_HISTORY, integer(1, 0)) is None
