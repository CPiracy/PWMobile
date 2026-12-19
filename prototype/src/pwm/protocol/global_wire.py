"""Packet framing for the Global 1.799.0 lab client."""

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
