"""Inspect field occurrences before accepting Protobuf's scalar normalization."""

from google.protobuf.empty_pb2 import Empty
from google.protobuf.message import DecodeError
from google.protobuf.unknown_fields import UnknownFieldSet


def _varint_size(value):
    """Compute the minimal encoded length of an unsigned Protobuf integer.

    Args:
        value: Nonnegative wire value, field key or length.

    Returns:
        Number of bytes including the last seven-bit group.
    """
    return max(1, (value.bit_length() + 6) // 7)


def field_occurrences(payload):
    """Preserve duplicate tags, ordering and wire kinds for strict model checks.

    An empty message exposes all fields through the Protobuf runtime. The
    runtime can silently discard bits above uint64 in a ten-byte varint.
    Verify its last byte and the total size using the decoded field lengths.
    Byte strings are opaque and can contain any byte sequence.

    Raises:
        ValueError: Invalid framing, unsupported group, overlong or overflowing number.
    """
    try:
        fields = UnknownFieldSet(Empty.FromString(payload))
    except DecodeError as error:
        raise ValueError("Malformed request") from error
    offset = 0
    for field in fields:
        tag, wire, value = field.field_number, field.wire_type, field.data
        offset += _varint_size(tag << 3)
        if wire == 0:
            width = _varint_size(value)
            offset += width
            if width == 10 and (offset > len(payload) or payload[offset - 1] != 1):
                raise ValueError("Field exceeds uint64")
        elif wire == 2:
            offset += _varint_size(len(value)) + len(value)
        elif wire in (1, 5):
            offset += 8 if wire == 1 else 4
        else:
            raise ValueError("Unsupported group")
        yield tag, wire, value
    if offset != len(payload):
        raise ValueError("Non-minimal or overflowing field")
