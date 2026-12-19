"""Independent field fixtures for byte comparisons and malformed Protobuf payloads."""

import struct


def varint(number):
    buffer = bytearray()
    while number >= 128:
        buffer.append((number & 127) | 128)
        number >>= 7
    buffer.append(number)
    return bytes(buffer)


def read_varint(payload, offset):
    result = 0
    for shift in range(0, 70, 7):
        byte = payload[offset]
        offset += 1
        result |= (byte & 127) << shift
        if byte < 128 and result < 2**64:
            return result, offset
    raise ValueError("Invalid varint")


def scalar_fields(payload, *, wire_types=None):
    offset = 0
    while offset < len(payload):
        key, offset = read_varint(payload, offset)
        field, wire = divmod(key, 8)
        if not field:
            raise ValueError("Invalid field number")
        if wire_types is not None and wire_types.get(field) != wire:
            raise ValueError("Unexpected field or wire type")
        if wire == 0:
            value, offset = read_varint(payload, offset)
        elif wire in (1, 2, 5):
            if wire == 2:
                size, offset = read_varint(payload, offset)
            else:
                size = 8 if wire == 1 else 4
            end = offset + size
            if end > len(payload):
                raise ValueError("Invalid field length")
            value, offset = payload[offset:end], end
        else:
            raise ValueError("Unsupported field encoding")
        yield field, value


def integer(field, value):
    return varint(field << 3) + varint(value & (2**64 - 1))


def blob(field, data):
    return varint((field << 3) | 2) + varint(len(data)) + data


def real(field, value):
    return varint((field << 3) | 5) + struct.pack("<f", value)
