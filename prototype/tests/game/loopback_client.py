"""Exercise the local game listener without any external profile or client files."""

import socket
import struct
import unittest
import zlib
from contextlib import contextmanager
from time import monotonic

from protocol.fixture_fields import scalar_fields, varint

from pwm.protocol.global_wire import HEADER, is_crypto_packet, transform, xor_with_mask

SPAWN = (206.42, 323.463, 201.0)
SERVER_MASK = b"separate-server-packet-mask-for-tests"


def pending_packets(client, expected):
    """Wait for a test reply across heartbeats with one ten-second budget.

    Args:
        client: Connected loopback client.
        expected: Response name or command number for diagnostics.

    Yields:
        Application packets received before the deadline.

    Raises:
        TimeoutError: The response missed the deadline.
        AssertionError: The server disconnected during the wait.
    """
    remaining = 10
    deadline = monotonic() + remaining
    timeout = client.socket.gettimeout()
    while True:
        try:
            client.socket.settimeout(remaining)
            packet = client.receive()
        except TimeoutError as error:
            raise TimeoutError(f"Timed out waiting for {expected}") from error
        finally:
            client.socket.settimeout(timeout)
        if packet is None:
            raise AssertionError(f"Disconnected while waiting for {expected}")
        opcode, payload = packet
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Timed out waiting for {expected}, last command {opcode}")
        if opcode == 1:
            client.send(2)
        else:
            yield opcode, payload


def integer(field, value):
    """Encode the integer field in the independent test payload.

    Args:
        field: Positive Protobuf tag.
        value: Integer value in the fixture.

    Returns:
        Varint key and value as bytes.
    """
    return varint(field << 3) + varint(value)


def text(field, value):
    """Encode one UTF-8 test field.

    Args:
        field: Positive Protobuf tag.
        value: Unencoded text.

    Returns:
        Key, byte count and encoded text.
    """
    data = value.encode("utf-8")
    return varint(field << 3 | 2) + varint(len(data)) + data


def position(values, start=1):
    """Encode the consecutive coordinates of a test position.

    Args:
        values: Coordinates in client axis order.
        start: Tag of the first coordinate.

    Returns:
        Concatenated single-precision fields.
    """
    return b"".join(bytes(((field << 3) | 5,)) + struct.pack("<f", value) for field, value in enumerate(values, start))


class Client:
    """Read the scene challenge and exchange test frames on one loopback socket."""

    def __init__(self, socket, stream, *, send_mask=SERVER_MASK):
        """Read the challenge preceding sign-in and reset the sequence counter.

        Args:
            socket: Test connection for writes.
            stream: Binary stream for reads on the same connection.
            send_mask: Configured server response mask.

        Raises:
            AssertionError: The first packet is not the challenge.
        """
        self.socket = socket
        self.stream = stream
        self.send_mask = send_mask
        self.sequence = 0
        message, body = self.receive()
        if message != 10001:
            raise AssertionError(message)
        self.nonce = dict(scalar_fields(body))[1]

    def send(self, message, body=b""):
        """Send a client packet with its sequence number and checksum.

        Args:
            message: Command number.
            body: Protobuf bytes before the session transformation.
        """
        if is_crypto_packet(message):
            body = transform(body, self.nonce)
        counter = struct.pack("!II", self.sequence, zlib.crc32(body))
        self.sequence += 1
        self.socket.sendall(HEADER.pack(HEADER.size + len(counter) + len(body), message) + counter + body)

    def press_flight_button(self, xyz, *, finish_fly_mis, selected_aircraft):
        """Send the documented takeoff packet when the synthetic HUD is ready.

        The inputs stand in for the decoded state of two independent HUD
        messages. The test begins after their respective payloads are decoded.

        Args:
            xyz: Ground coordinates of the role.
            finish_fly_mis: Whether the synthetic HUD marks flight training complete.
            selected_aircraft: Selected synthetic aircraft ID, or None before selection.
        """
        if finish_fly_mis and selected_aircraft is not None:
            self.send(10285, position(xyz) + integer(4, selected_aircraft))

    def receive(self):
        """Read one unmasked packet from the test listener.

        Returns:
            Command and payload, or None on orderly shutdown.

        Raises:
            EOFError: The stream ends within the header or body.
            ValueError: The declared size cannot include the header.
        """
        header = self.stream.read(HEADER.size)
        if not header:
            return None
        if len(header) != HEADER.size:
            raise EOFError("Incomplete game response header")
        size, message = HEADER.unpack(header)
        if size < HEADER.size:
            raise ValueError("Invalid game response size")
        body = self.stream.read(size - HEADER.size)
        if len(body) != size - HEADER.size:
            raise EOFError("Incomplete game response body")
        if is_crypto_packet(message):
            body = xor_with_mask(body, self.send_mask)
        return message, body

    def receive_before_disconnect(self):
        """Skip pending heartbeats when checking an expected disconnect.

        The server may already have closed the socket, so queued heartbeats
        need no response in this check.

        Returns:
            The first application packet, or None if the server has closed the socket.
        """
        packet = self.receive()
        while packet is not None and packet[0] == 1:
            packet = self.receive()
        return packet


class LoopbackCase(unittest.TestCase):
    """Provide ticket admission and packet assertions for gameplay and wheel tests."""

    @contextmanager
    def connect(self, game, ticket, *, send_mask=SERVER_MASK):
        """Open the game socket and submit an issued ticket for admission.

        Args:
            game: Local TCP listener.
            ticket: Test ticket obtained from the matching local HTTPS or HTTP listener.
            send_mask: Response mask of the isolated game listener.

        Yields:
            Test peer positioned just before the login result.
        """
        with socket.create_connection(("127.0.0.1", game.server_address[1]), timeout=3) as connection:
            with connection.makefile("rb") as stream:
                client = Client(connection, stream, send_mask=send_mask)
                client.send(10002, text(6, ticket))
                yield client

    def take_body(self, client, message):
        """Read the expected body among heartbeats and known inactive snapshots.

        Args:
            client: Connected TCP test client.
            message: Expected packet ID.

        Returns:
            The protobuf payload bytes.
        """
        packet = client.receive()
        while packet is not None and packet[0] != message:
            if packet[0] == 1:
                client.send(2)
            elif packet[0] == 10716 and tuple(field for field, _ in scalar_fields(packet[1])) == (1, 21, 32):
                pass
            elif packet not in ((10615, b""), (12261, b""), (10756, integer(1, 0) + integer(2, 0))):
                break
            packet = client.receive()
        self.assertIsNotNone(packet)
        actual, body = packet
        self.assertEqual(actual, message)
        return body

    def take(self, client, message, *, repeated=False):
        """Decode the expected packet into a mapping or ordered list of fields.

        Args:
            client: Connected TCP test client.
            message: Expected packet ID.
            repeated: Keep field order and duplicate tags in a list.

        Returns:
            The decoded fields in the requested representation.
        """
        fields = scalar_fields(self.take_body(client, message))
        return list(fields) if repeated else dict(fields)


def assert_game_config(case, client, config=None):
    """Check configuration fields, including the Daily Packs level threshold and default Timed Offer gate.

    Args:
        case: Test case supplying the packet reader and strict equality check.
        client: Connected TCP test client.
        config: Expected fields, optionally overriding the default offer visibility.
    """
    expected = {690: 0, 1597: 2147483647} | ({587: 0} if config is None else config)
    case.assertEqual(case.take(client, 12035), expected)
