"""Wire-level regression for masked role creation on Global 1.799.0.

The client masks CG_CREATE_ROLE (10004) with the session nonce and reads
GC_CREATE_ROLE_RESULT (10005) under the fixed receive mask
(NetworkLogic.IsCryptoPacket, libil2cpp RVA 0x4DC9E3C). These tests read raw
frames from the socket so the masking contract is checked on the wire itself,
not through the test double's unmasking.
"""

import struct
import zlib
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from loopback_client import SERVER_MASK, SPAWN, LoopbackCase
from protocol.examples import example_body
from test_local_world import TEST_KEY, request

from pwm.api.local_world import LocalWorldServer
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.protocol.global_wire import HEADER, xor_with_mask


class RoleCreationWireTest(LoopbackCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = self.directory / "game.sqlite3"

    @contextmanager
    def serve(self):
        """Run the local HTTPS and game listeners on one empty world."""
        with LocalWorldServer(self.database, port=0, accounts={"local": TEST_KEY}) as web:
            with GlobalGameServer(web, 0, Scene(11, SPAWN), send_mask=SERVER_MASK) as game:
                web.game = game
                workers = [Thread(target=server.serve_forever) for server in (web, game)]
                for worker in workers:
                    worker.start()
                try:
                    yield web, game
                finally:
                    for server, worker in zip((web, game), workers):
                        server.shutdown()
                        worker.join()

    def ticket(self, web):
        """Issue one game ticket for the empty local account."""
        status, session = request(web.server_port, "POST", "/session", TEST_KEY)
        self.assertEqual(status, 201)
        status, ticket = request(web.server_port, "POST", "/game/tickets", session["token"], {})
        self.assertEqual(status, 201)
        return ticket["ticket"]

    def raw_body(self, client, message):
        """Read one frame body straight from the socket without unmasking.

        Args:
            client: Connected loopback test client.
            message: Expected packet ID.

        Returns:
            The untouched wire payload of the expected packet.
        """
        while True:
            header = client.stream.read(HEADER.size)
            self.assertEqual(len(header), HEADER.size)
            size, number = HEADER.unpack(header)
            body = client.stream.read(size - HEADER.size)
            self.assertEqual(len(body), size - HEADER.size)
            if number == message:
                return body

    def send_plaintext(self, client, message, body):
        """Send a frame without the session mask the client actually applies.

        Args:
            client: Connected loopback test client.
            message: Command number.
            body: Protobuf bytes sent verbatim.
        """
        counter = struct.pack("!II", client.sequence, zlib.crc32(body))
        client.sequence += 1
        client.socket.sendall(HEADER.pack(HEADER.size + len(counter) + len(body), message) + counter + body)

    def assert_scene_entry(self, client, role):
        """Check the configuration and scene packets following creation."""
        self.assertEqual(self.take(client, 12035), {587: 0})
        scene = self.take(client, 10954)
        self.assertEqual((scene[1], scene[5]), (11, role))

    def test_creation_is_nonce_masked_and_result_uses_the_receive_mask(self):
        with self.serve() as (web, game):
            with self.connect(game, self.ticket(web)) as client:
                self.take(client, 10003)
                client.send(10004, example_body(10004, "appearance"))
                raw = self.raw_body(client, 10005)
                self.assertEqual(raw, xor_with_mask(example_body(10005, "created"), SERVER_MASK))
                self.assertNotEqual(raw, example_body(10005, "created"))
                self.assert_scene_entry(client, 1)

    def test_plaintext_creation_request_is_rejected_and_correctable(self):
        with self.serve() as (web, game):
            with self.connect(game, self.ticket(web)) as client:
                self.take(client, 10003)
                self.send_plaintext(client, 10004, example_body(10004, "appearance"))
                self.assertEqual(self.take(client, 10005), {1: 1})
                client.send(10004, example_body(10004, "appearance"))
                self.assertEqual(self.take_body(client, 10005), example_body(10005, "created"))
                self.assert_scene_entry(client, 1)
