"""Verify the Protobuf path without a second decode of an already parsed request."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from protocol.fixture_fields import blob, integer

from pwm.game.global_game import GameHandler
from pwm.protocol.catalog import command_type, request
from pwm.protocol.global_market_wire import BUY_MARKET_ITEM, OPEN_MARKET, market_arguments
from pwm.protocol.global_wire import transform


def test_market_reuses_the_parsed_frame_and_keeps_field_numbers():
    """Resolve reordered purchase fields by tag without decoding the supplied model again."""
    payload = integer(2, 846) + integer(3, 5) + integer(1, 21)
    decoded = request(BUY_MARKET_ITEM, payload)
    with patch("pwm.protocol.global_market_wire.request", side_effect=AssertionError):
        assert market_arguments(BUY_MARKET_ITEM, payload, decoded=decoded) == (21, 846, 5)


@pytest.mark.parametrize(
    "extra",
    [integer(1, 21), integer(4, 1), integer(3, 2**32 + 5), blob(1, b"")],
)
def test_purchase_rejects_duplicates_extensions_and_wrong_types(extra):
    """Reject an ambiguous purchase even when the first three arguments are valid.

    Args:
        extra: Duplicate, unsupported, overflowing or wrongly typed purchase field.
    """
    body = integer(1, 21) + integer(2, 846) + integer(3, 5) + extra
    assert market_arguments(BUY_MARKET_ITEM, body) is None


def test_invalid_utf8_and_truncated_data_are_not_names():
    """Reject both invalid UTF-8 and a truncated length-delimited market name."""
    for payload in (blob(1, b"\xff"), b"\x0a\x02a"):
        assert market_arguments(OPEN_MARKET, payload) is None


def test_typed_response_is_serialized_before_queueing():
    """Write an explicit false value and prevent a model for another command from reaching the writer."""
    writer = Mock()
    handler = SimpleNamespace(scene_update_thread=None, write_wire_frame=writer)
    body = command_type(12640)(f1=False)
    GameHandler.write_reply(handler, 12640, body)
    writer.assert_called_once_with(12640, b"\x08\x00")
    with pytest.raises(ValueError):
        GameHandler.write_reply(handler, 10248, body)
    assert writer.call_count == 1


def test_market_frame_unmasked_and_decoded_once():
    """Unmask a purchase once and deliver its ordered arguments in one trade call."""
    trade = Mock()
    handler = SimpleNamespace(
        server=SimpleNamespace(registry=None, market=True),
        nonce=11,
        role_id=None,
        scene_acknowledged=True,
        trade_at_market=trade,
    )
    payload = integer(1, 21) + integer(2, 846) + integer(3, 5)
    body = transform(payload, handler.nonce)
    with patch("pwm.game.global_game.transform", wraps=transform) as unmask:
        GameHandler.dispatch(handler, BUY_MARKET_ITEM, body)
    unmask.assert_called_once_with(body, handler.nonce)
    trade.assert_called_once_with(BUY_MARKET_ITEM, (21, 846, 5))
