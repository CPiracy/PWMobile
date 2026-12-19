"""Packet framing and scalar fields for the Global 1.799.0 lab client."""

import socket
import struct
import zlib
from contextlib import suppress

HEADER = struct.Struct("!IH")
GAME_CONFIG = 12035
SESSION = 10001
LOGIN = 10002
LOGIN_RESULT = 10003
CREATE_ROLE = 10004
CREATE_ROLE_RESULT = 10005
MAX_FRAME = 256 * 1024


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


def read_frame(stream, *, include_sequence=False):
    header = stream.read(HEADER.size)
    if not header:
        return None
    length, message = HEADER.unpack(header)
    if not 14 <= length <= MAX_FRAME:
        raise ValueError("Invalid frame length")
    data = stream.read(length - HEADER.size)
    if len(data) != length - HEADER.size:
        raise ValueError("Incomplete frame")
    body = data[8:]
    if zlib.crc32(body) != int.from_bytes(data[4:8], "big"):
        raise ValueError("Invalid frame checksum")
    if include_sequence:
        return message, body, int.from_bytes(data[:4], "big")
    return message, body


def send_frame(connection, message, body):
    connection.sendall(HEADER.pack(HEADER.size + len(body), message) + body)


def close_game_socket(connection):
    """Close the TCP handle even while a buffered reader is using the socket."""
    with suppress(OSError):
        connection.shutdown(socket.SHUT_RDWR)
    with suppress(OSError):
        socket.close(connection.detach())


def xor_with_mask(body, mask):
    return bytes(byte ^ mask[index % len(mask)] for index, byte in enumerate(body))


def is_crypto_packet(message):
    """Mirror the client's NetworkLogic.IsCryptoPacket XOR exceptions.

    The Global 1.799.0 client (libil2cpp RVA 0x4DC9E3C) exchanges heartbeat,
    handshake and role-management opcodes without XOR in both directions and
    masks every other opcode. The 1007/1008 window reproduces the client's
    carry-based range check (`(id - 1009) + 3`, branch on carry and not zero)
    exactly, so the classification matches the APK for every 16-bit opcode.

    Args:
        message: Wire opcode from the frame header.

    Returns:
        True when the frame body must be XOR-masked.
    """
    mid = message & 0xFFFF
    if mid <= 1005:
        return not (1000 <= mid <= 1005 or mid in (1, 2))
    if mid in (10001, 10002, 10003):
        return False
    total = ((mid - 1009) & 0xFFFFFFFF) + 3
    return not (total > 0xFFFFFFFF and total & 0xFFFFFFFF != 0)


def transform(body, nonce):
    return xor_with_mask(body, str(nonce).encode("ascii"))


def load_send_mask(path):
    mask = path.read_bytes()
    if not 1 <= len(mask) <= 256:
        raise ValueError("Invalid byte length of the client's receive mask")
    return mask


def creation_result(role, fields, appearance=()):
    """Adapt the lab reader's unsigned varints to the shared creation response."""
    from pwm.protocol.roles import created_role

    traits = {tag: value - 2**64 if value >= 2**63 else value for tag, value in fields.items() if 2 <= tag <= 6}
    return created_role(role, traits, appearance)
