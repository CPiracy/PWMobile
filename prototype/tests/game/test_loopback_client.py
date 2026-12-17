"""Exercise the independent loopback observer with partial and complete frames."""

import io

import pytest
from loopback_client import Client, integer

from pwm.protocol.global_wire import HEADER


@pytest.mark.parametrize(
    "tail",
    (
        HEADER.pack(HEADER.size, 10068)[:-1],
        HEADER.pack(HEADER.size - 1, 10068),
        HEADER.pack(HEADER.size + 1, 10068),
        HEADER.pack(HEADER.size + 3, 10068) + b"ab",
    ),
)
def test_incomplete_frames_do_not_count_as_protobuf_messages(tail):
    """Distinguish a truncated response from a valid empty payload and clean EOF."""
    nonce = integer(1, 2)
    challenge = HEADER.pack(HEADER.size + len(nonce), 10001) + nonce
    client = Client(None, io.BytesIO(challenge + tail))
    with pytest.raises((EOFError, ValueError)):
        client.receive()


def test_empty_message_remains_distinct_from_an_orderly_close():
    """Report a complete empty response once and an orderly EOF on the next read."""
    nonce = integer(1, 2)
    challenge = HEADER.pack(HEADER.size + len(nonce), 10001) + nonce
    clean = Client(None, io.BytesIO(challenge + HEADER.pack(HEADER.size, 10068)))
    assert clean.receive() == (10068, b"")
    assert clean.receive() is None
