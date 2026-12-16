"""Protobuf messages for the verified Global payloads, independent of TCP framing."""

from importlib.resources import files

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError

from pwm.protocol.global_wire import scalar_fields

DESCRIPTORS = files(__package__).joinpath("global_17990.pb").read_bytes()
_POOL = descriptor_pool.DescriptorPool()
for schema in descriptor_pb2.FileDescriptorSet.FromString(DESCRIPTORS).file:
    _POOL.Add(schema)


def message_type(name):
    """Resolve a reconstructed Global message in the private descriptor pool.

    Args:
        name: Name relative to the Global package.

    Returns:
        Protobuf message class for the selected payload.

    Raises:
        KeyError: The package does not declare this name.
    """
    descriptor = _POOL.FindMessageTypeByName(f"pwmobile.global17990.{name}")
    return message_factory.GetMessageClass(descriptor)


def inventory_request(cls, payload):
    """Read an unpacked inventory request, rejecting lossy Protobuf normalization.

    Args:
        cls: Message class with only unpacked varint fields.
        payload: Request bytes without framing.

    Returns:
        Parsed request or None for unknown fields, duplicates, malformed values
        or implicit type conversions. Equivalent field orderings are accepted.
    """
    try:
        request = cls.FromString(payload)
        request.DiscardUnknownFields()
        canonical = request.SerializeToString()
        if canonical == payload:
            return request
        types = {field.number: 0 for field in cls.DESCRIPTOR.fields}
        fields = sorted(scalar_fields(payload, wire_types=types))
        if fields == sorted(scalar_fields(canonical)):
            return request
    except (DecodeError, IndexError, ValueError):
        return None
    return None
