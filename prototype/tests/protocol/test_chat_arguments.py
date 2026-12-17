"""Validate nested chat metadata through the catalog and dispatch projection."""

import pytest

from pwm.game.global_game import WORLD_CHAT_CHANNEL, item_link_chat_request
from pwm.game.global_personal_chat import SEND_WORLD_CHAT
from pwm.protocol.catalog import field_values
from pwm.protocol.global_wire import blob, integer


@pytest.mark.parametrize("extra", [b"", integer(4, 16), integer(7, 1), integer(3, 8)])
def test_chat_link_requires_one_item_in_reordered_nested_message(extra):
    """Accept a reordered item link with repeated metadata and reject ambiguous nested fields.

    Args:
        extra: Empty for a valid link, otherwise a duplicate or unsupported nested field.
    """
    text = "<a^Кристалл^a>"
    child = integer(4, 16) + integer(3, 8) + integer(1, 0) + integer(5, 2) + integer(5, 1) + extra
    payload = blob(10, child) + integer(2, WORLD_CHAT_CHANNEL) + blob(1, text.encode())
    fields = field_values(SEND_WORLD_CHAT, payload, nested=True)
    parsed = None if fields is None else item_link_chat_request(fields, WORLD_CHAT_CHANNEL)
    if extra:
        assert parsed is None
    else:
        assert parsed == (text, None, 16, 8)
