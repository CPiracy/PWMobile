"""Standard Protobuf codec for every numeric Global command, independent of framing."""

from importlib.resources import files
from types import MappingProxyType

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError
from google.protobuf.unknown_fields import UnknownFieldSet

from pwm.protocol.global_wire import scalar_fields


def _catalog():
    binary = files(__package__).joinpath("catalog.pb").read_bytes()
    [schema] = descriptor_pb2.FileDescriptorSet.FromString(binary).file
    pool = descriptor_pool.DescriptorPool()
    definitions = pool.Add(schema).message_types_by_name
    return MappingProxyType(
        {int(name[3:]): descriptor for name, descriptor in definitions.items() if name.startswith(("CG_", "GC_"))}
    )


COMMANDS = _catalog()


def command_type(number):
    """Return the generated class for an opcode, including all its nested field types."""
    return message_factory.GetMessageClass(COMMANDS[number])


def _known_fields(message):
    if UnknownFieldSet(message):
        return False
    for field, value in message.ListFields():
        if field.message_type is not None:
            children = value if field.is_repeated else (value,)
            if not all(_known_fields(child) for child in children):
                return False
    return True


def request(number, payload, *, registry=None, strict=False):
    """Decode a client message, preserving compatible extensions by default.

    Args:
        number: Numeric command in the frame.
        payload: Unmasked body.
        registry: Optional application-supplied command classes for a reviewed build.
        strict: Reject unknown fields, including nested extensions.

    Returns:
        Parsed client message or None. Business checks including duplicate rejection
        remain the responsibility of the command handler.
    """
    if registry is None:
        if number not in COMMANDS:
            return None
        cls = command_type(number)
    else:
        cls = registry.get(number)
    if cls is None or not cls.DESCRIPTOR.name.startswith("CG_"):
        return None
    try:
        message = cls.FromString(payload)
        return message if not strict or _known_fields(message) else None
    except (DecodeError, UnicodeError, ValueError):
        return None


def _matches_fields(decoded, payload):
    canonical = decoded.SerializeToString()
    if canonical == payload:
        return True
    try:
        actual = list(scalar_fields(payload))
        received = dict(actual)
        expected = dict(scalar_fields(canonical))
        if len(received) != len(actual) or received.keys() != expected.keys():
            return False
        for field, value in decoded.ListFields():
            tag = field.number
            if received[tag] != expected[tag]:
                if field.message_type is None or field.is_repeated or not _matches_fields(value, received[tag]):
                    return False
        return True
    except (IndexError, TypeError, ValueError):
        return False


def single_values(number, payload, *, decoded=None, nested=False):
    """Read requests that allow at most one value per field, in any order.

    Args:
        number: Client command, used when the caller supplied only bytes.
        payload: Original request for checking duplicate or narrowed values.
        decoded: Model from the dispatcher, when available.
        nested: Allow embedded messages with one value per child field.

    Returns:
        Present values keyed by tag, or None for a lossy or ambiguous input.
    """
    if decoded is None:
        decoded = request(number, payload)
    if decoded is None or not _known_fields(decoded):
        return None
    values = {}
    for field, value in decoded.ListFields():
        if field.message_type is not None and (not nested or field.is_repeated):
            return None
        if field.is_repeated:
            if len(value) != 1:
                return None
            value = value[0]
        if field.type == field.TYPE_STRING and not isinstance(value, str):
            return None
        values[field.number] = value
    return values if _matches_fields(decoded, payload) else None


def exact_arguments(message, payload, *values):
    """Match commands requiring an exact ordered list of scalar wire arguments."""
    fields = message.ListFields()
    return (
        len(fields) == len(values)
        and all(f.number == i and value == values[i - 1] for i, (f, value) in enumerate(fields, 1))
        and not UnknownFieldSet(message)
        and message.SerializeToString() == payload
    )


def first_argument(message):
    """Read the explicitly supplied first field, regardless of descriptor spelling."""
    fields = message.ListFields()
    return fields[0][1] if fields and fields[0][0].number == 1 else None


def response(number, message):
    """Serialize a server model only when its class agrees with the frame opcode."""
    if type(message) is not command_type(number) or not message.DESCRIPTOR.name.startswith("GC_"):
        raise ValueError(f"Wrong response type for command {number}")
    return message.SerializeToString()
