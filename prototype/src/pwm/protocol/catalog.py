"""Standard Protobuf codec for every numeric Global command, independent of framing."""

from collections import Counter
from importlib.resources import files
from operator import itemgetter
from types import MappingProxyType

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError
from google.protobuf.unknown_fields import UnknownFieldSet

from pwm.protocol.integrity import field_occurrences


def _catalog():
    """Load the packaged descriptors into a dedicated Protobuf pool.

    Returns:
        Read-only mapping from client and server opcodes to message descriptors.
    """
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
    """Check all populated message levels for unrecognized fields.

    Args:
        message: Parsed Protobuf model for the command.

    Returns:
        True if the model and each embedded model use only known fields.
    """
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
        if not message.IsInitialized():
            return None
        return message if not strict or _known_fields(message) else None
    except (DecodeError, UnicodeError, ValueError):
        return None


def _matches_fields(decoded, payload, *, last_scalar_wins=False):
    """Check that parsing preserved field occurrences, values and repeated order.

    Args:
        decoded: Model supplied by the dispatcher.
        payload: Unmasked Protobuf payload.
        last_scalar_wins: Compare the last occurrence in a scalar-only query.

    Returns:
        Whether the original and canonical bytes agree after ordering distinct field tags.
    """
    canonical = decoded.SerializeToString()
    if canonical == payload:
        return True
    try:
        actual = field_occurrences(payload)
        if last_scalar_wins:
            actual = {item[0]: item for item in actual}.values()
        actual = sorted(actual, key=itemgetter(0))
        expected = sorted(field_occurrences(canonical), key=itemgetter(0))
        if len(actual) != len(expected):
            return False
        occurrences = Counter()
        for (tag, wire, received), (number, kind, value) in zip(actual, expected, strict=True):
            if tag != number or wire != kind:
                return False
            if received != value:
                field = decoded.DESCRIPTOR.fields_by_number[tag]
                if field.message_type is None:
                    return False
                child = getattr(decoded, field.name)
                if field.is_repeated:
                    child = child[occurrences[tag]]
                if not _matches_fields(child, received):
                    return False
            occurrences[tag] += 1
        return True
    except (IndexError, TypeError, ValueError):
        return False


def single_values(number, payload, *, decoded=None, nested=False):
    """Read one value per supplied field, including single-element repeated fields."""
    values = field_values(number, payload, decoded=decoded, nested=nested)
    if values is None:
        return None
    for tag, value in values.items():
        if isinstance(value, tuple):
            if len(value) != 1:
                return None
            values[tag] = value[0]
    return values


def unsigned_arguments(number, payload, count, *, decoded=None):
    """Read exactly the first count scalar arguments and reject negative quantities."""
    values = single_values(number, payload, decoded=decoded)
    if values is None or values.keys() != set(range(1, count + 1)):
        return None
    if not all(isinstance(value, int) and value >= 0 for value in values.values()):
        return None
    return tuple(values[tag] for tag in range(1, count + 1))


def field_values(number, payload, *, decoded=None, nested=False, last_scalar_wins=False):
    """Read ordered tuples for repeated arguments and preserve scalar presence.

    Args:
        number: Client command, used when the caller supplied only bytes.
        payload: Original request for checking duplicate or narrowed values.
        decoded: Model from the dispatcher, when available.
        nested: Allow embedded messages with one value per child field.
        last_scalar_wins: Use Protobuf's final value for duplicate scalar selectors
            in read-only queries. Reject repeated and embedded fields in this mode.

    Returns:
        Present values keyed by tag, or None for a lossy or ambiguous input.
    """
    if decoded is None:
        decoded = request(number, payload)
    if decoded is None or not _known_fields(decoded):
        return None
    values = {}
    for field, value in decoded.ListFields():
        if last_scalar_wins and (field.is_repeated or field.message_type is not None):
            return None
        if field.message_type is not None and not nested:
            return None
        if field.type == field.TYPE_STRING and not all(
            isinstance(item, str) for item in (value if field.is_repeated else (value,))
        ):
            return None
        values[field.number] = tuple(value) if field.is_repeated else value
    return values if _matches_fields(decoded, payload, last_scalar_wins=last_scalar_wins) else None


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


def only_argument(decoded, payload):
    """Read a canonical, explicitly supplied field 1 with no other arguments."""
    value = first_argument(decoded)
    return value if value is not None and exact_arguments(decoded, payload, value) else None


def response(number, message):
    """Serialize a server model only when its class agrees with the frame opcode."""
    if type(message) is not command_type(number) or not message.DESCRIPTOR.name.startswith("GC_"):
        raise ValueError(f"Wrong response type for command {number}")
    return message.SerializeToString()
