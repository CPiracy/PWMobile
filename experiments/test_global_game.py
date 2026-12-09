from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager, nullcontext, redirect_stdout
from functools import partial
from io import StringIO
import json
from pathlib import Path
import socket
import sqlite3
import struct
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread, current_thread
from time import monotonic, time
import unittest
from unittest.mock import Mock, call, patch
import zlib

import local_friends
import local_party
from global_game import GameHandler, GlobalGameServer, Scene, SceneNpc, load_scene
from global_mount_skins import MountSkin, collect_mount_skin, create_mount_skin_schema, load_mount_skins, mark_owned_mount
from global_wire import HEADER, scalar_fields, send_frame, transform, varint, xor_with_mask
from local_world import LocalWorldServer
from test_local_world import TEST_KEY, request


OTHER_KEY = "second-account-test-key-for-native-protocol"
SPAWN = (206.42, 323.463, 201.0)
ACCOUNTS = {"local": TEST_KEY, "second": OTHER_KEY}
SERVER_MASK = b"separate-server-packet-mask-for-tests"
GLOBAL_17990_PAYLOADS = json.loads(
    (Path(__file__).parent / "protocol/global_17990_payloads.json").read_text(encoding="utf-8")
)
LAB_STARTING_STATS = {
    "1:0": {"max_hp": 49, "max_mp": 61, "strength": 7, "dexterity": 9, "vitality": 8, "magic": 6},
}
EARLY_CONQUEST_PROGRESSION = json.loads(
    (Path(__file__).parent / "progression_profiles/global-17990-jd-conquest-early.json").read_text(encoding="utf-8")
)
EARLY_CONQUEST_STARTING_STATS = LAB_STARTING_STATS | {
    f"{profession}:0": dict(LAB_STARTING_STATS["1:0"], hp=328, max_hp=342, max_mp=328)
    for profession in (4, 9)
}
HEALING_BAG = {"slots": 2, "items": {"6000": {
    "max_stack": 5, "bound": True, "restore_hp": 1000, "cooldown_id": 7, "cooldown_ms": 90000,
}}}
LAB_QUEST = {
    "scene_class": 41,
    "mission_id": 701,
    "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 1},
    "action": {"position": [3, 0, 0], "radius": 0.5},
    "experience": 7,
}


def protocol_body(opcode, case):
    """Return a recorded payload for a local Global 17990 exchange.

    Args:
        opcode: Numeric opcode for the selected message.
        case: Name of the scenario within that opcode's fixtures.

    Returns:
        The protobuf payload bytes without transport framing.
    """
    chunks = GLOBAL_17990_PAYLOADS[str(opcode)]["cases"][case]["body_hex"]
    return bytes.fromhex(" ".join(chunks))


def integer(field, value):
    return varint(field << 3) + varint(value)


def text(field, value):
    data = value.encode("utf-8")
    return varint(field << 3 | 2) + varint(len(data)) + data


def position(values, start=1):
    return b"".join(bytes(((field << 3) | 5,)) + struct.pack("<f", value)
                    for field, value in enumerate(values, start))


class Client:
    def __init__(self, socket, stream):
        self.socket = socket
        self.stream = stream
        self.sequence = 0
        message, body = self.receive()
        if message != 10001:
            raise AssertionError(message)
        self.nonce = dict(scalar_fields(body))[1]

    def send(self, message, body=b""):
        if message not in (1, 2, 10002):
            body = transform(body, self.nonce)
        counter = struct.pack("!II", self.sequence, zlib.crc32(body))
        self.sequence += 1
        self.socket.sendall(HEADER.pack(HEADER.size + len(counter) + len(body), message) + counter + body)

    def receive(self):
        header = self.stream.read(HEADER.size)
        if not header:
            return None
        size, message = HEADER.unpack(header)
        body = self.stream.read(size - HEADER.size)
        if message not in (1, 2, 10001, 10003):
            body = xor_with_mask(body, SERVER_MASK)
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


class GlobalGameTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = self.directory / "game.sqlite3"

    @contextmanager
    def serve(self, scene=None, *, extra_scenes=(), progression=None, quest=None, starting_stats=None,
              world_chat_cooldown=None, bag=None, shop=None, level_gate=None, combat=None,
              mail=None, market=None, mall=None, exchange=None, token_shop=None, craft=None, activeness=None,
              auction=None, vouchers=None,
              game_factory=GlobalGameServer, accounts=ACCOUNTS):
        with LocalWorldServer(self.database, port=0, accounts=accounts) as web:
            with game_factory(web, 0, scene or Scene(11, SPAWN), send_mask=SERVER_MASK,
                              extra_scenes=extra_scenes, progression=progression, quest=quest,
                              starting_stats=starting_stats, world_chat_cooldown=world_chat_cooldown,
                              bag=bag, **({"shop": shop} if shop is not None else {}),
                              **({"level_gate": level_gate} if level_gate is not None else {}),
                              **({"combat": combat} if combat is not None else {}),
                              **({"mail": mail} if mail is not None else {}),
                              **({"market": market} if market is not None else {}),
                              **({"auction": auction} if auction is not None else {}),
                              **({"mall": mall} if mall is not None else {}),
                              **({"vouchers": vouchers} if vouchers is not None else {}),
                              **({"exchange": exchange} if exchange is not None else {}),
                              **({"token_shop": token_shop} if token_shop is not None else {}),
                              **({"craft": craft} if craft is not None else {}),

                              **({"activeness": activeness} if activeness is not None else {})) as game:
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

    def ticket(self, web, key):
        status, session = request(web.server_port, "POST", "/session", key)
        self.assertEqual(status, 201)
        status, ticket = request(web.server_port, "POST", "/game/tickets", session["token"], {})
        self.assertEqual(status, 201)
        return session["token"], ticket["ticket"]

    @contextmanager
    def connect(self, game, ticket):
        with socket.create_connection(("127.0.0.1", game.server_address[1]), timeout=3) as connection:
            with connection.makefile("rb") as stream:
                client = Client(connection, stream)
                client.send(10002, text(6, ticket))
                yield client

    def take_body(self, client, message):
        """Read the expected body among heartbeats and empty friend snapshots.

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
            elif packet != (10615, b""):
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

    def flush_commands(self, client):
        client.send(1)
        self.assertEqual(self.take(client, 2), {})

    def take_team_and_scene_update(self, client, scene_message, peer_id):
        """Check the peer's appearance or departure and return the new roster.

        The game queues scene visibility and party presence separately, so
        their packets can arrive in either order.

        Args:
            client: The party member who remains in the scene.
            scene_message: Packet ID for the peer joining or leaving the scene.
            peer_id: Expected identity of the peer in the scene update.

        Returns:
            Decoded fields of the team roster.
        """
        updates = {}
        while len(updates) < 2:
            try:
                packet = client.receive()
            except TimeoutError:
                self.fail(f"Missing party presence update, received {sorted(updates)}")
            self.assertIsNotNone(packet)
            message, body = packet
            if message == 1:
                client.send(2)
                continue
            self.assertIn(message, {scene_message, 11665} - updates.keys())
            updates[message] = list(scalar_fields(body))
        peer_field = 1 if scene_message == 10528 else 4
        self.assertEqual(dict(updates[scene_message])[peer_field], peer_id)
        return updates[11665]

    def create(self, client, name, *, profession=1):
        """Create a role with known appearance and return its assigned GUID.

        Args:
            client: Authenticated game client.
            name: Name to request for the role.
            profession: Profession identifier to send.

        Returns:
            The GUID from the successful creation response.
        """
        client.send(10004, text(1, name) + integer(2, 0) + integer(3, profession)
                    + integer(4, 17) + integer(5, 23) + integer(6, 31)
                    + integer(7, 42) + integer(7, 131))
        result = self.take(client, 10005, repeated=True)
        fields = dict(result)
        self.assertEqual(fields[1], 0)
        self.assertEqual([value for tag, value in result if tag == 10], [42, 131])
        return fields[5]

    def read_scene(self, client, role, level=1, *, class_id=11, include_config=True, config=None,
                   weapon_visual=None, title_id=None):
        if include_config:
            self.assertEqual(self.take(client, 12035), {587: 0} if config is None else config)
        scene = self.take(client, 10954)
        self.assertEqual((scene[1], scene[5]), (class_id, role))
        player = self.take(client, 12507)
        self.assertEqual((player[3], player[4]), (class_id, role))
        self.assertEqual(dict(scalar_fields(player[1]))[11], level)
        self.assertEqual((player.get(29), player.get(44)), (17, 131))
        if weapon_visual is not None:
            self.assertEqual(player[12], weapon_visual)
        if title_id is not None:
            self.assertEqual(player.get(8), title_id)
        self.assertEqual([player.get(field) for field in (21, 45, 46)], [2**64 - 1] * 3)
        return tuple(struct.unpack("<f", scene[field])[0] for field in (6, 7, 8))

    def test_homestead_map_exposes_an_empty_channel_after_scene_ack_and_relogin(self):
        factory = partial(GlobalGameServer, homestead_map=True)
        for reconnect in (False, True):
            with self.serve(game_factory=factory) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11795)
                    self.flush_commands(client)
                    if reconnect:
                        client.send(11271, integer(1, role))
                        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                    else:
                        role = self.create(client, "HomesteadExplorer")
                    self.assertEqual(self.take(client, 12035), {587: 0, 824: 1, 825: 79})
                    self.assertEqual(self.take(client, 12640), {1: 0})
                    self.read_scene(client, role, include_config=False)
                    client.send(11795)
                    self.flush_commands(client)

                    client.send(10276, integer(1, 1))
                    client.send(11795)
                    self.assertEqual(self.take(client, 12766, repeated=True), [(1, 0)] * 12)
                    for region in (0, 11):
                        client.send(11162, integer(1, region))
                        self.assertEqual(self.take(client, 11847), {
                            1: region, 2: 0, 3: b"", 4: 0, 5: 0, 6: b"",
                        })
                        client.send(10051, integer(2, 0) + integer(1, region))
                        self.assertEqual(self.take(client, 11251), {1: region, 2: 0, 6: 2**64 - 1})

                    for message, invalid in ((11795, b"\x08"), (11162, b"\x08"), (11162, integer(1, 12)),
                                             (11162, integer(1, 2) * 2),
                                             (10051, integer(1, 0)),
                                             (10051, integer(1, 0) + integer(2, 1))):
                        client.send(message, invalid)
                    self.flush_commands(client)

    def test_scene_players_appear_after_both_acknowledge_and_leave_on_transfer_or_disconnect(self):
        profiles = {"1:0": 2, "4:0": 8}
        scene = Scene(11, SPAWN, instance=1, player_data_ids=profiles)
        isolated = Scene(11, SPAWN, instance=2, player_data_ids=profiles)
        destination = Scene(12, (218, 353, 265), instance=3, player_data_ids=profiles)
        factory = partial(GlobalGameServer, scene_players=True)

        def spawned(client, role, name, profession, data_id, at):
            fields = self.take(client, 12507)
            self.assertEqual((fields[2], fields[3], fields[4], fields[5], fields[43]), (1, 11, role, profession, 9999))
            values = dict(scalar_fields(fields[1]))
            self.assertEqual((values[1], values[2], values[7]), (role, data_id, name.encode()))
            self.assertEqual(b"".join(values[tag] for tag in (3, 4, 5)), struct.pack("<fff", *at))

        with self.serve(scene, extra_scenes=(destination,), game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as first:
                self.take(first, 10003)
                first_role = self.create(first, "FirstNearby")
                self.read_scene(first, first_role)
                first.send(10276, integer(1, 1))
                first_position = (207.0, 324.0, 202.0)
                first.send(13032, position(first_position))
                self.flush_commands(first)

                _, ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, ticket) as second:
                    self.take(second, 10003)
                    second_role = self.create(second, "SecondNearby", profession=4)
                    self.read_scene(second, second_role)
                    self.flush_commands(first)
                    self.flush_commands(second)
                    second.send(10276, integer(1, 1))
                    spawned(first, second_role, "SecondNearby", 4, 8, SPAWN)
                    spawned(second, first_role, "FirstNearby", 1, 2, first_position)
                    second.send(10276, integer(1, 1))
                    self.flush_commands(first)
                    self.flush_commands(second)

                    self.assertTrue(game.transfer_role("second", second_role, destination.class_id))
                    self.assertEqual(self.take(first, 10528), {1: second_role})
                    self.assertEqual(self.take(second, 10528), {1: first_role})
                    self.read_scene(second, second_role, class_id=12, include_config=False)
                    second.send(10276, integer(1, 1))
                    self.flush_commands(second)
                    self.flush_commands(first)

                    account = web.account_for_session("second")
                    with account.lock:
                        handler = game.active_handler(account, second_role)
                        handler.enter_scene(game.role(account.id, second_role), destination=isolated)
                    self.assertEqual(self.take(second, 10954)[2], isolated.instance)
                    self.assertEqual(self.take(second, 12507)[2], isolated.instance)
                    second.send(10276, integer(1, 1))
                    self.flush_commands(second)
                    self.flush_commands(first)

                    with account.lock:
                        handler.enter_scene(game.role(account.id, second_role), destination=scene)
                    self.read_scene(second, second_role, include_config=False)
                    second.send(10276, integer(1, 1))
                    spawned(first, second_role, "SecondNearby", 4, 8, SPAWN)
                    spawned(second, first_role, "FirstNearby", 1, 2, first_position)
                self.assertEqual(self.take(first, 10528), {1: second_role})
                _, ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, ticket) as second:
                    self.take(second, 10003)
                    second.send(11271, integer(1, second_role))
                    self.assertEqual(self.take(second, 12354), {1: 0, 2: second_role})
                    self.read_scene(second, second_role)
                    second.send(10276, integer(1, 1))
                    spawned(first, second_role, "SecondNearby", 4, 8, SPAWN)
                    spawned(second, first_role, "FirstNearby", 1, 2, first_position)

    def test_local_nearby_chat_requires_explicit_radius_and_scene_players(self):
        """Keep the authored endpoint disabled by default and reject invalid profiles."""
        with self.serve(game_factory=partial(GlobalGameServer, scene_players=True)) as (web, game):
            sender, _ = self.ticket(web, TEST_KEY)
            for method, body in (("GET", None), ("POST", {"text": "Disabled"})):
                result = request(web.server_port, method, "/world/chat/nearby", sender, body)
                self.assertEqual(result, (404, {"error": "unknown_route"}))
            for radius, scene_players in ((4, False), (0, True), (-1, True), (float("inf"), True),
                                          (float("nan"), True), (True, True)):
                with self.subTest(radius=radius, scene_players=scene_players):
                    with self.assertRaisesRegex(ValueError, "positive finite radius"):
                        GlobalGameServer(web, 0, game.scene, send_mask=SERVER_MASK, scene_players=scene_players,
                                         nearby_chat_radius=radius)

    def test_local_nearby_chat_uses_confirmed_tcp_roles_room_and_radius(self):
        """Deliver local text only within the configured room, distance and role lifetime."""
        scene = Scene(11, (200, 320, 200), instance=1)
        other_instance = Scene(11, scene.spawn, instance=2)
        other_class = Scene(12, scene.spawn, instance=1)
        route = "/world/chat/nearby"
        factory = partial(GlobalGameServer, scene_players=True, nearby_chat_radius=4)
        with self.serve(scene, game_factory=factory) as (web, game):
            sender, sender_ticket = self.ticket(web, TEST_KEY)
            reader, reader_ticket = self.ticket(web, OTHER_KEY)

            def chat(token, body=None):
                """Call the authored Nearby endpoint for a test session."""
                return request(web.server_port, "GET" if body is None else "POST", route, token, body)

            self.assertEqual(chat(""), (401, {"error": "session_required"}))
            with self.connect(game, sender_ticket) as first, self.connect(game, reader_ticket) as second:
                self.take(first, 10003)
                self.take(second, 10003)
                first_role = self.create(first, "NearbyWriter")
                second_role = self.create(second, "NearbyReader", profession=4)
                self.read_scene(first, first_role)
                self.read_scene(second, second_role)
                self.assertEqual(chat(sender, {"text": "Too early"}), (409, {"error": "scene_not_confirmed"}))
                first.send(10276, integer(1, 1))
                self.flush_commands(first)
                second.send(10276, integer(1, 1))
                self.assertEqual(self.take(second, 12507)[4], first_role)
                self.assertEqual(self.take(first, 12507)[4], second_role)
                self.flush_commands(second)

                def move_reader(point):
                    """Move the recipient through the authenticated TCP connection."""
                    second.send(13032, position(point))
                    self.flush_commands(second)
                    self.assertEqual(self.take(first, 11542)[1], second_role)

                def publish(message):
                    """Publish text and verify the server-selected author."""
                    delivery = {"author": {"id": first_role, "name": "NearbyWriter"}, "text": message}
                    self.assertEqual(chat(sender, {"text": message}), (201, {"message": delivery}))
                    return delivery

                empty = (200, {"messages": []})
                self.assertEqual(chat(sender, {"text": "Spoof", "role_id": second_role}),
                                 (400, {"error": "invalid_chat_request"}))
                self.assertEqual(chat(sender, {"text": "invalid\ntext"}),
                                 (400, {"error": "invalid_chat_text"}))
                move_reader((200, 325, 200))
                far = publish("On a different floor")
                self.assertEqual(chat(reader), empty)
                move_reader((204, 320, 200))
                within = publish("At the boundary")
                self.assertEqual(chat(reader), (200, {"messages": [within]}))
                self.assertEqual(chat(sender), (200, {"messages": [far, within]}))
                move_reader((205, 320, 200))
                self.assertEqual(chat(reader), empty)
                move_reader((203, 320, 200))
                account = web.account_for_session("second")
                for destination in (other_instance, other_class, scene):
                    with account.lock:
                        handler = game.active_handler(account, second_role)
                        handler.enter_scene(game.role(account.id, second_role), destination=destination)
                    if destination is other_instance:
                        self.assertEqual(self.take(first, 10528), {1: second_role})
                        self.assertEqual(self.take(second, 10528), {1: first_role})
                    self.read_scene(second, second_role, class_id=destination.class_id, include_config=False)
                    self.assertEqual(chat(reader), (409, {"error": "scene_not_confirmed"}))
                    second.send(10276, integer(1, 1))
                    if destination is scene:
                        self.assertEqual(self.take(second, 12507)[4], first_role)
                        self.assertEqual(self.take(first, 12507)[4], second_role)
                    self.flush_commands(second)
                    self.assertEqual(chat(reader), empty)
                    if destination is not scene:
                        with self.subTest(scene=destination.class_id, instance=destination.instance):
                            publish(f"Excluded from {destination.class_id}:{destination.instance}")
                            self.assertEqual(chat(reader), empty)

                after_return = publish("After returning")
                self.assertEqual(chat(reader), (200, {"messages": [after_return]}))
                first.send(11386, integer(1, 2))
                self.assertEqual(self.take(first, 12737), {1: 2})
                self.assertEqual(self.take(second, 10528), {1: first_role})
                self.assertEqual(chat(sender, {"text": "After exit"}), (409, {"error": "scene_not_confirmed"}))
                self.assertEqual(chat(reader), empty)

    def test_move_updates_visible_peer_in_the_same_instance_and_restores_position(self):
        scene = Scene(11, SPAWN, instance=1)
        isolated = Scene(11, SPAWN, instance=2)
        isolated_key = "isolated-account-key-for-movement-test"
        accounts = ACCOUNTS | {"isolated": isolated_key}
        factory = partial(GlobalGameServer, scene_players=True)
        points = ((207.0, 324.0, 202.0), (208.0, 324.5, 202.5))

        with self.serve(scene, game_factory=factory, accounts=accounts) as (web, game):
            _, runner_ticket = self.ticket(web, TEST_KEY)
            _, peer_ticket = self.ticket(web, OTHER_KEY)
            _, isolated_ticket = self.ticket(web, isolated_key)
            with (self.connect(game, runner_ticket) as runner, self.connect(game, peer_ticket) as peer,
                  self.connect(game, isolated_ticket) as outsider):
                self.take(outsider, 10003)
                outsider_role = self.create(outsider, "Remote")
                self.read_scene(outsider, outsider_role)
                outsider.send(10276, integer(1, 1))
                self.flush_commands(outsider)
                account = web.account_for_session("isolated")
                with account.lock:
                    handler = game.active_handler(account, outsider_role)
                    handler.enter_scene(game.role(account.id, outsider_role), destination=isolated)
                self.assertEqual(self.take(outsider, 10954)[2], isolated.instance)
                self.assertEqual(self.take(outsider, 12507)[2], isolated.instance)
                outsider.send(10276, integer(1, 1))
                self.flush_commands(outsider)

                self.take(runner, 10003)
                self.take(peer, 10003)
                runner_role = self.create(runner, "Runner")
                peer_role = self.create(peer, "Witness")
                self.read_scene(runner, runner_role)
                self.read_scene(peer, peer_role)
                runner.send(10276, integer(1, 1))
                self.flush_commands(runner)
                peer.send(10276, integer(1, 1))
                self.assertEqual(self.take(runner, 12507)[4], peer_role)
                spawn = self.take(peer, 12507)
                self.assertEqual((spawn[4], spawn.get(22)), (runner_role, 2**64 - 1))

                runner.send(13032, position((float("nan"), 324.0, 202.0)))
                self.flush_commands(runner)
                self.flush_commands(peer)
                for serial, point in enumerate(points, start=1):
                    runner.send(13032, position(point) + integer(4, int(serial == 1)) + integer(6, 9))
                    self.flush_commands(runner)
                    self.assertEqual(self.take(peer, 11542, repeated=True), [
                        (1, runner_role), (2, 1), (3, serial),
                        *((tag, struct.pack("<f", axis)) for tag, axis in enumerate(point, start=4)),
                    ])
                    self.flush_commands(peer)
                    self.flush_commands(outsider)
                for client in (runner, outsider):
                    client.socket.settimeout(0.2)
                    with self.assertRaises(TimeoutError):
                        client.receive()

        with self.serve(scene, game_factory=factory, accounts=accounts) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as runner:
                self.take(runner, 10003)
                runner.send(11271, integer(1, runner_role))
                self.assertEqual(self.take(runner, 12354), {1: 0, 2: runner_role})
                self.assertEqual(self.read_scene(runner, runner_role), points[-1])

    def test_move_keeps_saved_and_visible_position_if_position_write_is_ignored(self):
        """Publish only saved ground movement and restore the last saved position on reconnect."""
        from inspect_poles import PoleGrid

        start, saved, attempted = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25), (1.25, 2.5, 0.25)
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 0.0, 3, 1) + cell * 3)
        scene = Scene(11, start, ground=ground, require_ground_contact=True)
        factory = partial(GlobalGameServer, scene_players=True)

        def verify_move(client, role, point):
            self.assertEqual(self.take(client, 11542), {
                1: role, 2: 1, 3: 1,
                **{tag: struct.pack("<f", axis) for tag, axis in enumerate(point, 4)},
            })

        with self.serve(scene, game_factory=factory) as (web, game):
            _, runner_ticket = self.ticket(web, TEST_KEY)
            _, peer_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, runner_ticket) as runner, self.connect(game, peer_ticket) as peer:
                self.take(runner, 10003)
                self.take(peer, 10003)
                runner_role = self.create(runner, "GroundRunner")
                peer_role = self.create(peer, "GroundWitness")
                self.assertEqual(self.read_scene(runner, runner_role), start)
                self.read_scene(peer, peer_role)
                runner.send(10276, integer(1, 1))
                self.flush_commands(runner)
                peer.send(10276, integer(1, 1))
                self.assertEqual(self.take(runner, 12507)[4], peer_role)
                self.assertEqual(self.take(peer, 12507)[4], runner_role)

                runner.send(13032, position(saved))
                verify_move(peer, runner_role, saved)
                account = web.account_for_session("local")
                with account.lock:
                    handler = game.active_handler(account, runner_role)
                self.assertEqual(handler.position, saved)
                with closing(web.connect()) as database, database:
                    database.execute(f"""
                        CREATE TRIGGER skip_walk BEFORE UPDATE OF x ON global_roles
                        WHEN OLD.character_id = {runner_role}
                        BEGIN SELECT RAISE(IGNORE); END
                    """)

                runner.send(13032, position(attempted))
                message, body = peer.receive()
                row = game.role("local", runner_role)
                self.assertEqual((handler.position, tuple(row[axis] for axis in "xyz"), message),
                                 (saved, saved, 10528))
                self.assertEqual(dict(scalar_fields(body)), {1: runner_role})
                self.assertIsNone(runner.receive())
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER skip_walk")

                _, renewed_ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, renewed_ticket) as resumed:
                    self.take(resumed, 10003)
                    resumed.send(11271, integer(1, runner_role))
                    self.take(resumed, 12354)
                    self.assertEqual(self.read_scene(resumed, runner_role), saved)
                    resumed.send(10276, integer(1, 1))
                    self.assertEqual(self.take(resumed, 12507)[4], peer_role)
                    spawned = dict(scalar_fields(self.take(peer, 12507)[1]))
                    self.assertEqual(spawned[1], runner_role)
                    self.assertEqual(b"".join(spawned[tag] for tag in (3, 4, 5)), struct.pack("<fff", *saved))
                    resumed.send(13032, position(attempted))
                    verify_move(peer, runner_role, attempted)
                    row = game.role("local", runner_role)
                    self.assertEqual(tuple(row[axis] for axis in "xyz"), attempted)

    def test_move_corrects_the_client_and_allows_retry_if_sqlite_is_busy(self):
        """Correct the blocked move without closing the sender or updating peers.

        A normal repeat on the same connection can move once the writer lock
        is released.
        """
        start, attempted = (0.25, 0.0, 0.25), (0.75, 0.0, 0.25)
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(Scene(11, start), game_factory=factory) as (web, game):
            _, runner_ticket = self.ticket(web, TEST_KEY)
            _, peer_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, runner_ticket) as runner, self.connect(game, peer_ticket) as peer:
                roles = []
                for client, name in ((runner, "BusyRunner"), (peer, "BusyPeer")):
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.assertEqual(self.read_scene(client, role), start)
                    client.send(10276, integer(1, 1))
                    roles.append(role)
                runner_id, peer_id = roles
                self.assertEqual(self.take(runner, 12507)[4], peer_id)
                self.assertEqual(self.take(peer, 12507)[4], runner_id)
                self.flush_commands(runner)
                self.flush_commands(peer)

                with closing(web.connect()) as writer, writer:
                    writer.execute("BEGIN IMMEDIATE")
                    runner.send(13032, position(attempted))
                    self.assertEqual(self.take(runner, 10049), {1: runner_id, 2: 25, 3: 0, 4: 25})
                    self.flush_commands(runner)
                    self.flush_commands(peer)
                    row = game.role("local", runner_id)
                    self.assertEqual(tuple(row[axis] for axis in "xyz"), start)

                runner.send(13032, position(attempted))
                self.flush_commands(runner)
                update = self.take(peer, 11542)
                self.assertEqual(update[1], runner_id)
                self.assertEqual(tuple(struct.unpack("<f", update[field])[0] for field in (4, 5, 6)), attempted)
                row = game.role("local", runner_id)
                self.assertEqual(tuple(row[axis] for axis in "xyz"), attempted)

    def test_slow_scene_peer_does_not_delay_other_peers_or_keep_a_stale_move(self):
        scene = Scene(11, SPAWN)
        destination = Scene(12, (218, 353, 265))
        fast_key = "fast-third-account-key-for-movement-test"
        accounts = ACCOUNTS | {"fast": fast_key}
        factory = partial(GlobalGameServer, scene_players=True)
        blocked = Event()
        resume = Event()

        with self.serve(scene, extra_scenes=(destination,), game_factory=factory, accounts=accounts) as (web, game):
            _, runner_ticket = self.ticket(web, TEST_KEY)
            _, slow_ticket = self.ticket(web, OTHER_KEY)
            _, fast_ticket = self.ticket(web, fast_key)
            with (self.connect(game, runner_ticket) as runner, self.connect(game, slow_ticket) as slow,
                  self.connect(game, fast_ticket) as fast):
                roles = []
                for client, name in ((runner, "Runner"), (slow, "Slowpeer"), (fast, "Fastpeer")):
                    self.take(client, 10003)
                    roles.append(self.create(client, name))
                    self.read_scene(client, roles[-1])
                runner_role, slow_role, fast_role = roles
                for client in (runner, slow, fast):
                    client.send(10276, integer(1, 1))
                for client, own_role in zip((runner, slow, fast), roles):
                    self.assertEqual({self.take(client, 12507)[4] for _ in range(2)}, set(roles) - {own_role})

                slow_handler = game.active_handler(web.account_for_session("second"), slow_role)

                def stall_motion(connection, message, body):
                    if connection is slow_handler.request and message == 11542 and not blocked.is_set():
                        blocked.set()
                        if not resume.wait(6):
                            raise AssertionError("Slow peer was never released")
                    send_frame(connection, message, body)

                def move(x):
                    point = (x, 324.0, 202.0)
                    runner.send(13032, position(point))
                    return point

                def seen(client, role):
                    fields = self.take(client, 11542)
                    self.assertEqual(fields[1], role)
                    return struct.unpack("<fff", b"".join(fields[field] for field in (4, 5, 6)))

                with patch("global_game.send_frame", side_effect=stall_motion):
                    try:
                        first = move(207.0)
                        self.assertTrue(blocked.wait(2))
                        account = web.account_for_session("local")
                        self.assertTrue(account.lock.acquire(timeout=1), "slow peer held the mover's account lock")
                        account.lock.release()
                        self.flush_commands(runner)
                        self.assertEqual(seen(fast, runner_role), first)

                        game.next_heartbeat = 0
                        tick = Thread(target=game.service_actions, daemon=True)
                        tick.start()
                        tick.join(1)
                        self.assertFalse(tick.is_alive(), "slow peer held the shared heartbeat loop")
                        self.take(fast, 1)
                        fast.send(2)

                        middle = move(208.0)
                        self.assertEqual(seen(fast, runner_role), middle)
                        latest = move(209.0)
                        self.assertEqual(seen(fast, runner_role), latest)
                        self.flush_commands(runner)
                        self.assertEqual(tuple(game.role("local", runner_role)[axis] for axis in "xyz"), latest)
                        resume.set()
                        self.assertEqual(seen(slow, runner_role), first)
                        self.assertEqual(seen(slow, runner_role), latest)
                        self.flush_commands(slow)

                        blocked.clear()
                        resume.clear()
                        in_flight = move(210.0)
                        self.assertTrue(blocked.wait(2))
                        self.assertEqual(seen(fast, runner_role), in_flight)
                        queued = move(211.0)
                        self.assertEqual(seen(fast, runner_role), queued)
                        with patch("global_game.MAX_PENDING_SCENE_MOVES", 1):
                            fast_point = (207.0, 325.0, 203.0)
                            fast.send(13032, position(fast_point))
                            self.assertEqual(seen(runner, fast_role), fast_point)
                            self.flush_commands(fast)
                            with slow_handler.scene_update_condition:
                                self.assertEqual(set(slow_handler.scene_moves), {fast_role})
                            queued = move(212.0)
                            self.assertEqual(seen(fast, runner_role), queued)
                            self.flush_commands(runner)
                            with slow_handler.scene_update_condition:
                                self.assertEqual(set(slow_handler.scene_moves), {runner_role})
                        transfer = Thread(target=game.transfer_role, args=("local", runner_role, 12), daemon=True)
                        transfer.start()
                        transfer.join(1)
                        self.assertFalse(transfer.is_alive(), "slow peer held a scene transfer")
                        self.assertEqual(self.take(fast, 10528), {1: runner_role})
                        resume.set()
                        self.assertEqual(seen(slow, runner_role), in_flight)
                        self.assertEqual(self.take(slow, 10528), {1: runner_role})
                        self.flush_commands(slow)
                        slow.socket.settimeout(0.2)
                        with self.assertRaises(TimeoutError):
                            slow.receive()
                    finally:
                        resume.set()

    def test_scene_update_worker_stops_on_replacement_write_failure_and_server_close(self):
        factory = partial(GlobalGameServer, scene_players=True)
        blocked = Event()
        finished = Event()
        request_started = Event()

        with self.serve(game_factory=factory) as (web, game):
            _, runner_ticket = self.ticket(web, TEST_KEY)
            _, slow_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, runner_ticket) as runner, self.connect(game, slow_ticket) as slow:
                self.take(runner, 10003)
                self.take(slow, 10003)
                runner_role = self.create(runner, "Runner")
                slow_role = self.create(slow, "Oldpeer")
                self.read_scene(runner, runner_role)
                self.read_scene(slow, slow_role)
                runner.send(10276, integer(1, 1))
                slow.send(10276, integer(1, 1))
                self.take(runner, 12507)
                self.take(slow, 12507)
                account = web.account_for_session("second")
                old_handler = game.active_handler(account, slow_role)
                old_worker = old_handler.scene_update_thread
                slow.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                old_handler.request.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)

                def fill_receiver(connection, message, body):
                    if connection is old_handler.request and message == 11542:
                        blocked.set()
                        try:
                            connection.sendall(bytes(8 * 1024 * 1024))
                        finally:
                            finished.set()
                    else:
                        send_frame(connection, message, body)

                original_dispatch = GameHandler.dispatch

                def observe_request(handler, message, body, **options):
                    if handler is old_handler and message == 12356:
                        request_started.set()
                    return original_dispatch(handler, message, body, **options)

                with (patch("global_game.send_frame", side_effect=fill_receiver),
                      patch.object(GameHandler, "dispatch", observe_request)):
                    runner.send(13032, position((207.0, 324.0, 202.0)))
                    self.assertTrue(blocked.wait(2))
                    self.assertFalse(finished.is_set())
                    slow.send(12356)
                    self.assertTrue(request_started.wait(2))
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        renewal = pool.submit(self.ticket, web, OTHER_KEY)
                        try:
                            _, new_ticket = renewal.result(timeout=1)
                        except TimeoutError:
                            slow.socket.shutdown(socket.SHUT_RDWR)
                            self.fail("A role-view reply held the account lock until the slow socket closed")
                    with self.connect(game, new_ticket) as new_peer:
                        self.take(new_peer, 10003)
                        old_worker.join(2)
                        self.assertFalse(old_worker.is_alive(), f"Revoked socket: {old_handler.request.fileno()}")
                        self.assertTrue(finished.is_set())

                        new_peer.send(11271, integer(1, slow_role))
                        self.take(new_peer, 12354)
                        self.read_scene(new_peer, slow_role)
                        new_peer.send(10276, integer(1, 1))
                        self.take(new_peer, 12507)
                        new_handler = game.active_handler(account, slow_role)
                        partial_frame = HEADER.pack(50, 11542)

                        def fail_after_header(connection, message, body):
                            if connection is new_handler.request and message == 11542:
                                connection.sendall(partial_frame)
                                raise OSError("Injected failure after writing the header")
                            send_frame(connection, message, body)

                        with patch("global_game.send_frame", side_effect=fail_after_header):
                            runner.send(13032, position((208.0, 324.0, 202.0)))
                            self.assertEqual(new_peer.stream.read(HEADER.size), partial_frame)
                            self.assertEqual(new_peer.stream.read(1), b"")
                            new_handler.scene_update_thread.join(2)
                            self.assertFalse(new_handler.scene_update_thread.is_alive())

                        runner_worker = game.active_handler(web.account_for_session("local"), runner_role).scene_update_thread
                        game.shutdown()
                        game.server_close()
                        runner_worker.join(2)
                        self.assertFalse(runner_worker.is_alive())

    def test_slow_periodic_frame_preserves_reply_order_and_allows_session_replacement(self):
        factory = partial(GlobalGameServer, scene_players=True)
        blocked = Event()
        resume = Event()

        with self.serve(game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "Observer")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.flush_commands(client)
                account = web.account_for_session("local")
                handler = game.active_handler(account, role)

                def stall_heartbeat(connection, message, body):
                    if connection is handler.request and message == 1:
                        blocked.set()
                        if not resume.wait(6):
                            raise AssertionError("Periodic update was never released")
                    send_frame(connection, message, body)

                with patch("global_game.send_frame", side_effect=stall_heartbeat):
                    try:
                        game.next_heartbeat = 0
                        self.assertTrue(blocked.wait(2))
                        self.assertTrue(account.lock.acquire(timeout=1), "periodic write held the account lock")
                        account.lock.release()
                        client.send(1)
                        resume.set()
                        self.take(client, 1)
                        self.assertEqual(self.take(client, 2), {})

                        blocked.clear()
                        resume.clear()
                        game.next_heartbeat = 0
                        self.assertTrue(blocked.wait(2))
                        client.send(1)
                        with handler.scene_update_condition:
                            self.assertTrue(handler.scene_update_condition.wait_for(
                                lambda: handler.scene_replies, timeout=1,
                            ))
                        self.assertTrue(account.lock.acquire(timeout=1), "periodic write blocked session renewal")
                        account.lock.release()
                        _, new_ticket = self.ticket(web, TEST_KEY)
                        with self.connect(game, new_ticket) as replacement:
                            self.take(replacement, 10003)
                        resume.set()
                        handler.scene_update_thread.join(2)
                        self.assertFalse(handler.scene_update_thread.is_alive())
                    finally:
                        resume.set()

    def test_scene_reply_fifo_overflow_closes_only_the_slow_receiver(self):
        factory = partial(GlobalGameServer, scene_players=True)
        blocked = Event()
        resume = Event()

        with self.serve(game_factory=factory) as (web, game):
            _, runner_ticket = self.ticket(web, TEST_KEY)
            _, slow_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, runner_ticket) as runner, self.connect(game, slow_ticket) as slow:
                self.take(runner, 10003)
                self.take(slow, 10003)
                runner_role = self.create(runner, "Runner")
                slow_role = self.create(slow, "Overflowpeer")
                self.read_scene(runner, runner_role)
                self.read_scene(slow, slow_role)
                runner.send(10276, integer(1, 1))
                slow.send(10276, integer(1, 1))
                self.take(runner, 12507)
                self.take(slow, 12507)
                account = web.account_for_session("second")
                slow_handler = game.active_handler(account, slow_role)

                def stall_motion(connection, message, body):
                    if connection is slow_handler.request and message == 11542:
                        blocked.set()
                        if not resume.wait(6):
                            raise AssertionError("Slow peer was never released")
                    send_frame(connection, message, body)

                with patch("global_game.send_frame", side_effect=stall_motion):
                    try:
                        runner.send(13032, position((207.0, 324.0, 202.0)))
                        self.assertTrue(blocked.wait(2))
                        with patch("global_game.MAX_PENDING_SCENE_REPLIES", 2):
                            slow.send(12356)
                            slow.send(1)
                            with slow_handler.scene_update_condition:
                                self.assertTrue(slow_handler.scene_update_condition.wait_for(
                                    lambda: len(slow_handler.scene_replies) == 2, timeout=1,
                                ))
                                self.assertEqual([frame[0] for frame in slow_handler.scene_replies], [10333, 2])
                            slow.send(12356)
                            self.assertIsNone(slow.receive())
                        self.assertEqual(self.take(runner, 10528), {1: slow_role})
                        latest = (208.0, 324.5, 202.5)
                        runner.send(13032, position(latest))
                        self.flush_commands(runner)
                        self.assertEqual(tuple(game.role("local", runner_role)[axis] for axis in "xyz"), latest)
                    finally:
                        resume.set()
                    slow_handler.scene_update_thread.join(2)
                    self.assertFalse(slow_handler.scene_update_thread.is_alive())

    def test_gather_and_cook_use_vigor_and_backpack_atomically_across_restart(self):
        scene = Scene(93, (118, 273, 303))
        bag = {"slots": 2, "items": {"7100": {"max_stack": 9999, "bound": False},
                                    "6200": {"max_stack": 9999, "bound": True},
                                    "6000": {"max_stack": 9999, "bound": True}}}
        profile = {
            "starting_vigor": 20, "min_role_level": 17, "gather_level": 1, "cooking_level": 1,
            "source": {"scene_class": 93, "pos_id": 7, "index": 0, "position": [118, 273, 303],
                       "radius": 3, "item_id": 7100, "quantity": 10, "vigor": 10, "skill_level": 1},
            "recipe": {"item_id": 6200, "quantity": 50, "material_id": 7100,
                       "material_quantity": 5, "vigor": 5, "skill_level": 1},
        }
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS, craft=profile)
        gather = integer(1, 7) + integer(2, 0)
        make = integer(1, 6200) + integer(2, 7100)
        make_one = make + integer(3, 1)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            _, observer_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client, self.connect(game, observer_ticket) as observer:
                self.take(client, 10003)
                role = self.create(client, "VegetableCook")
                self.read_scene(client, role, class_id=93)
                self.take(observer, 10003)
                observer_role = self.create(observer, "UntrainedObserver")
                self.read_scene(observer, observer_role, class_id=93)
                observer.send(10276, integer(1, 1))
                self.take(observer, 11606)
                self.assertEqual(self.take(observer, 12143), {1: 7, 2: 0, 3: 1})
                self.take(observer, 12432)
                observer.send(12377, gather)
                self.flush_commands(observer)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                client.send(12377, gather)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 50: 20})
                self.assertEqual(self.take(client, 12331), {2: 1, 4: 1, 8: 0, 9: 0})
                self.assertEqual(self.take(client, 12143), {1: 7, 2: 0, 3: 1})
                self.take(client, 12432)
                for message, request in ((12125, make_one), (12377, integer(1, 7) + integer(2, 1))):
                    client.send(message, request)
                    self.flush_commands(client)
                client.send(13032, position((122, 273, 303)))
                client.send(12377, gather)
                self.flush_commands(client)
                client.send(13032, position(scene.spawn))
                client.send(12377, gather)
                material = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((material[1], material[3], material[4]), (7100, 0, 10))
                self.assertEqual(self.take(client, 12432), {1: role, 50: 10})
                self.assertEqual(self.take(client, 12062), {1: 3, 2: 1})
                self.assertEqual(self.take(client, 10161), {1: 7, 2: 0})
                self.assertEqual(self.take(observer, 10161), {1: 7, 2: 0})
                client.send(12377, gather)
                self.flush_commands(client)
                self.assertTrue(game.grant_item("local", role, 6000, 1))
                self.take(client, 10408)
                client.send(12125, make_one)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    stored = database.execute("SELECT quantity FROM global_bag WHERE guid=?", (material[2],)).fetchone()
                    self.assertEqual(stored[0], 10)
                    database.execute("DELETE FROM global_bag WHERE character_id=? AND item_id=6000", (role,))
                client.send(12125, make + integer(3, 2))
                self.flush_commands(client)
                client.send(12125, make_one)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), material | {4: 5})
                item = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((item[1], item[3], item[4]), (6200, 1, 50))
                self.assertEqual(self.take(client, 12432), {1: role, 50: 5})
                self.assertEqual(self.take(client, 12062), {1: 1, 2: 1})
                client.sequence -= 1
                client.send(12125, make_one)
                self.flush_commands(client)
                client.send(12125, make_one)
                self.assertEqual(self.take(client, 10408)[2], 0)
                item = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((item[1], item[3], item[4]), (6200, 1, 100))
                self.assertEqual(self.take(client, 12432), {1: role, 50: 0})
                self.assertEqual(self.take(client, 12062), {1: 1, 2: 2})

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=17, class_id=93)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), item)
                self.assertEqual(self.take(client, 12432), {1: role, 50: 0})
                self.assertEqual(self.take(client, 12331), {2: 1, 4: 1, 8: 1, 9: 2})
                self.take(client, 12432)
                self.flush_commands(client)

    def test_grass_dew_rolls_back_if_a_material_stack_write_is_skipped(self):
        """Restore both ingredient stacks when the second write is skipped."""
        scene = Scene(93, (118, 273, 303))
        bag = {"slots": 2, "items": {"7100": {"max_stack": 9999, "bound": False},
                                    "6200": {"max_stack": 9999, "bound": True}}}
        profile = {
            "starting_vigor": 20, "min_role_level": 17, "gather_level": 1, "cooking_level": 1,
            "source": {"scene_class": 93, "pos_id": 7, "index": 0, "position": list(scene.spawn),
                       "radius": 3, "item_id": 7100, "quantity": 10, "vigor": 10, "skill_level": 1},
            "recipe": {"item_id": 6200, "quantity": 50, "material_id": 7100,
                       "material_quantity": 5, "vigor": 5, "skill_level": 1},
        }
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS, craft=profile)
        make = integer(1, 6200) + integer(2, 7100) + integer(3, 1)

        def bag_item(client):
            """Read the slot and the item's fields from a Bag update."""
            entry = self.take(client, 10408)
            return entry[2], dict(scalar_fields(entry[3]))

        def enter(client, role, ingredients):
            """Select the cook and verify the original Bag and crafting counters."""
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, level=17, class_id=93)
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            for slot, item, guid, bound, quantity in ingredients:
                self.assertEqual(bag_item(client), (slot, {1: item, 2: guid, 3: bound, 4: quantity}))
            self.assertEqual(self.take(client, 12432), {1: role, 50: 20})
            self.assertEqual(self.take(client, 12331), {2: 1, 4: 1, 8: 0, 9: 0})
            self.take(client, 12143)
            self.take(client, 12432)

        def saved(web, role):
            """Read the persisted Bag, Vigor, and crafting counters."""
            with closing(web.connect()) as database:
                stacks = [tuple(row) for row in database.execute("""
                    SELECT slot, item_id, guid, bound, quantity FROM global_bag WHERE character_id = ? ORDER BY slot
                """, (role,))]
                counts = database.execute("""
                    SELECT vigor, gathered, made FROM global_craft_roles WHERE role_id = ?
                """, (role,)).fetchone()
                return stacks, tuple(counts)

        for operation, quantity in (("UPDATE OF quantity", 6), ("DELETE", 3)):
            with self.subTest(operation=operation):
                self.database = self.directory / f"ingredients-{quantity}.sqlite3"
                ingredients = [(0, 7100, 21, 0, 2), (1, 7100, 22, 0, quantity)]
                with serve() as (web, game):
                    role = game.create_role("local", "CookingRetry", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_role_stats SET level = 17 WHERE character_id = ?", (role,))
                        database.execute("INSERT INTO global_craft_roles VALUES (?, 20, 0, 0)", (role,))
                        database.executemany("""
                            INSERT INTO global_bag (slot, item_id, guid, bound, quantity, character_id)
                            VALUES (?, ?, ?, ?, ?, ?)
                        """, [(*stack, role) for stack in ingredients])
                        database.execute(f"""
                            CREATE TRIGGER skip_craft_material BEFORE {operation} ON global_bag
                            WHEN OLD.character_id = {role} AND OLD.guid = 22
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                        enter(client, role, ingredients)
                        client.send(12125, make)
                        reply = client.receive()
                        self.assertEqual((reply[0] if reply is not None else None, saved(web, role)),
                                         (None, (ingredients, (20, 0, 0))))
                    with closing(web.connect()) as database:
                        database.execute("DROP TRIGGER skip_craft_material")

                with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                    enter(client, role, ingredients)
                    client.send(12125, make)
                    slot, product = bag_item(client)
                    self.assertEqual((slot, product[1], product[3], product[4]), (0, 6200, 1, 50))
                    slot, remainder = bag_item(client)
                    self.assertEqual((slot, remainder[4]), (1, quantity - 3))
                    self.assertEqual(self.take(client, 12432), {1: role, 50: 15})
                    self.assertEqual(self.take(client, 12062), {1: 1, 2: 1})
                    self.flush_commands(client)
                    expected = [(0, 6200, product[2], 1, 50)]
                    if quantity > 3:
                        expected.append((1, 7100, 22, 0, quantity - 3))
                    self.assertEqual(saved(web, role), (expected, (15, 0, 1)))

    def test_rich_point_flag_and_resource_yield_follow_its_active_index(self):
        scene = Scene(93, (118, 273, 303))
        bag = {"slots": 2, "items": {"7100": {"max_stack": 9999, "bound": False},
                                    "6200": {"max_stack": 9999, "bound": True}}}
        profile = {
            "starting_vigor": 20, "min_role_level": 17, "gather_level": 1, "cooking_level": 1,
            "source": {"scene_class": 93, "pos_id": 7, "index": 1, "position": [118, 273, 303],
                       "radius": 3, "item_id": 7100, "quantity": 20, "vigor": 10, "skill_level": 1, "rich": True},
            "recipe": {"item_id": 6200, "quantity": 50, "material_id": 7100,
                       "material_quantity": 5, "vigor": 5, "skill_level": 1},
        }
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS, craft=profile)
        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "RichVegetable")
                self.read_scene(client, role, class_id=93)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 50: 20})
                self.assertEqual(self.take(client, 12331), {2: 1, 4: 1, 8: 0, 9: 0})
                self.assertEqual(self.take(client, 12143, repeated=True), [(1, 7), (2, 0), (2, 1), (3, 0), (3, 1)])
                self.take(client, 12432)

                client.send(12377, integer(1, 7) + integer(2, 0))
                self.flush_commands(client)
                gather = integer(1, 7) + integer(2, 1)
                client.send(12377, gather)
                material = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((material[1], material[3], material[4]), (7100, 0, 20))
                self.assertEqual(self.take(client, 12432), {1: role, 50: 10})
                self.assertEqual(self.take(client, 12062), {1: 3, 2: 1})
                self.assertEqual(self.take(client, 10161), {1: 7, 2: 1})
                client.send(12377, gather)
                self.flush_commands(client)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=17, class_id=93)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), material)
                self.assertEqual(self.take(client, 12432), {1: role, 50: 10})
                self.assertEqual(self.take(client, 12331), {2: 1, 4: 1, 8: 1, 9: 0})
                self.take(client, 12432)
                self.flush_commands(client)

    def test_craft_limits_are_published_and_refuse_further_actions(self):
        scene = Scene(93, (118, 273, 303))
        bag = {"slots": 3, "items": {"7100": {"max_stack": 9999, "bound": False},
                                    "6200": {"max_stack": 9999, "bound": True}}}
        profile = {
            "starting_vigor": 40, "min_role_level": 17, "gather_level": 1, "cooking_level": 1,
            "gather_limit": 1, "make_limit": 2,
            "source": {"scene_class": 93, "pos_id": 7, "index": 0, "position": [118, 273, 303],
                       "radius": 3, "item_id": 7100, "quantity": 10, "vigor": 10, "skill_level": 1},
            "recipe": {"item_id": 6200, "quantity": 50, "material_id": 7100,
                       "material_quantity": 5, "vigor": 5, "skill_level": 1},
        }
        gather = integer(1, 7) + integer(2, 0)
        make = integer(1, 6200) + integer(2, 7100) + integer(3, 1)

        with self.serve(scene, bag=bag, starting_stats=LAB_STARTING_STATS, craft=profile) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LimitedCook")
                self.read_scene(client, role, class_id=93, config={587: 0, 326: 1, 327: 2})
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 12432)
                self.assertEqual(self.take(client, 12331), {2: 1, 4: 1, 8: 0, 9: 0})
                self.take(client, 12143)
                self.take(client, 12432)

                client.send(12377, gather)
                self.take(client, 10408)
                self.take(client, 12432)
                self.assertEqual(self.take(client, 12062), {1: 3, 2: 1})
                self.take(client, 10161)
                with closing(web.connect()) as database, database:
                    database.execute("DELETE FROM global_gather_depleted WHERE scene_class=93 AND pos_id=7")
                client.send(12377, gather)
                self.flush_commands(client)

                self.assertTrue(game.grant_item("local", role, 7100, 5))
                self.take(client, 10408)
                for count in (1, 2):
                    client.send(12125, make)
                    self.take(client, 10408)
                    self.take(client, 10408)
                    self.take(client, 12432)
                    self.assertEqual(self.take(client, 12062), {1: 1, 2: count})
                client.send(12125, make)
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    state = database.execute("SELECT vigor,gathered,made FROM global_craft_roles WHERE role_id=?",
                                             (role,)).fetchone()
                    items = database.execute("SELECT item_id,quantity FROM global_bag WHERE character_id=? "
                                             "ORDER BY item_id", (role,)).fetchall()
                    self.assertEqual(tuple(state), (20, 1, 2))
                    self.assertEqual([tuple(item) for item in items], [(6200, 100), (7100, 5)])

    def test_life_skill_rank_unlocks_cooking_and_persists_both_rank_costs(self):
        scene = Scene(93, (118, 273, 303))
        bag = {"slots": 2, "items": {"7100": {"max_stack": 9999, "bound": False},
                                    "6200": {"max_stack": 9999, "bound": True}}}
        rank_one = {"player_level": 17, "contribution": 1, "silver": 1000}
        rank_two = {"player_level": 17, "contribution": 2, "silver": 1500}
        profile = {
            "starting_vigor": 20, "min_role_level": 17, "gather_level": 0, "cooking_level": 0,
            "source": {"scene_class": 93, "pos_id": 7, "index": 0, "position": [118, 273, 303],
                       "radius": 3, "item_id": 7100, "quantity": 10, "vigor": 10, "skill_level": 1},
            "recipe": {"item_id": 6200, "quantity": 50, "material_id": 7100,
                       "material_quantity": 5, "vigor": 5, "skill_level": 1},
            "rank_up": {"starting_contribution": 3, "rows": {
                "2001": rank_one, "2002": rank_two, "11001": rank_one, "11002": rank_two,
            }},
        }
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS, craft=profile)
        gather_rank = integer(1, 2)
        cooking_rank = integer(1, 11)
        gather = integer(1, 7) + integer(2, 0)
        make = integer(1, 6200) + integer(2, 7100) + integer(3, 1)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "RankCook")
                self.read_scene(client, role, class_id=93)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                client.send(12358, gather_rank)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 32: 3, 50: 20})
                self.assertEqual(self.take(client, 12331), {2: 0, 4: 0, 8: 0, 9: 0})
                self.take(client, 12143)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.take(client, 12432)
                client.send(12377, gather)
                client.send(12358, gather_rank)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    database.execute("INSERT INTO global_wallet VALUES (?,0,3500)", (role,))
                    database.execute("UPDATE global_role_stats SET level=16 WHERE character_id=?", (role,))
                client.send(12358, gather_rank)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                client.send(12358, gather_rank + cooking_rank)
                self.flush_commands(client)

                client.send(12358, gather_rank)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 2500})
                self.assertEqual(self.take(client, 10724), {1: 2, 2: 1, 3: 2})
                client.sequence -= 1
                client.send(12358, gather_rank)
                self.flush_commands(client)
                client.send(12377, gather)
                self.take(client, 10408)
                self.assertEqual(self.take(client, 12432), {1: role, 50: 10})
                self.take(client, 12062)
                self.take(client, 10161)
                client.send(12125, make)
                self.flush_commands(client)

                client.send(12358, cooking_rank)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 1500})
                self.assertEqual(self.take(client, 10724), {1: 11, 2: 1, 3: 1})
                client.send(12358, cooking_rank)
                self.flush_commands(client)
                client.send(12125, make)
                self.take(client, 10408)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[1], 6200)
                self.assertEqual(self.take(client, 12432), {1: role, 50: 5})
                self.take(client, 12062)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_craft_ranks SET contribution=2 WHERE role_id=?", (role,))
                client.send(12358, cooking_rank)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.assertEqual(self.take(client, 10724), {1: 11, 2: 2, 3: 0})

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=17, class_id=93)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(self.take(client, 12432), {1: role, 32: 0, 50: 5})
                self.assertEqual(self.take(client, 12331), {2: 1, 4: 2, 8: 1, 9: 1})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.take(client, 12432)
                self.flush_commands(client)

    def test_airbus_boarding_uses_the_configured_line_scene_and_missions(self):
        routes = [
            {"line_id": 4, "scene_class": 592, "position": [176.47, 330.13, 32.21], "radius": 2,
             "create_mission": 5635, "remove_mission": 720, "unlock_missions": [139, 5637]},
            {"line_id": 0, "scene_class": 41, "position": [10, 20, 30], "radius": 1,
             "create_mission": 701, "remove_mission": 702, "unlock_missions": [703]},
        ]
        missions = [dict(LAB_QUEST, scene_class=route["scene_class"], mission_id=mission_id, experience=0)
                    for route in routes for mission_id in (route["create_mission"], route["remove_mission"],
                                                          route["unlock_missions"][-1])]
        scenes = [Scene(route["scene_class"], tuple(route["position"])) for route in routes]
        factory = partial(GlobalGameServer, airbus=routes)

        for route, scene, other in zip(routes, scenes, reversed(scenes), strict=True):
            line_id = route["line_id"]
            start = integer(1, line_id) + position((0, 0, 0), 2) + integer(5, 0)
            with self.subTest(line_id=line_id), self.serve(
                scene, extra_scenes=(other,), quest=missions, game_factory=factory,
            ) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, f"Passenger{line_id}")
                    self.read_scene(client, role, class_id=scene.class_id)
                    client.send(12343, start)
                    self.flush_commands(client)
                    client.send(10276, integer(1, 1))
                    self.take(client, 11306)

                    def set_mission(mission_id, stage):
                        with closing(web.connect()) as database, database:
                            database.execute("""
                                INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, ?, ?)
                                ON CONFLICT (character_id, mission_id) DO UPDATE SET stage = excluded.stage
                            """, (role, mission_id, stage))

                    set_mission(route["unlock_missions"][-1], 3)
                    client.send(12343, start)
                    self.flush_commands(client)
                    set_mission(route["create_mission"], 1)
                    set_mission(route["unlock_missions"][-1], 2)
                    client.send(12343, start)
                    self.flush_commands(client)
                    set_mission(route["unlock_missions"][-1], 3)
                    set_mission(route["remove_mission"], 2)
                    client.send(12343, start)
                    self.flush_commands(client)
                    set_mission(route["remove_mission"], 1)

                    x, y, z = route["position"]
                    client.send(13032, position((x - route["radius"] - 4, y, z)))
                    client.send(12343, start)
                    self.flush_commands(client)
                    client.send(13032, position(route["position"]))
                    other_line = next(candidate["line_id"] for candidate in routes if candidate is not route)
                    for rejected in (start + integer(1, line_id), start[:-2],
                                     integer(1, other_line) + start[2:], start[:-1] + b"\x01"):
                        client.send(12343, rejected)
                        self.flush_commands(client)

                    client.send(12343, start)
                    update = self.take(client, 11348)
                    self.assertEqual({tag: update[tag] for tag in (1, 2, 3, 4)},
                                     {1: role, 2: 1, 3: line_id, 4: 0})
                    self.assertEqual(b"".join(update[tag] for tag in (5, 6, 7)), struct.pack("<fff", x, y, z))
                    client.send(12343, start)
                    self.flush_commands(client)

    def test_recipe_byproduct_rolls_back_both_grants_when_the_bag_has_one_free_slot(self):
        scene = Scene(93, (256, 300, 280))
        bag = {"slots": 4, "items": {str(item): {"max_stack": 9999, "bound": item == 6000}
                                    for item in (7000, 6000, 7300, 707)}}
        profile = {
            "starting_vigor": 15, "min_role_level": 17, "gather_level": 1, "cooking_level": 1, "potion_level": 1,
            "source": {"scene_class": 93, "pos_id": 4, "index": 0, "position": [256, 300, 280],
                       "radius": 3, "item_id": 7000, "quantity": 10, "vigor": 10, "skill_level": 1},
            "recipe": {"item_id": 6000, "quantity": 5, "material_id": 7000, "material_quantity": 5,
                       "vigor": 5, "skill_level": 1, "skill_type": 12,
                       "byproduct": {"item_id": 7300, "quantity": 1, "chance": 0.5}},
        }
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS, craft=profile)
        make = integer(1, 6000) + integer(2, 7000)
        initial = ((0, 7000, 21, 0, 15), (1, 707, 22, 1, 1), (2, 707, 23, 0, 1))

        def slot(client):
            fields = self.take(client, 10408)
            item = dict(scalar_fields(fields[3]))
            self.assertEqual(fields[1], 0)
            return (fields[2], item[1], item[2], item[3], item[4])

        def acknowledge(client, vigor, made, stacks):
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            self.assertEqual([slot(client) for _ in stacks], list(stacks))
            self.assertEqual(self.take(client, 12432), {1: role, 50: vigor})
            self.assertEqual(self.take(client, 12331), {2: 1, 3: 1, 4: 1, 8: 0, 9: made})
            self.assertEqual(self.take(client, 12143), {1: 4, 2: 0, 3: 1})
            self.take(client, 12432)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client, patch("random.random", side_effect=[0.25, 0.25, 0.5]) as roll:
                self.take(client, 10003)
                role = self.create(client, "PotionBonus")
                self.read_scene(client, role, class_id=93)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                    database.executemany("INSERT INTO global_bag VALUES (?, ?, ?, ?, ?, ?)",
                                         ((guid, role, index, item, bound, quantity)
                                          for index, item, guid, bound, quantity in initial))
                acknowledge(client, 15, 0, initial)

                client.send(12125, make + integer(3, 2))
                self.flush_commands(client)
                roll.assert_not_called()
                client.send(12125, make + integer(3, 1))
                self.flush_commands(client)
                roll.assert_called_once_with()
                with closing(web.connect()) as database:
                    self.assertEqual([tuple(row) for row in database.execute(
                        "SELECT slot,item_id,guid,bound,quantity FROM global_bag ORDER BY slot")], list(initial))
                    self.assertIsNone(database.execute("SELECT 1 FROM global_craft_roles").fetchone())
                    self.assertEqual(database.execute("SELECT seq FROM sqlite_sequence WHERE name='global_bag'")
                                     .fetchone()[0], 23)

                client.send(12172, integer(1, 23))
                filler = slot(client)
                self.assertEqual(filler, (1, 707, 22, 1, 2))
                self.assertEqual(slot(client)[0], 2)

                client.send(12125, make + integer(3, 1))
                self.assertEqual(slot(client), (0, 7000, 21, 0, 10))
                self.assertEqual(slot(client), (2, 6000, 24, 1, 5))
                byproduct = slot(client)
                self.assertEqual(byproduct, (3, 7300, 25, 0, 1))
                self.assertEqual(self.take(client, 12432), {1: role, 50: 10})
                self.assertEqual(self.take(client, 12062), {1: 1, 2: 1})

                client.send(12125, make + integer(3, 1))
                material, product = slot(client), slot(client)
                self.assertEqual((material, product), ((0, 7000, 21, 0, 5), (2, 6000, 24, 1, 10)))
                self.assertEqual(self.take(client, 12432), {1: role, 50: 5})
                self.assertEqual(self.take(client, 12062), {1: 1, 2: 2})
                self.flush_commands(client)
                self.assertEqual(roll.call_count, 3)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=17, class_id=93)
                acknowledge(client, 5, 2, (material, filler, product, byproduct))
                self.flush_commands(client)

    def test_potion_rank_unlocks_healing_pill_and_uses_the_same_make_count(self):
        scene = Scene(93, (256, 300, 280))
        bag = {"slots": 3, "items": {"7000": {"max_stack": 9999, "bound": False},
                                    "6000": {"max_stack": 9999, "bound": True}}}
        profile = {
            "starting_vigor": 20, "min_role_level": 17, "gather_level": 1, "cooking_level": 2,
            "potion_level": 0, "make_limit": 2,
            "source": {"scene_class": 93, "pos_id": 4, "index": 0, "position": [256, 300, 280],
                       "radius": 3, "item_id": 7000, "quantity": 10, "vigor": 10, "skill_level": 1},
            "recipe": {"item_id": 6000, "quantity": 5, "material_id": 7000, "material_quantity": 5,
                       "vigor": 5, "skill_level": 1, "skill_type": 12},
            "rank_up": {"starting_contribution": 1, "rows": {
                "12001": {"player_level": 17, "contribution": 1, "silver": 1000},
            }},
        }
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS, craft=profile)
        gather = integer(1, 4) + integer(2, 0)
        make = integer(1, 6000) + integer(2, 7000) + integer(3, 1)
        config = {587: 0, 327: 2}

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "PotionMaker")
                self.read_scene(client, role, class_id=93, config=config)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                    database.execute("INSERT INTO global_wallet VALUES (?,0,1500)", (role,))
                    database.execute("INSERT INTO global_craft_roles VALUES (?,20,0,1)", (role,))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 32: 1, 50: 20})
                self.assertEqual(self.take(client, 12331), {2: 1, 3: 0, 4: 2, 8: 0, 9: 1})
                self.assertEqual(self.take(client, 12143), {1: 4, 2: 0, 3: 1})
                self.take(client, 12432)
                self.take(client, 12432)
                client.send(12377, gather)
                source = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((source[1], source[3], source[4]), (7000, 0, 10))
                self.assertEqual(self.take(client, 12432), {1: role, 50: 10})
                self.take(client, 12062)
                self.take(client, 10161)
                client.send(12125, make)
                self.flush_commands(client)
                client.send(12358, integer(1, 12))
                self.assertEqual(self.take(client, 12432), {1: role, 10: 500})
                self.assertEqual(self.take(client, 10724), {1: 12, 2: 1, 3: 0})
                client.send(12125, make)
                material = self.take(client, 10408)
                product = self.take(client, 10408)
                self.assertEqual(dict(scalar_fields(material[3])), source | {4: 5})
                item = dict(scalar_fields(product[3]))
                self.assertEqual((item[1], item[3], item[4]), (6000, 1, 5))
                self.assertEqual(self.take(client, 12432), {1: role, 50: 5})
                self.assertEqual(self.take(client, 12062), {1: 1, 2: 2})
                client.send(12125, make)
                self.flush_commands(client)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=17, class_id=93, config=config)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 10408), material)
                self.assertEqual(self.take(client, 10408), product)
                self.assertEqual(self.take(client, 12432), {1: role, 32: 0, 50: 5})
                self.assertEqual(self.take(client, 12331), {2: 1, 3: 1, 4: 2, 8: 1, 9: 2})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 500})
                self.take(client, 12432)
                self.flush_commands(client)

    def test_player_can_mail_local_silver_to_an_offline_role_once(self):
        """Keep one debit and one eventual wallet credit across a restart.

        Use the HTTP send route with mail enabled and no backpack, then
        claim the stored delivery over TCP and verify both balances at reentry.
        A skipped receipt write leaves both roles untouched.
        """
        from global_mail import claim, delete, inbox, read
        from global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance

        def enter_with_silver(client, role, balance):
            """Select a saved role and verify its first silver balance.

            Args:
                client: Connected TCP test client.
                role: Identifier of the account's stored role.
                balance: Expected silver in that role's initial wallet snapshot.
            """
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, config={587: 0, 2147: 1})
            client.send(10276, integer(1, 1))
            wallet = self.take(client, 12432)
            self.assertEqual((wallet[1], wallet[10]), (role, balance))

        with self.serve(mail=[]) as (web, game):
            sender_token, sender_ticket = self.ticket(web, TEST_KEY)
            other_token, recipient_ticket = self.ticket(web, OTHER_KEY)
            outfit = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
            sender = game.create_role("local", "Credit Sender", outfit, [42, 131])["id"]
            recipient = game.create_role("second", "Credit Recipient", outfit, [42, 131])["id"]
            with closing(web.connect()) as database, database:
                save_wallet_balance(database, sender, SILVER_COIN, 40)
                save_wallet_balance(database, recipient, SILVER_COIN, 7)
            for ticket, role, balance in ((sender_ticket, sender, 40), (recipient_ticket, recipient, 7)):
                with self.connect(game, ticket) as client:
                    enter_with_silver(client, role, balance)
                    self.flush_commands(client)
            path = f"/characters/{sender}/mail/send"
            send = partial(request, web.server_port, "POST", path)
            body = {"recipient_id": recipient, "silver": 15, "message": "Local silver", "request_id": "credit-1"}
            self.assertEqual(send(other_token, body)[0], 404)
            for fields, expected in (({"silver": True}, 400), ({"silver": 0}, 400),
                                     ({"stack_guid": 1}, 400), ({"silver": 41}, 409)):
                with self.subTest(fields=fields):
                    self.assertEqual(send(sender_token, body | fields)[0], expected)
            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_credit_receipt BEFORE INSERT ON lab_player_mail
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(send(sender_token, body)[0], 503)
            with closing(web.connect()) as database, database:
                self.assertEqual(wallet_balance(database, sender, SILVER_COIN, 0), 40)
                self.assertEqual(inbox(database, recipient, int(time())), [])
                database.execute("DROP TRIGGER skip_credit_receipt")
            status, receipt = send(sender_token, body)
            self.assertEqual(status, 200, receipt)
            self.assertEqual(receipt, {"recipient_id": recipient, "silver": 15, "mail_guid": receipt["mail_guid"]})

        with self.serve(mail=[]) as (web, game):
            sender_token, _ = self.ticket(web, TEST_KEY)
            send = partial(request, web.server_port, "POST", path, sender_token)
            self.assertEqual(send(body), (200, receipt))
            self.assertEqual(send(body | {"silver": 16})[0], 409)
            guid = receipt["mail_guid"]
            with closing(web.connect()) as database, database:
                now = int(time())
                self.assertEqual(wallet_balance(database, sender, SILVER_COIN, 0), 25)
                letter, = inbox(database, recipient, now)
                self.assertEqual((letter.guid, letter.silver, letter.claimed), (guid, 15, False))
                self.assertEqual(read(database, recipient, guid, now).read_at, now)
                self.assertFalse(delete(database, recipient, guid, now))
                self.assertIsNone(claim(database, sender, guid, now, None, game.wallet_defaults))
                save_wallet_balance(database, recipient, SILVER_COIN, MAX_BALANCE)
                self.assertIsNone(claim(database, recipient, guid, now, None, game.wallet_defaults))
                self.assertFalse(inbox(database, recipient, now)[0].claimed)
                save_wallet_balance(database, recipient, SILVER_COIN, 7)
            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                enter_with_silver(client, recipient, 7)
                pending = self.take(client, 10041)
                self.assertEqual((pending[1], pending[6], pending[9], pending[19]), (guid, recipient, 15, 0))
                claim_request = integer(1, 1) + integer(2, guid)
                client.send(10210, claim_request)
                self.assertEqual(self.take(client, 12432), {1: recipient, 10: 22})
                self.assertEqual(self.take(client, 10041), pending | {19: 1})
                self.flush_commands(client)

        with self.serve(mail=[]) as (web, game):
            sender_token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                enter_with_silver(client, sender, 25)
                self.flush_commands(client)
            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                enter_with_silver(client, recipient, 22)
                self.assertEqual(self.take(client, 10041), pending | {19: 1})
                client.send(10210, claim_request)
                self.flush_commands(client)
                client.send(10210, integer(1, 0) + integer(2, guid))
                self.assertEqual(self.take(client, 12524), {1: guid})
            send = partial(request, web.server_port, "POST", path, sender_token)
            self.assertEqual(send(body), (200, receipt))
            with closing(web.connect()) as database:
                self.assertEqual(inbox(database, recipient, now), [])
                self.assertEqual(wallet_balance(database, sender, SILVER_COIN, 0), 25)
                self.assertEqual(wallet_balance(database, recipient, SILVER_COIN, 0), 22)

    def test_player_attachment_reaches_offline_role_once_and_preserves_a_failed_send(self):
        """Move one owned stack to an offline role via the local mailbox."""
        bag = {"slots": 2, "items": {"71001": {"max_stack": 10, "bound": False}}}
        config = {587: 0, 2147: 1}
        with self.serve(bag=bag, mail=[]) as (web, game):
            recipient_token, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as recipient:
                self.take(recipient, 10003)
                address = self.create(recipient, "OfflineRecipient")
                self.read_scene(recipient, address, config=config)
            sender_token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as sender:
                self.take(sender, 10003)
                role = self.create(sender, "ParcelSender")
                self.read_scene(sender, role, config=config)
                sender.send(10276, integer(1, 1))
                self.take(sender, 11606)
                self.take(sender, 12432)
                self.assertTrue(game.grant_item("local", role, 71001, 3))
                stack_guid = dict(scalar_fields(self.take(sender, 10408)[3]))[2]
                path = f"/characters/{role}/mail/send"
                body = {"recipient_id": address, "stack_guid": stack_guid,
                        "message": "Supplies for the lab", "request_id": "parcel-1"}
                self.assertEqual(request(web.server_port, "POST", path, recipient_token, body)[0], 404)
                self.assertEqual(request(web.server_port, "POST", path, sender_token,
                                         body | {"recipient_id": role}),
                                 (409, {"error": "mail_recipient_unavailable"}))
                for table in ("global_mail", "lab_player_mail"):
                    with self.subTest(table=table):
                        with closing(web.connect()) as database, database:
                            database.execute(f"""
                                CREATE TRIGGER ignore_player_mail BEFORE INSERT ON {table}
                                BEGIN SELECT RAISE(IGNORE); END
                            """)
                        self.assertEqual(request(web.server_port, "POST", path, sender_token, body)[0], 503)
                        self.flush_commands(sender)
                        with closing(web.connect()) as database, database:
                            self.assertEqual(database.execute("SELECT guid FROM global_bag WHERE character_id = ?",
                                                              (role,)).fetchone()[0], stack_guid)
                            self.assertIsNone(database.execute("SELECT 1 FROM global_mail").fetchone())
                            database.execute("DROP TRIGGER ignore_player_mail")
                status, receipt = request(web.server_port, "POST", path, sender_token, body)
                self.assertEqual(status, 200, receipt)
                self.assertEqual((receipt["recipient_id"], receipt["quantity"]), (address, 3))
                self.take(sender, 10408)
                self.flush_commands(sender)

        with self.serve(bag=bag, mail=[]) as (web, game):
            status, session = request(web.server_port, "POST", "/session", TEST_KEY)
            self.assertEqual(status, 201, session)
            self.assertEqual(request(web.server_port, "POST", path, session["token"], body), (200, receipt))
            self.assertEqual(request(web.server_port, "POST", path, session["token"],
                                     body | {"message": "Different parcel"}),
                             (409, {"error": "mail_request_conflict"}))
            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as recipient:
                self.take(recipient, 10003)
                recipient.send(11271, integer(1, address))
                self.assertEqual(self.take(recipient, 12354), {1: 0, 2: address})
                self.read_scene(recipient, address, config=config)
                recipient.send(10276, integer(1, 1))
                self.take(recipient, 11606)
                self.take(recipient, 12432)
                mail = self.take(recipient, 10041)
                mail_guid = receipt["mail_guid"]
                self.assertEqual((mail[1], mail[4], mail[8]),
                                 (mail_guid, b"ParcelSender", b"Supplies for the lab"))
                recipient.send(10210, integer(1, 1) + integer(2, mail_guid))
                stack = dict(scalar_fields(self.take(recipient, 10408)[3]))
                self.assertEqual((stack[1], stack[4]), (71001, 3))
                self.assertEqual(self.take(recipient, 10041)[19], 1)
                recipient.send(10210, integer(1, 1) + integer(2, mail_guid))
                self.flush_commands(recipient)
                recipient.send(10210, integer(1, 0) + integer(2, mail_guid))
                self.assertEqual(self.take(recipient, 12524), {1: mail_guid})
            with closing(web.connect()) as database, database:
                self.assertEqual(database.execute("SELECT count(*) FROM global_bag WHERE character_id = ?",
                                                  (role,)).fetchone()[0], 0)
                self.assertEqual(database.execute("SELECT count(*) FROM global_mail WHERE role_id = ?",
                                                  (address,)).fetchone()[0], 1)

    def test_player_attachment_notifies_an_active_recipient_and_cannot_send_bound_stacks(self):
        """Publish only a committed unbound delivery to the intended connection."""
        bag = {"slots": 2, "items": {"71001": {"max_stack": 10, "bound": False},
                                    "71002": {"max_stack": 10, "bound": True}}}
        config = {587: 0, 2147: 1}
        with self.serve(bag=bag, mail=[]) as (web, game):
            _, recipient_ticket = self.ticket(web, OTHER_KEY)
            sender_token, sender_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, recipient_ticket) as recipient, self.connect(game, sender_ticket) as sender:
                self.take(recipient, 10003)
                address = self.create(recipient, "ActiveRecipient")
                self.read_scene(recipient, address, config=config)
                recipient.send(10276, integer(1, 1))
                self.take(recipient, 11606)
                self.take(recipient, 12432)
                self.take(sender, 10003)
                role = self.create(sender, "ActiveSender")
                self.read_scene(sender, role, config=config)
                sender.send(10276, integer(1, 1))
                self.take(sender, 11606)
                self.take(sender, 12432)
                self.assertTrue(game.grant_item("local", role, 71002, 1))
                bound_guid = dict(scalar_fields(self.take(sender, 10408)[3]))[2]
                self.assertTrue(game.grant_item("local", role, 71001, 2))
                guid = dict(scalar_fields(self.take(sender, 10408)[3]))[2]
                path = f"/characters/{role}/mail/send"
                body = {"recipient_id": address, "stack_guid": bound_guid,
                        "message": "A test parcel", "request_id": "parcel-active"}
                self.assertEqual(request(web.server_port, "POST", path, sender_token, body),
                                 (409, {"error": "mail_stack_unavailable"}))
                self.flush_commands(sender)
                self.flush_commands(recipient)
                status, receipt = request(web.server_port, "POST", path, sender_token,
                                          body | {"stack_guid": guid})
                self.assertEqual(status, 200, receipt)
                self.take(sender, 10408)
                mail = self.take(recipient, 10041)
                self.assertEqual((mail[1], mail[6]), (receipt["mail_guid"], address))
                self.flush_commands(recipient)
                with closing(web.connect()) as database:
                    self.assertEqual(database.execute("SELECT guid FROM global_bag WHERE character_id = ?",
                                                      (role,)).fetchone()[0], bound_guid)

    def test_system_mail_is_private_and_claimed_once_across_restart(self):
        def select(client, role, *, bag_slots=0, silver=0):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, config={587: 0, 2147: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            stacks = [dict(scalar_fields(self.take(client, 10408)[3])) for _ in range(bag_slots)]
            self.assertEqual(self.take(client, 12432), {1: role, 10: silver, 51: 0})
            return stacks

        bag = {**HEALING_BAG, "slots": 1}
        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as recipient:
                self.take(recipient, 10003)
                role = self.create(recipient, "LetterRecipient")
                self.read_scene(recipient, role)
            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as other:
                self.take(other, 10003)
                other_role = self.create(other, "OtherRole")
                self.read_scene(other, other_role)
            with closing(web.connect()) as database, database:
                database.execute("""
                    INSERT INTO global_bag (character_id, slot, item_id, bound, quantity) VALUES (?, 0, 6000, 1, 5)
                """, (role,))

        guid = 910001
        delivery = {
            "guid": guid, "role_id": role, "writer": "Supply", "content": "Your package.",
            "sent_at": int(time()) - 1, "item_id": 6000, "quantity": 2, "silver": 17,
        }

        def request_mail(client, operation):
            client.send(10210, integer(1, operation) + integer(2, guid))

        with self.serve(bag=bag, mail=[delivery]) as (web, game):
            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as other:
                select(other, other_role)
                for operation in (2, 1, 0):
                    request_mail(other, operation)
                    self.flush_commands(other)
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as recipient:
                select(recipient, role, bag_slots=1)
                letter = self.take(recipient, 10041)
                self.assertEqual((letter[1], letter[6], letter[7], letter[9], letter[19]), (guid, role, 0, 17, 0))
                self.assertEqual(dict(scalar_fields(letter[16]))[4], 2)
                request_mail(recipient, 2)
                read_letter = self.take(recipient, 10041)
                self.assertGreaterEqual(read_letter[7], delivery["sent_at"])
                self.assertEqual(read_letter, dict(letter) | {7: read_letter[7]})
                for operation in (0, 1):
                    request_mail(recipient, operation)
                    self.flush_commands(recipient)
            with closing(web.connect()) as database, database:
                pending = database.execute("SELECT claimed, deleted FROM global_mail WHERE guid = ?", (guid,))
                self.assertEqual(tuple(pending.fetchone()), (0, 0))
                database.execute("DELETE FROM global_bag WHERE character_id = ?", (role,))
                database.execute("""
                    CREATE TRIGGER ignore_mail_claim BEFORE UPDATE OF claimed ON global_mail
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as recipient:
                select(recipient, role)
                self.assertEqual(self.take(recipient, 10041), read_letter)
                request_mail(recipient, 1)
                self.assertIsNone(recipient.receive())
            with closing(web.connect()) as database, database:
                self.assertIsNone(database.execute("SELECT 1 FROM global_bag WHERE character_id = ?",
                                                   (role,)).fetchone())
                self.assertIsNone(database.execute("SELECT 1 FROM global_wallet WHERE character_id = ?",
                                                   (role,)).fetchone())
                self.assertEqual(database.execute("SELECT claimed FROM global_mail WHERE guid = ?",
                                                  (guid,)).fetchone()[0], 0)
                database.execute("DROP TRIGGER ignore_mail_claim")
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as recipient:
                select(recipient, role)
                self.assertEqual(self.take(recipient, 10041), read_letter)
                with patch.object(GameHandler, "publish_wallet", side_effect=BrokenPipeError) as publish:
                    request_mail(recipient, 1)
                    stack = dict(scalar_fields(self.take(recipient, 10408)[3]))
                    self.assertIsNone(recipient.receive())
                publish.assert_called_once_with({0: 17})
                self.assertEqual((stack[1], stack[3], stack[4]), (6000, 1, 2))

        for deleted in (False, True):
            with self.serve(bag=bag, mail=[delivery]) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as recipient:
                    self.assertEqual(select(recipient, role, bag_slots=1, silver=17), [stack])
                    if not deleted:
                        self.assertEqual(self.take(recipient, 10041), read_letter | {19: 1})
                        request_mail(recipient, 1)
                        self.flush_commands(recipient)
                        request_mail(recipient, 0)
                        self.assertEqual(self.take(recipient, 12524), {1: guid})
                    self.flush_commands(recipient)

    def test_local_voucher_credits_the_owner_once_and_replays_its_receipt(self):
        """Credit one wallet and preserve its receipt when the catalog changes.

        A repeated request returns the original receipt without changing or
        announcing the balance again. Another role cannot reuse the voucher.
        """
        code = {"code": "LAB-CREDIT-25"}
        with self.serve(vouchers={"LAB-CREDIT-25": 25}) as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            other_token, other_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as owner, self.connect(game, other_ticket) as other:
                roles = []
                for client, name in ((owner, "VoucherOwner"), (other, "VoucherOther")):
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role)
                    client.send(10276, integer(1, 1))
                    self.assertEqual(self.take(client, 12432), {1: role, 51: 0})
                    roles.append(role)
                owner_id, other_id = roles
                path = f"/characters/{owner_id}/wallet/vouchers"
                for bearer, expected in ((None, (401, {"error": "session_required"})),
                                         (other_token, (404, {"error": "character_not_found"}))):
                    with self.subTest(bearer=bearer is not None):
                        self.assertEqual(request(web.server_port, "POST", path, bearer, code), expected)

                receipt = {"character_id": owner_id, "currency": "bound_ingots", "amount": 25, "balance_after": 25}
                self.assertEqual(request(web.server_port, "POST", path, token, code), (200, receipt))
                self.assertEqual(self.take(owner, 12432), {1: owner_id, 51: 25})
                self.assertEqual(request(web.server_port, "POST", path, token, code), (200, receipt))
                self.flush_commands(owner)
                self.assertEqual(request(web.server_port, "POST", f"/characters/{other_id}/wallet/vouchers",
                                         other_token, code), (404, {"error": "voucher_not_available"}))
                self.flush_commands(other)

        with self.serve(vouchers={}) as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as owner:
                self.take(owner, 10003)
                owner.send(11271, integer(1, owner_id))
                self.assertEqual(self.take(owner, 12354), {1: 0, 2: owner_id})
                self.read_scene(owner, owner_id)
                owner.send(10276, integer(1, 1))
                self.assertEqual(self.take(owner, 12432), {1: owner_id, 51: 25})
                self.assertEqual(request(web.server_port, "POST", path, token, code), (200, receipt))
                self.flush_commands(owner)

    def test_local_voucher_does_not_spend_a_code_when_the_wallet_is_full(self):
        """Keep a voucher available if its credit exceeds the balance limit."""
        limit = 2**63 - 1
        with self.serve(vouchers={"LIMIT": limit, "EXTRA": 1}) as (web, game):
            members = []
            for key, name in ((TEST_KEY, "AtLimit"), (OTHER_KEY, "BelowLimit")):
                bearer, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role)
                members.append((bearer, role))
            (full_token, full_role), (other_token, other_role) = members
            full_path = f"/characters/{full_role}/wallet/vouchers"
            self.assertEqual(request(web.server_port, "POST", full_path, full_token, {"code": "LIMIT"})[0], 200)
            self.assertEqual(request(web.server_port, "POST", full_path, full_token, {"code": "EXTRA"}),
                             (409, {"error": "wallet_balance_limit"}))
            code_receipt = {"character_id": other_role, "currency": "bound_ingots", "amount": 1,
                            "balance_after": 1}
            other_path = f"/characters/{other_role}/wallet/vouchers"
            self.assertEqual(request(web.server_port, "POST", other_path, other_token, {"code": "EXTRA"}),
                             (200, code_receipt))
            status, replay = request(web.server_port, "POST", full_path, full_token, {"code": "LIMIT"})
            self.assertEqual((status, replay["balance_after"]), (200, limit))

    def test_test_recharge_cancels_or_credits_once_across_restart(self):
        """Keep local test purchase state and the wallet in the same transaction."""
        catalog = {"trial-pack": 17}

        def purchase(web, token, role, action, order, product=None):
            """Post a test order action as the requested local account."""
            body = {"action": action, "order_id": order}
            if product is not None:
                body["product"] = product
            return request(web.server_port, "POST", f"/characters/{role}/wallet/test-recharges", token, body)

        pending = {"order_id": "later", "product": "trial-pack", "amount": 17, "state": "pending"}
        cancelled = pending | {"order_id": "cancel", "state": "cancelled"}
        confirmed = pending | {"state": "confirmed", "balance_after": 17}
        with self.serve() as (web, _):
            token, _ = self.ticket(web, TEST_KEY)
            self.assertEqual(purchase(web, token, 1, "start", "later", "trial-pack")[0], 404)

        with self.serve(game_factory=partial(GlobalGameServer, test_recharges=catalog)) as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TrialCredit")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432), {1: role, 51: 0})
                self.assertEqual(purchase(web, other, role, "start", "later", "trial-pack")[0], 404)
                self.assertEqual(purchase(web, token, role, "confirm", "missing")[0], 404)
                self.assertEqual(purchase(web, token, role, "start", "cancel", "trial-pack")[0], 200)
                self.assertEqual(purchase(web, token, role, "cancel", "cancel"), (200, cancelled))
                self.assertEqual(purchase(web, token, role, "confirm", "cancel")[0], 409)
                self.assertEqual(purchase(web, token, role, "start", "later", "trial-pack"), (200, pending))
                self.assertEqual(purchase(web, token, role, "start", "later", "another-pack")[0], 409)
                self.flush_commands(client)

        with self.serve(game_factory=partial(GlobalGameServer, test_recharges={})) as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432), {1: role, 51: 0})
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER skip_test_checkout BEFORE UPDATE ON lab_test_recharges
                        WHEN NEW.state = 'confirmed' BEGIN SELECT RAISE(IGNORE); END
                    """)
                self.assertEqual(purchase(web, token, role, "confirm", "later")[0], 503)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER skip_test_checkout")
                self.assertEqual(purchase(web, token, role, "start", "later", "trial-pack"), (200, pending))
                self.assertEqual(purchase(web, token, role, "confirm", "later"), (200, confirmed))
                self.assertEqual(self.take(client, 12432), {1: role, 51: 17})
                self.assertEqual(purchase(web, token, role, "confirm", "later"), (200, confirmed))
                self.assertEqual(purchase(web, token, role, "cancel", "later")[0], 409)
                self.assertEqual(purchase(web, token, role, "confirm", "cancel")[0], 409)
                self.flush_commands(client)

    def test_authored_bid_settlement_escrows_one_item_and_retries_failed_delivery(self):
        """Settle one authored sale and recover the same delivery after restart."""
        item = 820701
        bag = {"slots": 2, "items": {str(item): {"bound": False, "max_stack": 5}}}
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, test_bid_credits=100))

        def action(web, participant, name, **fields):
            """Post one action on the selected participant's test bid route."""
            token, role = participant
            return request(web.server_port, "POST", f"/characters/{role}/auction/test-bids", token,
                           {"action": name, **fields})

        def inventory(web, role):
            """Read the persisted synthetic item's GUID and quantity for a role."""
            with closing(web.connect()) as database:
                return [tuple(row) for row in database.execute("""
                    SELECT guid, quantity FROM global_bag WHERE character_id = ? AND item_id = ? ORDER BY guid
                """, (role, item))]

        with serve() as (web, game):
            web.clock = lambda: 10_000
            participants = []
            for key, name in ((TEST_KEY, "ParcelMaker"), (OTHER_KEY, "ParcelCollector")):
                token, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role)
                participants.append((token, role))
            seller, bidder = participants
            self.assertTrue(game.grant_item("local", seller[1], item, 2))
            (guid, _), = inventory(web, seller[1])
            self.assertEqual(action(web, bidder, "create", expires_at=10_050, item_guid=guid)[0], 404)
            status, state = action(web, seller, "create", expires_at=10_050, item_guid=guid)
            self.assertEqual(status, 200, state)
            lot = state["lot_id"]
            self.assertEqual(inventory(web, seller[1]), [(guid, 1)])
            self.assertEqual(action(web, bidder, "bid", lot_id=lot, amount=40),
                             (200, {"lot_id": lot, "amount": 40, "balance_after": 60}))
            self.assertEqual(action(web, bidder, "close", lot_id=lot), (200, {"lot_id": lot, "closed": False}))
            active = action(web, bidder, "read", lot_id=lot)
            with closing(web.connect()) as database, database:
                database.execute(f"""
                    CREATE TRIGGER skip_bid_delivery BEFORE INSERT ON global_bag
                    WHEN NEW.character_id = {bidder[1]} AND NEW.item_id = {item} BEGIN SELECT RAISE(IGNORE); END
                """)

        with serve() as (web, _):
            web.clock = lambda: 10_050
            seller = (self.ticket(web, TEST_KEY)[0], seller[1])
            bidder = (self.ticket(web, OTHER_KEY)[0], bidder[1])
            self.assertEqual(action(web, bidder, "close", lot_id=lot), (503, {"error": "storage_unavailable"}))
            self.assertEqual(action(web, bidder, "read", lot_id=lot), (503, {"error": "storage_unavailable"}))
            self.assertEqual(action(web, seller, "balance"), (200, {"available": 100}))
            self.assertEqual(action(web, bidder, "balance"), (200, {"available": 60}))
            self.assertEqual(inventory(web, bidder[1]), [])
            with closing(web.connect()) as database, database:
                held = database.execute("""
                    SELECT bidder_id, amount, closed_at FROM lab_auction_bid_lots WHERE id = ?
                """, (lot,)).fetchone()
                self.assertEqual(tuple(held), tuple(active[1][key] for key in ("bidder_id", "amount", "closed_at")))
                database.execute("DROP TRIGGER skip_bid_delivery")
            boundary = Barrier(2)

            def read(participant):
                """Observe the expired lot from a separate live account."""
                boundary.wait(timeout=5)
                return action(web, participant, "read", lot_id=lot)

            with ThreadPoolExecutor(max_workers=2) as workers:
                settled, parallel = workers.map(read, (seller, bidder))
            self.assertEqual(settled, parallel)
            self.assertEqual((settled[0], settled[1]["closed_at"]), (200, 10_050))
            self.assertEqual(settled[1]["delivery"], {"item_id": item, "recipient_id": bidder[1], "price": 40})
            delivered = inventory(web, bidder[1])
            self.assertEqual([quantity for _, quantity in delivered], [1])

        with serve() as (web, _):
            web.clock = lambda: 10_051
            seller = (self.ticket(web, TEST_KEY)[0], seller[1])
            bidder = (self.ticket(web, OTHER_KEY)[0], bidder[1])
            self.assertEqual(action(web, seller, "close", lot_id=lot), (200, {"lot_id": lot, "closed": False}))
            self.assertEqual(action(web, seller, "read", lot_id=lot), settled)
            self.assertEqual(action(web, seller, "balance"), (200, {"available": 140}))
            self.assertEqual(action(web, bidder, "balance"), (200, {"available": 60}))
            self.assertEqual(inventory(web, bidder[1]), delivered)
            self.assertEqual(inventory(web, seller[1]), [(guid, 1)])
            path = f"/characters/{bidder[1]}/inventory"
            status, received = request(web.server_port, "GET", path, bidder[0])
            self.assertEqual(status, 200)
            self.assertEqual([(stack["item_id"], stack["quantity"]) for stack in received["items"]], [(item, 1)])
            self.assertEqual(request(web.server_port, "GET", path, seller[0])[0], 404)

    def test_authored_guild_bid_requires_current_roles_and_settles_after_both_leave(self):
        """Keep guild access separate from settlement of credits and held items."""
        item = 820702
        bag = {"slots": 3, "items": {str(item): {"bound": False, "max_stack": 5}}}
        accounts = ACCOUNTS | {"third": "third-guild-bid-fixture-key-only"}
        serve = partial(self.serve, bag=bag, accounts=accounts, game_factory=partial(GlobalGameServer,
                                                                                    test_bid_credits=100))

        def action(web, participant, name, **fields):
            token, role_id = participant
            return request(web.server_port, "POST", f"/characters/{role_id}/auction/test-bids", token,
                           {"action": name, **fields})

        def select(web, token, role_id):
            status, state = request(web.server_port, "POST", "/world/enter", token,
                                    {"character_id": role_id, "locale": "EN"})
            self.assertEqual(status, 200, state)
            return token, role_id

        def guild(web, participant, action, **fields):
            return request(web.server_port, "POST", "/world/guild", participant[0], {"action": action, **fields})

        unavailable = (404, {"error": "auction_lot_unavailable"})
        with serve() as (web, game):
            web.clock = lambda: 10_000
            seller_id, bidder_id, sibling_id, outsider_id = (
                game.create_role(account, name, {2: 0, 3: 1}, ())["id"]
                for account, name in (("local", "Aster Seller"), ("second", "Birch Bidder"),
                                      ("second", "Birch Observer"), ("third", "Cairn Observer"))
            )
            seller = select(web, self.ticket(web, TEST_KEY)[0], seller_id)
            bidder = select(web, self.ticket(web, OTHER_KEY)[0], bidder_id)
            outsider = select(web, self.ticket(web, accounts["third"])[0], outsider_id)
            self.assertEqual(action(web, seller, "create", expires_at=10_050, guild_only=True),
                             (403, {"error": "guild_membership_required"}))
            _, created = guild(web, seller, "create", name="Aster Workshop")
            guild_id = created["guild"]["id"]
            self.assertEqual(guild(web, seller, "invite", target=bidder_id)[0], 200)
            self.assertEqual(guild(web, bidder, "accept", guild_id=guild_id)[0], 200)
            self.assertEqual(guild(web, outsider, "create", name="Cairn Studio")[0], 200)
            self.assertTrue(game.grant_item("local", seller_id, item, 2))
            _, inventory = request(web.server_port, "GET", f"/characters/{seller_id}/inventory", seller[0])
            stack, = inventory["items"]
            lots = []
            for value in (40, 10):
                code, created = action(web, seller, "create", expires_at=10_050, item_guid=stack["guid"], guild_only=True)
                self.assertEqual(code, 200, created)
                lot_id = created["lot_id"]
                lots.append(lot_id)
                self.assertEqual(action(web, bidder, "read", lot_id=lot_id)[1]["guild_id"], guild_id)
                self.assertEqual(action(web, bidder, "bid", lot_id=lot_id, amount=value)[0], 200)
            sold, cancelled = lots
            sibling = select(web, bidder[0], sibling_id)
            for viewer in (outsider, sibling, bidder):
                self.assertEqual(action(web, viewer, "read", lot_id=sold), unavailable)
                self.assertEqual(action(web, viewer, "bid", lot_id=sold, amount=50), unavailable)
            self.assertEqual(action(web, sibling, "balance"), (200, {"available": 100}))
            self.assertEqual(action(web, outsider, "balance"), (200, {"available": 100}))

            select(web, bidder[0], bidder_id)
            self.assertEqual(guild(web, bidder, "leave")[0], 200)
            self.assertEqual(action(web, bidder, "bid", lot_id=sold, amount=50), unavailable)
            self.assertEqual(action(web, bidder, "balance"), (200, {"available": 50}))
            self.assertEqual(guild(web, seller, "leave")[0], 200)
            self.assertEqual(action(web, seller, "close", lot_id=cancelled), (200, {"lot_id": cancelled, "closed": True}))
            self.assertEqual(action(web, bidder, "balance"), (200, {"available": 60}))

        with serve() as (web, _):
            web.clock = lambda: 10_050
            seller = select(web, self.ticket(web, TEST_KEY)[0], seller_id)
            bidder = select(web, self.ticket(web, OTHER_KEY)[0], bidder_id)
            outsider = select(web, self.ticket(web, accounts["third"])[0], outsider_id)
            self.assertEqual(action(web, outsider, "close", lot_id=sold), (200, {"lot_id": sold, "closed": False}))
            self.assertEqual(action(web, outsider, "read", lot_id=sold), unavailable)
            self.assertEqual(action(web, seller, "balance"), (200, {"available": 100}))
            status, settled = action(web, seller, "read", lot_id=sold)
            self.assertEqual((status, settled["closed_at"], settled["guild_id"]), (200, 10_050, guild_id))
            self.assertEqual(settled["delivery"], {"item_id": item, "recipient_id": bidder_id, "price": 40})
            self.assertEqual(action(web, seller, "read", lot_id=sold), (200, settled))
            self.assertEqual(action(web, seller, "balance"), (200, {"available": 140}))
            self.assertEqual(action(web, bidder, "balance"), (200, {"available": 60}))
            status, delivered = request(web.server_port, "GET", f"/characters/{bidder_id}/inventory", bidder[0])
            self.assertEqual(status, 200)
            self.assertEqual([(stack["item_id"], stack["quantity"]) for stack in delivered["items"]], [(item, 1)])

    def test_authored_auction_bids_use_private_test_credits_and_release_holds_after_restart(self):
        """Use the local bid endpoint without mixing its balance with the game wallet."""
        third_key = "third-synthetic-auction-test-role-key"
        accounts = ACCOUNTS | {"third": third_key}
        serve = partial(self.serve, accounts=accounts, game_factory=partial(GlobalGameServer, test_bid_credits=100))

        def action(web, token, role, name, **fields):
            """Post a synthetic bid action for one authenticated role."""
            route = f"/characters/{role}/auction/test-bids"
            return request(web.server_port, "POST", route, token, {"action": name, **fields})

        with self.serve() as (web, _):
            token, _ = self.ticket(web, TEST_KEY)
            self.assertEqual(action(web, token, 1, "balance")[0], 404)

        with serve() as (web, game):
            web.clock = lambda: 10_000
            roles = []
            for key, name in ((TEST_KEY, "BidSeller"), (OTHER_KEY, "BidFirst"), (third_key, "BidSecond")):
                token, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role)
                roles.append((token, role))
            seller, first, second = roles
            self.assertEqual(action(web, first[0], seller[1], "balance")[0], 404)
            status, created = action(web, *seller, "create", expires_at=10_050)
            self.assertEqual(status, 200, created)
            lot = created["lot_id"]
            self.assertEqual(action(web, *seller, "bid", lot_id=lot, amount=40)[0], 409)
            self.assertEqual(action(web, *first, "bid", lot_id=lot, amount=40),
                             (200, {"lot_id": lot, "amount": 40, "balance_after": 60}))
            self.assertEqual(action(web, *second, "bid", lot_id=lot, amount=70),
                             (200, {"lot_id": lot, "amount": 70, "balance_after": 30}))
            self.assertEqual(action(web, *first, "balance"), (200, {"available": 100}))
            self.assertEqual(action(web, *second, "close", lot_id=lot), (200, {"lot_id": lot, "closed": False}))
            status, state = action(web, *first, "read", lot_id=lot)
            self.assertEqual((status, state["bidder_id"], state["amount"]), (200, second[1], 70))
            self.assertNotIn("balance_after", state)

        with serve() as (web, _):
            web.clock = lambda: 10_050
            token, _ = self.ticket(web, OTHER_KEY)
            second_token, _ = self.ticket(web, third_key)
            self.assertEqual(action(web, second_token, second[1], "balance"), (200, {"available": 30}))
            status, state = action(web, token, first[1], "read", lot_id=lot)
            self.assertEqual((status, state["closed_at"], state["bidder_id"], state["amount"]), (200, 10_050, None, 0))
            self.assertEqual(action(web, token, first[1], "close", lot_id=lot), (200, {"lot_id": lot, "closed": False}))
            self.assertEqual(action(web, second_token, second[1], "balance"), (200, {"available": 100}))
            with closing(web.connect()) as database:
                currencies = {row[0] for row in database.execute("SELECT DISTINCT currency_type FROM global_wallet")}
                self.assertEqual(currencies, {-1})

    def test_bound_ingot_delivery_updates_only_the_bound_wallet_and_survives_restart(self):
        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "MarketPayout")
                self.read_scene(client, role)

        delivery = {"guid": 910002, "role_id": role, "writer": "Riverside Market", "content": "Sale proceeds",
                    "sent_at": int(time()) - 1, "bound_ingots": 37}
        for restart in (False, True):
            with self.serve(mail=[] if restart else [delivery]) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.read_scene(client, role, config={587: 0, 2147: 1})
                    client.send(10276, integer(1, 1))
                    self.assertEqual(self.take(client, 12432), {1: role, 10: 0, 51: 37 if restart else 0})
                    letter = self.take(client, 10041)
                    self.assertEqual((letter[12], letter[19]), (37, int(restart)))
                    self.assertNotIn(9, letter)
                    request = integer(1, 1) + integer(2, delivery["guid"])
                    client.send(10210, request)
                    if not restart:
                        self.assertEqual(self.take(client, 12432), {1: role, 51: 37})
                        self.assertEqual(self.take(client, 10041), letter | {19: 1})
                        client.send(10210, request)
                    self.flush_commands(client)

    def test_mail_batch_delete_rolls_back_if_one_deletion_is_skipped(self):
        """Restore the selected letters on failed deletion and accept retry once."""
        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "BatchDeleteOwner")
                self.read_scene(client, role)

        first, blocked, untouched = 910010, 910011, 910012
        sent_at = int(time()) - 1
        deliveries = [{"guid": guid, "role_id": role, "writer": "Supply", "content": f"Notice {guid}",
                       "sent_at": sent_at} for guid in (first, blocked, untouched)]
        delete = integer(1, 0) + integer(2, first) + integer(2, blocked)

        def reenter(client, count):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, config={587: 0, 2147: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 12432)
            return [self.take(client, 10041) for _ in range(count)]

        with self.serve(mail=deliveries) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                original = reenter(client, 3)
                self.assertEqual([letter[1] for letter in original], [untouched, blocked, first])
                with closing(web.connect()) as database:
                    database.execute(f"""
                        CREATE TRIGGER ignore_selected_deletion BEFORE UPDATE OF deleted ON global_mail
                        WHEN OLD.guid = {blocked}
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(10210, delete)
                self.assertIsNone(client.receive())
            with closing(web.connect()) as database:
                self.assertEqual([tuple(row) for row in database.execute(
                    "SELECT guid, deleted FROM global_mail ORDER BY guid"
                )], [(first, 0), (blocked, 0), (untouched, 0)])
                database.execute("DROP TRIGGER ignore_selected_deletion")

        for retry in (True, False):
            with self.serve(mail=deliveries) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.assertEqual(reenter(client, 3 if retry else 1), original if retry else original[:1])
                    client.send(10210, delete)
                    if retry:
                        self.assertEqual([self.take(client, 12524) for _ in range(2)], [{1: first}, {1: blocked}])
                    self.flush_commands(client)

    def test_mail_favorite_toggles_for_the_owner_and_survives_restart(self):
        with self.serve() as (web, game):
            roles = []
            for key, name in ((TEST_KEY, "FavoriteOwner"), (OTHER_KEY, "FavoriteOther")):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role)
                    roles.append(role)
        owner, other = roles
        guid = 910003
        delivery = {"guid": guid, "role_id": owner, "writer": "Supply", "content": "Keep this notice.",
                    "sent_at": int(time()) - 1}
        toggle = integer(1, 3) + integer(2, guid)

        def reenter(client, role):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, config={587: 0, 2147: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 12432)

        for expected, next_value in ((0, 1), (1, 0), (0, None)):
            with self.serve(mail=[delivery]) as (web, game):
                if expected == 0 and next_value == 1:
                    _, ticket = self.ticket(web, OTHER_KEY)
                    with self.connect(game, ticket) as client:
                        reenter(client, other)
                        client.send(10210, toggle)
                        self.flush_commands(client)
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    reenter(client, owner)
                    letter = self.take(client, 10041)
                    self.assertEqual((letter[1], letter[6], letter[20]), (guid, owner, expected))
                    if next_value is not None:
                        client.send(10210, toggle)
                        self.assertEqual(self.take(client, 10041), letter | {20: next_value})
                    self.flush_commands(client)

    def test_mail_batch_read_and_favorite_preserve_both_letters_when_a_write_is_skipped(self):
        """Restore the selected letters together if one mailbox flag cannot be saved."""
        with self.serve() as (web, game):
            with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "MailboxFlags")
                self.read_scene(client, role)
        sent_at = int(time()) - 1
        guids = (910004, 910005)
        deliveries = [{"guid": guid, "role_id": role, "writer": "Supply", "content": "Mailbox check.",
                       "sent_at": sent_at} for guid in guids]

        def reenter(client):
            """Enter the existing role and read both complete mailbox messages."""
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, config={587: 0, 2147: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 12432)
            return {letter[1]: letter for letter in (self.take(client, 10041), self.take(client, 10041))}

        def saved_flags(web):
            """Read both persisted flags in delivery order."""
            with closing(web.connect()) as database:
                return [tuple(row) for row in database.execute(
                    "SELECT read_at, favorite FROM global_mail WHERE role_id = ? ORDER BY guid", (role,),
                )]

        for operation, column, tag in ((2, "read_at", 7), (3, "favorite", 20)):
            with self.subTest(operation=operation):
                request = integer(1, operation) + b"".join(integer(2, guid) for guid in guids)
                with self.serve(mail=deliveries) as (web, game):
                    with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                        original = reenter(client)
                        before = saved_flags(web)
                        with closing(web.connect()) as database:
                            database.execute(f"""
                                CREATE TRIGGER skip_mail_flag BEFORE UPDATE OF {column} ON global_mail
                                WHEN OLD.guid = {guids[1]}
                                BEGIN SELECT RAISE(IGNORE); END
                            """)
                        try:
                            client.send(10210, request)
                            reply = client.receive_before_disconnect()
                            self.assertEqual((reply[0] if reply is not None else None, saved_flags(web)),
                                             (None, before))
                        finally:
                            with closing(web.connect()) as database:
                                database.execute("DROP TRIGGER skip_mail_flag")

                with self.serve(mail=deliveries) as (web, game):
                    with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                        self.assertEqual(reenter(client), original)
                        client.send(10210, request)
                        updates = [self.take(client, 10041) for _ in guids]
                        self.assertEqual([update[1] for update in updates], list(guids))
                        for update in updates:
                            if operation == 2:
                                self.assertGreater(update[tag], sent_at)
                            else:
                                self.assertEqual(update[tag], 1)
                            self.assertEqual(update, original[update[1]] | {tag: update[tag]})
                        self.flush_commands(client)

                with self.serve(mail=deliveries) as (web, game):
                    with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                        self.assertEqual(reenter(client), {update[1]: update for update in updates})

    def test_native_auction_history_reads_only_the_selected_roles_completed_local_sales(self):
        bag = {"slots": 2, "items": {"2245": {"max_stack": 10, "bound": False}}}
        auction = {
            "items": [2245], "starting_silver": 100, "max_lots": 1,
            "base_min": 10, "base_max": 50, "buyout_min": 20, "buyout_max": 100,
            "fee_rate": 3, "max_fee": 22, "step_percent": 5, "presentation_seconds": 90,
            "buyout_starting_balance": 75,
        }
        third_key = "private-local-auction-history-test-key"
        accounts = ACCOUNTS | {"third": third_key}
        keys = (TEST_KEY, OTHER_KEY, third_key)
        scene_config = {485: 1, 587: 0, 2147: 1}
        now = 1796700000

        def acknowledge(client):
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            self.take(client, 12432)

        def history(client, entries):
            client.send(11627)
            client.send(1)
            fields = [
                (field, value) for kind, other, name, price, when in entries
                for field, value in ((1, kind), (2, other), (3, name), (4, price), (5, 2245), (7, when))
            ]
            self.assertEqual(self.take(client, 12867, repeated=True), fields)
            self.assertEqual(self.take(client, 2), {})

        with self.serve(bag=bag, auction=auction, accounts=accounts) as (web, game), ExitStack() as stack:
            clients, roles = [], []
            for key, name in zip(keys, ("RecordA", "RecordB", "RecordOther")):
                _, ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, name)
                self.read_scene(client, role, config=scene_config)
                client.send(11627)
                self.flush_commands(client)
                acknowledge(client)
                clients.append(client)
                roles.append(role)

            a, b, outsider = clients
            role_a, role_b, role_c = roles
            history(outsider, [])

            with closing(web.connect()) as database, database:
                for guid, seller, buyer, price, when in (
                    (21, role_a, role_b, 30, now + 2),
                    (22, role_b, role_a, 25, now + 1),
                    (23, role_b, role_c, 60, now + 3),
                    (24, role_a, None, 45, now + 4),
                ):
                    lot = database.execute("""
                        INSERT INTO global_auction_lots
                            (owner_id, source_guid, item_id, quantity, base_price, buyout_price, listed_at, presented_until)
                        VALUES (?, ?, 2245, 2, 10, ?, ?, ?)
                    """, (seller, guid, price, now, now + 90)).lastrowid
                    if buyer is not None:
                        database.execute("""
                            INSERT INTO lab_auction_sales (lot_id, buyer_id, price, balance_after, purchased_at)
                            VALUES (?, ?, ?, ?, ?)
                        """, (lot, buyer, price, 75 - price, when))

            a.send(11627, integer(1, role_c))
            self.flush_commands(a)
            own = [(1, role_b, b"RecordB", 25, now + 1), (3, role_b, b"RecordB", 30, now + 2)]
            history(a, own)
            history(b, [(3, role_a, b"RecordA", 25, now + 1), (1, role_a, b"RecordA", 30, now + 2),
                        (3, role_c, b"RecordOther", 60, now + 3)])
            history(outsider, [(1, role_b, b"RecordB", 60, now + 3)])

        with self.serve(bag=bag, auction=auction, accounts=accounts) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role_a))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role_a})
                self.read_scene(client, role_a, config=scene_config)
                acknowledge(client)
                history(client, own)

    def test_local_auction_buyout_settles_one_concurrent_purchase_and_replays_its_receipt(self):
        """Restore one fixed-price sale and its history for both owners."""
        bag = {"slots": 2, "items": {"2245": {"max_stack": 10, "bound": False}}}
        auction = {
            "items": [2245], "starting_silver": 100, "max_lots": 1,
            "base_min": 10, "base_max": 50, "buyout_min": 20, "buyout_max": 100,
            "fee_rate": 3, "max_fee": 22, "step_percent": 5, "presentation_seconds": 90,
            "buyout_starting_balance": 75,
        }
        third_key = "auction-third-account-key-used-by-this-test"
        keys = (TEST_KEY, OTHER_KEY, third_key)
        accounts = ACCOUNTS | {"third": third_key}
        scene_config = {485: 1, 587: 0, 2147: 1}

        with self.serve(bag=bag, auction=auction, accounts=accounts) as (web, game), ExitStack() as connections:
            members = []
            for key, name in zip(keys, ("SellingRole", "BuyerNorth", "BuyerWest")):
                token, ticket = self.ticket(web, key)
                client = connections.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, name)
                self.read_scene(client, role, config=scene_config)
                if key == TEST_KEY:
                    seller = client
                    seller.send(10276, integer(1, 1))
                    self.take(seller, 11606)
                    self.assertEqual(self.take(seller, 12432), {1: role, 10: 100, 12: 75, 51: 0})
                    self.assertTrue(game.grant_item("local", role, 2245, 2))
                    guid = dict(scalar_fields(self.take(seller, 10408)[3]))[2]
                    seller.send(12061, integer(1, guid) + integer(2, 10) + integer(3, 30))
                    self.take(seller, 10408)
                    self.assertEqual(self.take(seller, 12432), {1: role, 10: 78})
                    self.assertEqual(self.take(seller, 12530), {1: 1, 2: 1})
                    listing = self.take(seller, 12276)[1]
                    lot = dict(scalar_fields(listing))[1]
                members.append((token, role))

            body = {"lot_id": lot, "price": 30}
            paths = [f"/characters/{role}/auction/buyout" for _, role in members]
            history_paths = [f"/characters/{role}/auction/history" for _, role in members]
            for path, (token, _) in zip(history_paths, members):
                self.assertEqual(request(web.server_port, "GET", path, token), (200, {"sales": []}))
            self.assertEqual(request(web.server_port, "GET", history_paths[0]), (401, {"error": "session_required"}))
            self.assertEqual(request(web.server_port, "POST", paths[0], members[0][0], body),
                             (409, {"error": "own_auction_lot"}))
            self.assertEqual(request(web.server_port, "POST", paths[1], members[1][0], body | {"price": 29}),
                             (409, {"error": "auction_price_changed"}))
            now = int(web.clock())
            web.clock = lambda: now + auction["presentation_seconds"] + 1
            self.assertEqual(request(web.server_port, "POST", paths[1], members[1][0], body),
                             (404, {"error": "auction_lot_unavailable"}))
            web.clock = lambda: now
            barrier = Barrier(2)

            def buy(index):
                """Send the quoted purchase from one of the eligible buyers."""
                barrier.wait(timeout=5)
                return request(web.server_port, "POST", paths[index], members[index][0], body)

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(buy, (1, 2)))
            self.assertEqual(sorted(status for status, _ in results), [200, 404])
            winner = 1 if results[0][0] == 200 else 2
            receipt = results[winner - 1][1]
            self.assertEqual((receipt["lot_id"], receipt["character_id"], receipt["price"],
                              receipt["balance_after"]), (lot, members[winner][1], 30, 45))
            self.assertEqual(self.take(seller, 12432), {1: members[0][1], 12: 105})
            entry = {"lot_id": lot, "item_id": 2245, "quantity": 2, "price": 30,
                     "currency": "yuanbao", "purchased_at": now}
            histories = [{"sales": []} for _ in members]
            histories[0] = {"sales": [entry | {"side": "seller"}]}
            histories[winner] = {"sales": [entry | {"side": "buyer"}]}
            for path, (token, _), expected in zip(history_paths, members, histories):
                self.assertEqual(request(web.server_port, "GET", path, token), (200, expected))
            for index in (0, winner):
                self.assertEqual(request(web.server_port, "GET", history_paths[index], members[3 - winner][0]),
                                 (404, {"error": "character_not_found"}))
            self.assertEqual(request(web.server_port, "POST", paths[winner], members[winner][0], body), (200, receipt))
            self.flush_commands(seller)

        with self.serve(bag=bag, auction=auction, accounts=accounts) as (web, game):
            for index, key in enumerate(keys):
                token, ticket = self.ticket(web, key)
                _, role = members[index]
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                    self.read_scene(client, role, config=scene_config)
                    client.send(10276, integer(1, 1))
                    self.take(client, 11606)
                    balances = self.take(client, 12432)
                    self.assertEqual(balances[12], 105 if index == 0 else (45 if index == winner else 75))
                    if index == winner:
                        mail = self.take(client, 10041)
                        attachment = dict(scalar_fields(mail[16]))
                        self.assertEqual((mail[1], attachment[1], attachment[4]), (receipt["mail_guid"], 2245, 2))
                        claim = integer(1, 1) + integer(2, mail[1])
                        client.send(10210, claim)
                        stack = dict(scalar_fields(self.take(client, 10408)[3]))
                        self.assertEqual((stack[1], stack[4]), (2245, 2))
                        self.assertEqual(self.take(client, 10041)[19], 1)
                        self.assertEqual(request(web.server_port, "POST", paths[index], token, body), (200, receipt))
                    elif index == 0:
                        client.send(10280, integer(1, lot))
                    self.assertEqual(request(web.server_port, "GET", history_paths[index], token),
                                     (200, histories[index]))
                    self.flush_commands(client)
                    client.send(11944, integer(1, 0) + integer(2, 4) + integer(4, 100))
                    self.assertEqual(self.take(client, 10892)[19], 0)

    def test_native_world_auction_buyout_settles_only_the_displayed_fixed_price(self):
        """Settle one displayed quote for two competing native buyers."""
        item = 78031
        bag = {"slots": 2, "items": {str(item): {"max_stack": 10, "bound": False}}}
        auction = {
            "items": [item], "starting_silver": 100, "max_lots": 1,
            "base_min": 10, "base_max": 50, "buyout_min": 20, "buyout_max": 100,
            "fee_rate": 3, "max_fee": 22, "step_percent": 5, "presentation_seconds": 90,
            "buyout_starting_balance": 75,
        }
        config = {485: 1, 587: 0, 2147: 1}
        look = integer(1, 0) + integer(2, 4) + integer(4, 100)
        third_key = "third-account-test-key-for-native-auction"
        keys = (TEST_KEY, OTHER_KEY, third_key)
        accounts = ACCOUNTS | {"third": third_key}
        with self.serve(bag=bag, auction=auction, accounts=accounts) as (web, game), ExitStack() as stack:
            clients = []
            roles = []
            for key, name in zip(keys, ("FixedSeller", "FixedBuyer", "FixedRival")):
                _, ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                clients.append(client)
                self.take(client, 10003)
                role = self.create(client, name)
                roles.append(role)
                self.read_scene(client, role, config=config)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432)[12], 75)
            seller, buyer, rival = clients
            seller_role = roles[0]
            self.assertTrue(game.grant_item("local", seller_role, item, 2))
            stack_id = dict(scalar_fields(self.take(seller, 10408)[3]))[2]
            seller.send(12061, integer(1, stack_id) + integer(2, 10) + integer(3, 30))
            self.take(seller, 10408)
            self.take(seller, 12432)
            self.take(seller, 12530)
            self.take(seller, 12276)
            buyer.send(11944, look)
            displayed = self.take(buyer, 10892)
            self.assertEqual(displayed[19], 1)
            listing = dict(scalar_fields(displayed[18]))
            lot_id, price = listing[1], listing[7]
            self.assertEqual(dict(scalar_fields(listing[4]))[1], item)
            rival.send(11944, look)
            other_display = self.take(rival, 10892)
            self.assertEqual(other_display[19], 1)
            other_lot = dict(scalar_fields(other_display[18]))
            self.assertEqual((other_lot[1], other_lot[7], dict(scalar_fields(other_lot[4]))[1]),
                             (lot_id, price, item))

            def quote(*, mode=1, amount=price, item_id=item):
                return integer(1, mode) + integer(2, lot_id) + integer(3, amount) + integer(5, item_id)

            seller.send(12500, quote())
            for payload in (quote(amount=price - 1), quote(item_id=item + 1), quote(mode=2),
                            quote() + integer(4, 0), quote() + integer(3, price)):
                buyer.send(12500, payload)
            self.flush_commands(seller)
            self.flush_commands(buyer)
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT count(*) FROM lab_auction_sales").fetchone()[0], 0)

            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_buyout_receipt BEFORE INSERT ON lab_auction_sales
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            buyer.send(12500, quote())
            self.flush_commands(buyer)
            self.flush_commands(seller)
            with closing(web.connect()) as database, database:
                self.assertEqual(database.execute("SELECT count(*) FROM lab_auction_sales").fetchone()[0], 0)
                database.execute("DROP TRIGGER skip_buyout_receipt")

            barrier = Barrier(2)
            settle = game.buy_out_auction

            def settle_together(*args, **kwargs):
                """Wait for both native handlers before starting either settlement."""
                barrier.wait(timeout=3)
                return settle(*args, **kwargs)

            with patch.object(game, "buy_out_auction", new=settle_together):
                buyer.send(12500, quote())
                rival.send(12500, quote())
                self.assertEqual(self.take(seller, 12432), {1: seller_role, 12: 105})
            with closing(web.connect()) as database:
                (sale,) = database.execute("SELECT buyer_id, price FROM lab_auction_sales").fetchall()
                winner_role, saved_price = sale
            self.assertIn(winner_role, roles[1:])
            self.assertEqual(saved_price, price)
            winner, loser = (buyer, rival) if winner_role == roles[1] else (rival, buyer)
            self.assertEqual(self.take(winner, 12432), {1: winner_role, 12: 45})
            delivered = self.take(winner, 10041)
            attachment = dict(scalar_fields(delivered[16]))
            self.assertEqual((attachment[1], attachment[4]), (item, 2))
            self.assertEqual(self.take(winner, 10550), {1: lot_id})
            self.flush_commands(loser)
            winner.send(12500, quote())
            self.assertEqual(self.take(winner, 10550), {1: lot_id})
            self.flush_commands(winner)
            self.flush_commands(seller)
            for client in (winner, loser):
                client.send(11944, look)
                self.assertEqual(self.take(client, 10892)[19], 0)

        with self.serve(bag=bag, auction=auction, accounts=accounts) as (web, game):
            balances = {seller_role: 105, winner_role: 45}
            for key, role in zip(keys, roles):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                    self.read_scene(client, role, config=config)
                    client.send(10276, integer(1, 1))
                    self.take(client, 11606)
                    self.assertEqual(self.take(client, 12432)[12], balances.get(role, 75))
                    if role == winner_role:
                        self.assertEqual(self.take(client, 10041), delivered)
                        client.send(12500, quote())
                        self.assertEqual(self.take(client, 10550), {1: lot_id})
                    self.flush_commands(client)
            with closing(web.connect()) as database:
                (sale,) = database.execute("SELECT buyer_id, price FROM lab_auction_sales").fetchall()
                self.assertEqual(tuple(sale), (winner_role, price))

    def test_local_auction_returns_only_unsold_expired_lots_on_refresh(self):
        """Return an unsold lot at the deadline without refunding a completed sale.

        Restart after both listings, then refresh the seller's list twice.
        The unsold stack becomes one claimable letter; the seller keeps
        the previously charged fees and the proceeds of the separate sale.
        """
        from global_auction import LOT_GUID_BASE, RETURN_MAIL_GUID_BASE, list_stack
        from global_inventory import load_bag
        from global_mail import inbox

        items = (78031, 78032)
        bag = {"slots": 2, "items": {str(item): {"max_stack": 10, "bound": False} for item in items}}
        auction = {
            "items": list(items), "starting_silver": 100, "max_lots": 2,
            "base_min": 10, "base_max": 50, "buyout_min": 20, "buyout_max": 100,
            "fee_rate": 3, "max_fee": 22, "step_percent": 5, "presentation_seconds": 90,
            "buyout_starting_balance": 75,
        }
        start = 1_800_000_000
        deadline = start + auction["presentation_seconds"]
        with self.serve(bag=bag, auction=auction) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                seller = self.create(client, "AuctionSupply")
                self.read_scene(client, seller, config={485: 1, 587: 0, 2147: 1})
            buyer = game.create_role("second", "Auction Shopper", {2: 0, 3: 1}, [])["id"]
            for item in items:
                self.assertTrue(game.grant_item("local", seller, item, 2))
            with closing(web.connect()) as database, database:
                stacks = load_bag(database, seller)
                for stack in stacks.values():
                    self.assertIsNotNone(list_stack(database, game.auction, seller, stack.guid, 10, 30, start))
                sold, unsold = (row[0] for row in database.execute("SELECT id FROM global_auction_lots ORDER BY id"))
            web.clock = lambda: start + 1
            buyer_token, _ = self.ticket(web, OTHER_KEY)
            quote = {"lot_id": LOT_GUID_BASE + sold, "price": 30}
            self.assertEqual(request(web.server_port, "POST", f"/characters/{buyer}/auction/buyout", buyer_token, quote)[0], 200)

        with patch("global_game.time", return_value=deadline - 1) as clock, self.serve(bag=bag, auction=auction) as (web, game):
            web.clock = lambda: clock.return_value
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, seller))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: seller})
                self.read_scene(client, seller, config={485: 1, 587: 0, 2147: 1})
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: seller, 10: 56, 12: 105, 51: 0})
                client.send(12164, integer(1, 0))
                self.assertEqual(self.take(client, 12530), {1: 1, 2: 2})
                self.take(client, 12276)
                connect = web.connect

                def reach_deadline(statement):
                    """Advance the shared clock as the refresh starts its write transaction."""
                    if statement == "BEGIN IMMEDIATE":
                        clock.return_value = deadline

                def connect_at_deadline():
                    """Attach the deadline change to the test connection only."""
                    database = connect()
                    database.set_trace_callback(reach_deadline)
                    return database

                with patch.object(web, "connect", side_effect=connect_at_deadline):
                    client.send(12164, integer(1, 0))
                    mail = self.take(client, 10041)
                self.assertEqual((mail[1], mail[6]), (RETURN_MAIL_GUID_BASE + unsold, seller))
                attachment = dict(scalar_fields(mail[16]))
                self.assertEqual((attachment[1], attachment[4]), (items[1], 2))
                self.assertEqual(self.take(client, 12530), {1: 0, 2: 2})
                self.assertEqual(self.take(client, 12276), {})
                client.send(12164, integer(1, 0))
                self.assertEqual(self.take(client, 12530), {1: 0, 2: 2})
                self.take(client, 12276)
                claim = integer(1, 1) + integer(2, mail[1])
                client.send(10210, claim)
                returned = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((returned[1], returned[4]), (items[1], 2))
                self.assertEqual(self.take(client, 10041)[19], 1)
                client.send(10210, claim)
                self.flush_commands(client)
            with closing(web.connect()) as database:
                self.assertEqual([letter.guid for letter in inbox(database, seller, deadline)], [mail[1]])
                self.assertEqual([stack.quantity for stack in load_bag(database, seller).values()], [2])
                self.assertEqual([letter.guid for letter in inbox(database, buyer, deadline)],
                                 [RETURN_MAIL_GUID_BASE + sold])

    def test_world_auction_escrows_a_stack_and_returns_it_once_to_the_seller(self):
        from global_auction import cancel_listing

        bag = {"slots": 2, "items": {"2245": {"max_stack": 10, "bound": False}}}
        auction = {
            "items": [2245], "starting_silver": 100, "max_lots": 1,
            "base_min": 10, "base_max": 50, "buyout_min": 20, "buyout_max": 100,
            "fee_rate": 3, "max_fee": 22, "step_percent": 5, "presentation_seconds": 90,
        }

        def enter(client, name=None, role_id=None, silver=100):
            self.take(client, 10003)
            if name is not None:
                role_id = self.create(client, name)
            else:
                client.send(11271, integer(1, role_id))
                self.assertEqual(self.take(client, 12354)[1], 0)
            self.read_scene(client, role_id, config={587: 0, 485: 1, 2147: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            self.assertEqual(self.take(client, 12432), {1: role_id, 10: silver, 51: 0})
            return role_id

        def own_lots(client, count):
            self.assertEqual(self.take(client, 12530), {1: count, 2: 1})
            return [dict(scalar_fields(value)) for tag, value in self.take(client, 12276, repeated=True) if tag == 1]

        def look(client, *, public=4, item=None):
            request = integer(1, 0) + integer(2, public) + integer(4, 100)
            if item is not None:
                request += integer(12, item)
            client.send(11944, request)
            fields = self.take(client, 10892, repeated=True)
            self.assertEqual((dict(fields)[2], dict(fields)[4]), (public, 100))
            lots = [dict(scalar_fields(value)) for tag, value in fields if tag == 18]
            self.assertEqual(dict(fields)[19], len(lots))
            return lots

        with self.serve(bag=bag, auction=auction) as (web, game):
            seller_token, seller_ticket = self.ticket(web, TEST_KEY)
            _, buyer_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, seller_ticket) as seller, self.connect(game, buyer_ticket) as buyer:
                seller_id = enter(seller, name="AuctionSeller")
                path = f"/characters/{seller_id}/auction/history"
                self.assertEqual(request(web.server_port, "GET", path, seller_token), (404, {"error": "unknown_route"}))
                enter(buyer, name="AuctionBrowser")
                seller.send(12164, integer(1, 0))
                self.assertEqual(own_lots(seller, 0), [])
                self.assertTrue(game.grant_item("local", seller_id, 2245, 2))
                source_guid = dict(scalar_fields(self.take(seller, 10408)[3]))[2]
                buyer.send(11352, integer(1, source_guid))
                self.flush_commands(buyer)
                seller.send(11352, integer(1, source_guid))
                self.assertEqual(self.take(seller, 12799), {
                    1: 2245, 2: 3, 4: 5, 5: 10, 6: 50, 7: 20, 8: 100, 9: 22,
                    10: 1200, 11: 2000, 12: 90,
                })
                sale = integer(1, source_guid) + integer(2, 10) + integer(3, 30)
                seller.send(12061, integer(1, source_guid) + integer(2, 9) + integer(3, 30))
                self.flush_commands(seller)
                seller.send(12061, sale)
                self.assertEqual(dict(scalar_fields(self.take(seller, 10408)[3]))[1], 2**64 - 1)
                self.assertEqual(self.take(seller, 12432), {1: seller_id, 10: 78})
                lot, = own_lots(seller, 1)
                lot_guid = lot[1]
                self.assertNotEqual(lot_guid, source_guid)
                self.assertEqual((lot[2], lot[3], lot[6], lot[7]), (4, seller_id, 10, 30))
                self.assertEqual(dict(scalar_fields(lot[4])), {1: 2245, 2: source_guid, 3: 0, 4: 2})
                self.assertEqual([entry[1] for entry in look(buyer, item=2245)], [lot_guid])
                self.assertEqual(look(buyer, item=2301), [])
                self.assertEqual(look(buyer, public=3), [])
                buyer.send(12500, integer(1, 1) + integer(2, lot_guid) + integer(3, 30) + integer(5, 2245))
                self.flush_commands(buyer)
                self.assertEqual([entry[1] for entry in look(buyer, item=2245)], [lot_guid])
                cancel = integer(1, lot_guid)
                buyer.send(10280, cancel)
                self.flush_commands(buyer)
                seller.send(12061, sale)
                self.flush_commands(seller)
                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER skip_auction_cancel BEFORE UPDATE OF cancelled_at ON global_auction_lots
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                try:
                    seller.send(10280, cancel)
                    reply = seller.receive_before_disconnect()
                    with closing(web.connect()) as database:
                        returns = database.execute("SELECT COUNT(*) FROM global_mail").fetchone()[0]
                    self.assertEqual((reply[0] if reply is not None else None, returns), (None, 0))
                finally:
                    with closing(web.connect()) as database:
                        database.execute("DROP TRIGGER skip_auction_cancel")
                self.assertEqual([entry[1] for entry in look(buyer)], [lot_guid])

        with self.serve(bag=bag, auction=auction) as (web, game):
            _, seller_ticket = self.ticket(web, TEST_KEY)
            _, buyer_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, seller_ticket) as seller, self.connect(game, buyer_ticket) as buyer:
                enter(seller, role_id=seller_id, silver=78)
                buyer_id = game.roles("second")[0]["id"]
                enter(buyer, role_id=buyer_id)
                self.assertEqual([entry[1] for entry in look(buyer)], [lot_guid])
                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER fail_auction_return BEFORE INSERT ON global_mail
                        BEGIN SELECT RAISE(ABORT, 'auction mail unavailable'); END
                    """)
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "auction mail unavailable"), database:
                        database.execute("BEGIN IMMEDIATE")
                        cancel_listing(database, seller_id, lot_guid, int(time()))
                    database.execute("DROP TRIGGER fail_auction_return")
                self.assertEqual([entry[1] for entry in look(buyer)], [lot_guid])
                seller.send(10280, cancel)
                mail = self.take(seller, 10041)
                attachment = dict(scalar_fields(mail[16]))
                self.assertEqual((mail[6], attachment[1], attachment[3], attachment[4]), (seller_id, 2245, 0, 2))
                self.assertEqual(own_lots(seller, 0), [])
                self.assertEqual(look(buyer), [])
                seller.send(10280, cancel)
                self.flush_commands(seller)
                self.flush_commands(buyer)
                claim = integer(1, 1) + integer(2, mail[1])
                seller.send(10210, claim)
                self.assertEqual(dict(scalar_fields(self.take(seller, 10408)[3]))[4], 2)
                self.assertEqual(self.take(seller, 10041)[19], 1)
                seller.send(10210, claim)
                self.flush_commands(seller)
                with closing(web.connect()) as database:
                    self.assertEqual([tuple(row) for row in database.execute(
                        "SELECT role_id, item_id, quantity, claimed FROM global_mail"
                    )], [(seller_id, 2245, 2, 1)])

    def test_world_auction_keeps_stack_and_silver_when_listing_insert_is_skipped(self):
        """Preserve the seller's stack and fee until a listing is stored."""
        bag = {"slots": 2, "items": {"2245": {"max_stack": 10, "bound": False}}}
        auction = {
            "items": [2245], "starting_silver": 100, "max_lots": 1,
            "base_min": 10, "base_max": 50, "buyout_min": 20, "buyout_max": 100,
            "fee_rate": 3, "max_fee": 22, "step_percent": 5, "presentation_seconds": 90,
        }

        def acknowledge(client, role):
            self.read_scene(client, role, config={587: 0, 485: 1, 2147: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 11606)

        def browse(client):
            client.send(11944, integer(1, 0) + integer(2, 4) + integer(4, 100))
            return self.take(client, 10892, repeated=True)

        with self.serve(bag=bag, auction=auction) as (web, game):
            _, observer_ticket = self.ticket(web, OTHER_KEY)
            _, seller_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, observer_ticket) as observer:
                self.take(observer, 10003)
                observer_role = self.create(observer, "AuctionObserver")
                acknowledge(observer, observer_role)
                self.assertEqual(self.take(observer, 12432), {1: observer_role, 10: 100, 51: 0})
                with self.connect(game, seller_ticket) as seller:
                    self.take(seller, 10003)
                    seller_role = self.create(seller, "AuctionRetry")
                    acknowledge(seller, seller_role)
                    self.assertEqual(self.take(seller, 12432), {1: seller_role, 10: 100, 51: 0})
                    self.assertTrue(game.grant_item("local", seller_role, 2245, 2))
                    stack = dict(scalar_fields(self.take(seller, 10408)[3]))
                    sale = integer(1, stack[2]) + integer(2, 10) + integer(3, 30)
                    self.flush_commands(seller)
                    with closing(web.connect()) as database:
                        database.execute("""
                            CREATE TRIGGER ignore_auction_listing BEFORE INSERT ON global_auction_lots
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    try:
                        seller.send(12061, sale)
                        response = seller.receive()
                    finally:
                        with closing(web.connect()) as database:
                            database.execute("DROP TRIGGER ignore_auction_listing")
                    self.assertIsNone(response)

                self.assertEqual(dict(browse(observer))[19], 0)
                _, seller_ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, seller_ticket) as seller:
                    self.take(seller, 10003)
                    seller.send(11271, integer(1, seller_role))
                    self.assertEqual(self.take(seller, 12354), {1: 0, 2: seller_role})
                    acknowledge(seller, seller_role)
                    self.assertEqual(dict(scalar_fields(self.take(seller, 10408)[3])), stack)
                    self.assertEqual(self.take(seller, 12432), {1: seller_role, 10: 100, 51: 0})
                    seller.send(12164, integer(1, 0))
                    self.assertEqual(self.take(seller, 12530), {1: 0, 2: 1})
                    self.assertEqual(self.take(seller, 12276), {})

                    seller.send(12061, sale)
                    self.assertEqual(dict(scalar_fields(self.take(seller, 10408)[3]))[1], 2**64 - 1)
                    self.assertEqual(self.take(seller, 12432), {1: seller_role, 10: 78})
                    self.assertEqual(self.take(seller, 12530), {1: 1, 2: 1})
                    listed = dict(scalar_fields(self.take(seller, 12276)[1]))
                    self.assertEqual(dict(scalar_fields(listed[4])), stack)
                    seller.send(12061, sale)
                    self.flush_commands(seller)
                    public = browse(observer)
                    self.assertEqual(dict(public)[19], 1)
                    self.assertEqual([dict(scalar_fields(body))[1] for tag, body in public if tag == 18], [listed[1]])

    def test_two_accounts_settle_market_purchase_and_claim_offline_payout(self):
        """Keep the lot and balances when delivery is skipped, then settle once."""
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))
        bag = {"slots": 2, "items": {"2301": {"max_stack": 10, "bound": False}}}
        profile = {
            "scene_class": 11, "npc_data_id": 612, "radius": 2, "seller_quotas": {"1": 60},
            "open_windows": [[0, 1440]], "offset_minutes": 0, "slots": 2,
            "listing_tax": 10, "deal_tax": 10, "starting_balances": {"0": 200000, "2": 300},
            "items": {"2301": {"quota": 10, "currency": 2, "price_min": 100, "price_max": 800, "price_step": -1}},
        }

        def enter(client, *, name=None, role=None, silver=200000, gold=300, bound_gold=0, show_stall=False):
            self.take(client, 10003)
            if name is not None:
                role = self.create(client, name)
            else:
                client.send(11271, integer(1, role))
                self.take(client, 12354)
            self.read_scene(client, role, config={587: 0, 2147: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            if show_stall:
                self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[2], 3789)
            self.take(client, 11606)
            self.assertEqual(self.take(client, 12432), {1: role, 10: silver, 12: gold, 51: bound_gold})
            return role

        with self.serve(scene, bag=bag, market=profile) as (web, game):
            _, seller_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, seller_ticket) as seller:
                seller_id = enter(seller, name="MarketSeller")
                quota = self.take(seller, 12599)
                self.assertEqual((quota[5], quota[6]), (0, 60))
                self.assertTrue(game.grant_item("local", seller_id, 2301, 2))
                source_guid = dict(scalar_fields(self.take(seller, 10408)[3]))[2]

                seller.send(10974, text(1, "Local Stock"))
                market = self.take(seller, 12599)
                self.assertEqual(market[1], 1)
                stalled_object = self.take(seller, 10870)
                stall = dict(scalar_fields(stalled_object[1]))
                self.assertEqual((stall[2], stall[7], stall[11], stalled_object[14]),
                                 (3789, b"Local Stock", 10, seller_id))
                seller.send(10223, integer(1, source_guid) + integer(2, 100) + integer(3, 2))
                self.take(seller, 10408)
                self.assertEqual(self.take(seller, 12432), {1: seller_id, 10: 80000})
                market = self.take(seller, 12599)
                offer = dict(scalar_fields(market[20]))
                lot_guid = dict(scalar_fields(offer[2]))[2]
                self.assertNotEqual(source_guid, lot_guid)
                market_id = market[23]

            _, buyer_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, buyer_ticket) as buyer:
                buyer_id = enter(buyer, name="MarketBuyer", show_stall=True)
                self.assertEqual(self.take(buyer, 12599)[5], 0)
                buyer.send(11454, integer(1, stall[1]) + integer(2, 3789))
                listing = self.take(buyer, 10486)
                self.assertEqual((listing[3], listing[11], listing[9]), (seller_id, market_id, market[20]))
                purchase = integer(1, market_id) + integer(2, lot_guid) + integer(3, 2)
                wallet_query = "SELECT character_id, currency_type, balance FROM global_wallet ORDER BY 1, 2"
                with closing(web.connect()) as database:
                    balances_before = [tuple(row) for row in database.execute(wallet_query)]
                    database.execute("""
                        CREATE TRIGGER ignore_purchase_delivery BEFORE INSERT ON global_mail
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                buyer.send(11762, purchase)
                self.assertIsNone(buyer.receive())

            with closing(web.connect()) as database:
                self.assertEqual([tuple(row) for row in database.execute(wallet_query)], balances_before)
                self.assertEqual(database.execute("SELECT quota FROM global_markets").fetchone()[0], 60)
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_market_deals").fetchone()[0], 0)
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_mail").fetchone()[0], 0)
                database.execute("DROP TRIGGER ignore_purchase_delivery")

            _, buyer_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, buyer_ticket) as buyer:
                enter(buyer, role=buyer_id, show_stall=True)
                self.take(buyer, 12599)
                buyer.send(11634, integer(1, seller_id))
                self.assertEqual(self.take(buyer, 10486)[9], market[20])
                buyer.send(11762, purchase)
                self.assertEqual(self.take(buyer, 12432), {1: buyer_id, 12: 100})
                received = self.take(buyer, 10041)
                self.assertEqual(dict(scalar_fields(received[16]))[1], 2301)
                self.assertNotIn(9, self.take(buyer, 10486))
                buyer.send(11762, purchase)
                self.flush_commands(buyer)
                buyer.send(10210, integer(1, 1) + integer(2, received[1]))
                bought_stack = dict(scalar_fields(self.take(buyer, 10408)[3]))
                self.assertEqual((bought_stack[1], bought_stack[4]), (2301, 2))
                self.assertEqual(self.take(buyer, 10041), received | {19: 1})

            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_market_deals").fetchone()[0], 1)
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_mail").fetchone()[0], 1)
            self.assertTrue(game.approve_market_deal(1))
            self.assertFalse(game.approve_market_deal(1))

        with self.serve(scene, bag=bag, market=profile) as (web, game):
            _, seller_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, seller_ticket) as seller:
                enter(seller, role=seller_id, silver=80000, show_stall=True)
                payout = self.take(seller, 10041)
                self.assertEqual((payout[6], payout[12], payout[19]), (seller_id, 180, 0))
                self.take(seller, 12599)
                claim = integer(1, 1) + integer(2, payout[1])
                seller.send(10210, claim)
                self.assertEqual(self.take(seller, 12432), {1: seller_id, 51: 180})
                self.assertEqual(self.take(seller, 10041)[19], 1)
                seller.send(10210, claim)
                self.flush_commands(seller)

                self.assertTrue(game.grant_item("local", seller_id, 2301, 1))
                new_stack = dict(scalar_fields(self.take(seller, 10408)[3]))[2]
                seller.send(10223, integer(1, new_stack) + integer(2, 100) + integer(3, 1))
                self.take(seller, 10408)
                self.assertEqual(self.take(seller, 12432), {1: seller_id, 10: 20000})
                offer = dict(scalar_fields(self.take(seller, 12599)[20]))
                new_lot = dict(scalar_fields(offer[2]))[2]
                _, buyer_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, buyer_ticket) as buyer:
                    self.take(buyer, 10003)
                    buyer.send(11271, integer(1, buyer_id))
                    self.take(buyer, 12354)
                    self.read_scene(buyer, buyer_id, config={587: 0, 2147: 1})
                    buyer.send(10276, integer(1, 1))
                    for opcode in (10870, 10870, 11606):
                        self.take(buyer, opcode)
                    self.assertEqual(dict(scalar_fields(self.take(buyer, 10408)[3])), bought_stack)
                    self.assertEqual(self.take(buyer, 12432), {1: buyer_id, 10: 200000, 12: 100, 51: 0})
                    self.assertEqual(self.take(buyer, 10041), received | {19: 1})
                    self.take(buyer, 12599)
                    buyer.send(11762, integer(1, market_id) + integer(2, new_lot) + integer(3, 1))
                    self.assertEqual(self.take(buyer, 12432), {1: buyer_id, 12: 0})
                    self.take(buyer, 10041)
                    self.take(buyer, 10486)
                self.assertTrue(game.approve_market_deal(2))
                online_payout = self.take(seller, 10041)
                self.assertEqual((online_payout[6], online_payout[12], online_payout[19]), (seller_id, 90, 0))

                seller.send(11426)
                closed = self.take(seller, 12599)
                self.assertEqual((closed[1], closed[5], closed[6]), (0, 30, 60))
                self.assertEqual(self.take(seller, 10528), {1: stall[1]})

            _, buyer_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, buyer_ticket) as buyer:
                self.take(buyer, 10003)
                buyer.send(11271, integer(1, buyer_id))
                self.take(buyer, 12354)
                self.read_scene(buyer, buyer_id, config={587: 0, 2147: 1})
                buyer.send(10276, integer(1, 1))
                for opcode in (10870, 11606, 10408, 12432, 10041, 10041, 12599):
                    self.take(buyer, opcode)
                buyer.send(11634, integer(1, seller_id))
                closed = self.take(buyer, 10486)
                self.assertEqual((closed[3], closed[11]), (seller_id, 2**64 - 1))

            _, seller_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, seller_ticket) as seller:
                enter(seller, role=seller_id, silver=20000, bound_gold=180)
                letters = [self.take(seller, 10041) for _ in range(2)]
                self.assertEqual({letter[1]: letter for letter in letters}, {
                    payout[1]: payout | {19: 1}, online_payout[1]: online_payout,
                })
                self.take(seller, 12599)
                seller.send(10210, claim)
                self.flush_commands(seller)

    def test_expired_system_mail_is_removed_in_an_active_session(self):
        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ExpiryReader")
                self.read_scene(client, role)

        expires_at = 1_800_000_000
        sent_at = expires_at - 4 * 86400
        mail = [
            {"guid": guid, "role_id": role, "writer": "Supply", "content": "Notice", "sent_at": sent_at}
            for guid in range(1, 52)
        ]
        with patch("global_game.time", return_value=expires_at - 1) as clock:
            with self.serve(mail=mail, game_factory=partial(GlobalGameServer, scene_players=True)) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.read_scene(client, role, config={587: 0, 2147: 1})
                    client.send(10276, integer(1, 1))
                    self.take(client, 12432)
                    self.assertEqual([self.take(client, 10041)[1] for _ in mail], list(range(51, 0, -1)))
                    clock.return_value = expires_at
                    game.next_heartbeat = 0
                    self.assertEqual(client.receive(), (12524, integer(1, 51)))
                    self.assertEqual(self.take(client, 1), {1: expires_at})
                    client.send(2)
                    self.flush_commands(client)

    def test_recharge_catalog_opens_only_on_the_explicit_lab_profile(self):
        for enabled in (False, True):
            factory = partial(GlobalGameServer, recharge_catalog=True) if enabled else GlobalGameServer
            name = "CatalogOpen" if enabled else "CatalogClosed"
            with self.subTest(enabled=enabled), self.serve(game_factory=factory) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role)
                    client.send(10792)
                    self.flush_commands(client)
                    client.send(10276, integer(1, 1))
                    if enabled:
                        self.assertEqual(self.take(client, 12229), {36: 1})
                    self.flush_commands(client)

                    client.send(10792, integer(1, 1))
                    self.flush_commands(client)
                    client.send(10792)
                    client.send(1)
                    self.assertEqual(self.take(client, 10289), {1: int(enabled)})
                    self.assertEqual(self.take(client, 2), {})

                    client.send(12151, integer(1, 1) + integer(2, 1) + integer(3, 1))
                    self.flush_commands(client)

    def test_mall_settles_original_goods_at_the_current_price_and_persists(self):
        mall = {
            "starting_yuanbao": 700,
            "offers": {
                "3213": {"item_id": 2028, "stack": 1, "price": 6, "discount": 6,
                         "sell_start": -1, "sell_end": -1, "sale_start": -1, "sale_end": -1},
                "2603": {"item_id": 23385, "stack": 1, "price": 588, "discount": 518,
                         "sell_start": -1, "sell_end": -1,
                         "sale_start": 20260513020000, "sale_end": 20260519235959},
                "4065": {"item_id": 34200, "stack": 1, "price": 99, "discount": 99,
                         "sell_start": -1, "sell_end": -1, "sale_start": -1, "sale_end": -1},
                "62": {"item_id": 22062, "stack": 1, "price": 580, "discount": 580,
                       "sell_start": 20241204020000, "sell_end": 20241210235959,
                       "sale_start": 20241204020000, "sale_end": 20241206235959},
            },
        }
        bag = {"slots": 2, "items": {
            "2028": {"max_stack": 9999, "bound": False}, "23385": {"max_stack": 1, "bound": True},
            "22062": {"max_stack": 1, "bound": True}, "34200": {"max_stack": 999, "bound": True},
        }}

        def purchase(goods_id, quantity, cost, bind=0):
            return integer(1, goods_id) + integer(2, quantity) + integer(3, bind) + integer(4, cost)

        buy = purchase(3213, 2, 12)
        with self.serve(bag=bag, mall=mall) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "MallBuyer")
                self.read_scene(client, role)
                client.send(10148, buy)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 12: 700})

                for payload in (purchase(3213, 2, 11), purchase(3213, 1, 6, 1),
                                purchase(3213, 0, 0), purchase(3213, 2**31, 606),
                                purchase(999999, 1, 6), purchase(62, 1, 580),
                                buy + integer(2, 1), buy + integer(5, 1), buy[:-1]):
                    with self.subTest(payload=payload):
                        client.send(10148, payload)
                        self.flush_commands(client)

                original_sequence = client.sequence
                client.send(10148, buy)
                item = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual(item, {1: 2028, 2: item[2], 3: 0, 4: 2})
                self.assertEqual(self.take(client, 12432), {1: role, 12: 688})
                client.sequence = original_sequence
                client.send(10148, buy)
                self.flush_commands(client)

                with patch("global_game.time", return_value=1778976000):
                    client.send(10148, purchase(2603, 1, 588))
                    self.flush_commands(client)
                    client.send(10148, purchase(2603, 1, 518))
                    costume = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual(costume, {1: 23385, 2: costume[2], 3: 1, 4: 1})
                    self.assertEqual(self.take(client, 12432), {1: role, 12: 170})
                    client.send(10148, purchase(2603, 1, 518))
                    self.flush_commands(client)
                    client.send(10148, purchase(4065, 1, 99))
                    self.flush_commands(client)

                client.send(10148, buy)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {**item, 4: 4})
                self.assertEqual(self.take(client, 12432), {1: role, 12: 158})

        with self.serve(bag=bag, mall=mall) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {**item, 4: 4})
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), costume)
                self.assertEqual(self.take(client, 12432), {1: role, 12: 158})


    def test_mall_guild_speaker_uses_the_last_thirty_yuanbao(self):
        mall = {
            "starting_yuanbao": 30,
            "offers": {
                "3224": {"item_id": 35053, "stack": 1, "price": 30, "discount": 30,
                         "sell_start": -1, "sell_end": -1, "sale_start": -1, "sale_end": -1},
            },
        }
        bag = {"slots": 2, "items": {"35053": {"max_stack": 999, "bound": True}}}
        buy = integer(1, 3224) + integer(2, 1) + integer(3, 0) + integer(4, 30)
        with self.serve(bag=bag, mall=mall) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "GuildSpeaker")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 12: 30})
                client.send(10148, buy)
                stack = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((stack[1], stack[3], stack[4]), (35053, 1, 1))
                self.assertEqual(self.take(client, 12432), {1: role, 12: 0})
                client.send(10148, buy)
                self.flush_commands(client)

        with self.serve(bag=bag, mall=mall) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), stack)
                self.assertEqual(self.take(client, 12432), {1: role, 12: 0})

    def test_hero_exchange_enforces_daily_limit_and_persists_settlement(self):
        exchange = {
            "starting_glory_coins": 530, "day_start_hour_utc": 16,
            "offers": {"1": {"item_id": 929, "price": 10, "daily_limit": 50,
                             "max_purchase": 50, "min_level": 30, "bound": True}},
        }
        bag = {"slots": 1, "items": {"929": {"max_stack": 9999, "bound": True}}}

        def request_exchange(client, count, offer=1):
            client.send(10668, integer(1, offer) + integer(2, count))

        def select(client, role, *, level=30, coins, bought, item=None):
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, level)
            request_exchange(client, 1)
            self.flush_commands(client)
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            if item is not None:
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), item)
            self.assertEqual(self.take(client, 12432), {1: role, 49: coins})
            self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: bought})
            self.take(client, 12432)

        with patch("global_game.time", return_value=1796572800 - 1) as clock:
            with self.serve(bag=bag, exchange=exchange) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, "HeroOrderBuyer")
                    self.read_scene(client, role)
                    client.send(10276, integer(1, 1))
                    self.take(client, 11606)
                    self.assertEqual(self.take(client, 12432), {1: role, 49: 530})
                    self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: 0})
                    request_exchange(client, 1)
                    self.flush_commands(client)
                    with closing(web.connect()) as database, database:
                        database.execute("""
                            INSERT INTO global_role_stats (
                                character_id, level, hp, max_hp, mp, max_mp, experience, strength, dexterity, vitality, magic
                            ) VALUES (?, 30, 50, 50, 50, 50, 0, 7, 9, 8, 6)
                        """, (role,))
                        database.execute("""
                            INSERT INTO global_bag (character_id, slot, item_id, bound, quantity)
                            VALUES (?, 0, 929, 1, 9998)
                        """, (role,))
                        guid = database.execute("SELECT guid FROM global_bag WHERE character_id = ?", (role,)).fetchone()[0]
                    item = {1: 929, 2: guid, 3: 1, 4: 9998}
                    select(client, role, coins=530, bought=0, item=item)
                    request_exchange(client, 2)
                    self.flush_commands(client)
                    with closing(web.connect()) as database, database:
                        quantity = database.execute("SELECT quantity FROM global_bag WHERE guid = ?", (guid,)).fetchone()[0]
                        self.assertEqual(quantity, 9998)
                        database.execute("UPDATE global_bag SET quantity = 1 WHERE guid = ?", (guid,))

                    for offer, count in ((1, 0), (1, 51), (2, 1)):
                        request_exchange(client, count, offer)
                        self.flush_commands(client)
                    replayable_sequence = client.sequence
                    request_exchange(client, 1)
                    self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {**item, 4: 2})
                    self.assertEqual(self.take(client, 12432), {1: role, 49: 520})
                    self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: 1})
                    client.sequence = replayable_sequence
                    request_exchange(client, 1)
                    self.flush_commands(client)
                    request_exchange(client, 49)
                    self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {**item, 4: 51})
                    self.assertEqual(self.take(client, 12432), {1: role, 49: 30})
                    self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: 50})
                    request_exchange(client, 1)
                    self.flush_commands(client)

            with self.serve(bag=bag, exchange=exchange) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    select(client, role, coins=30, bought=50, item={**item, 4: 51})
                    request_exchange(client, 1)
                    self.flush_commands(client)
                    clock.return_value += 1
                    game.next_heartbeat = 0
                    self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: 0})
                    request_exchange(client, 4)
                    self.flush_commands(client)
                    request_exchange(client, 3)
                    self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {**item, 4: 54})
                    self.assertEqual(self.take(client, 12432), {1: role, 49: 0})
                    self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: 3})


    def test_hero_exchange_rolls_back_when_daily_count_write_is_skipped(self):
        """Restore the Bag, GloryCoins and purchase limit if the count cannot be saved."""
        exchange = {
            "starting_glory_coins": 30, "day_start_hour_utc": 16,
            "offers": {"1": {"item_id": 929, "price": 10, "daily_limit": 2,
                             "max_purchase": 2, "min_level": 1, "bound": True}},
        }
        bag = {"slots": 1, "items": {"929": {"max_stack": 10, "bound": True}}}

        def verify_purchase(client, role, count):
            stack = dict(scalar_fields(self.take(client, 10408)[3]))
            self.assertEqual((stack[1], stack[3], stack[4]), (929, 1, count))
            self.assertEqual(self.take(client, 12432), {1: role, 49: 30 - 10 * count})
            self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: count})
            return stack

        with patch("global_game.time", return_value=1796572800 - 1):
            for previous, operation in enumerate(("INSERT", "UPDATE")):
                with self.subTest(operation=operation):
                    self.database = self.directory / f"exchange-{operation}.sqlite3"
                    order = integer(1, 1) + integer(2, 2 - previous)
                    with self.serve(bag=bag, exchange=exchange) as (web, game):
                        _, ticket = self.ticket(web, TEST_KEY)
                        with self.connect(game, ticket) as client:
                            self.take(client, 10003)
                            role = self.create(client, "ExchangeRetry")
                            self.read_scene(client, role)
                            client.send(10276, integer(1, 1))
                            self.take(client, 11606)
                            self.assertEqual(self.take(client, 12432), {1: role, 49: 30})
                            self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: 0})
                            if previous:
                                client.send(10668, integer(1, 1) + integer(2, 1))
                                before = verify_purchase(client, role, 1)
                            self.flush_commands(client)
                            with closing(web.connect()) as database:
                                database.execute(f"""
                                    CREATE TRIGGER ignore_exchange_count BEFORE {operation} ON global_exchange_counts
                                    BEGIN SELECT RAISE(IGNORE); END
                                """)
                            try:
                                client.send(10668, order)
                                response = client.receive()
                            finally:
                                with closing(web.connect()) as database:
                                    database.execute("DROP TRIGGER ignore_exchange_count")
                            self.assertIsNone(response)

                        _, ticket = self.ticket(web, TEST_KEY)
                        with self.connect(game, ticket) as client:
                            self.take(client, 10003)
                            client.send(11271, integer(1, role))
                            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                            self.read_scene(client, role)
                            client.send(10276, integer(1, 1))
                            self.take(client, 11606)
                            if previous:
                                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), before)
                            self.assertEqual(self.take(client, 12432), {1: role, 49: 30 - 10 * previous})
                            self.assertEqual(self.take(client, 12204), {1: 0, 2: 1, 3: previous})
                            self.flush_commands(client)
                            client.send(10668, order)
                            verify_purchase(client, role, 2)
                            client.send(10668, integer(1, 1) + integer(2, 1))
                            self.flush_commands(client)

    def test_token_shop_preserves_timed_coin_and_offer_counts(self):
        shop = {
            "version": 147, "start": 20261125000000, "end": 20261201235959, "min_level": 30,
            "starting_yuanbao": 25100, "coin_price": 25, "coin_limit": 1000, "token_limit": 10000,
            "max_save_index": 57,
            "offer": {"goods_id": 1, "save_index": 1, "item_id": 12276, "stack": 1,
                      "count_limit": 1, "min_level": 100, "price": 100},
        }
        bag = {"slots": 1, "items": {"12276": {"max_stack": 999, "bound": False}}}
        coin_request = integer(1, 100)
        item_request = integer(1, 1) + integer(2, 1) + integer(3, 100)

        def snapshot(client, *, coins, purchased_coins, purchased_items):
            fields = self.take(client, 10443, repeated=True)
            counts = [0] * 59
            counts[1] = purchased_items
            counts[-1] = purchased_coins
            self.assertEqual(fields, [(1, count) for count in counts] + [(2, coins)])

        def select(client, role, *, level, yuanbao, has_bag=False):
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, level, config={587: 0, 1345: 1})
            client.send(11431)
            self.flush_commands(client)
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            stack = dict(scalar_fields(self.take(client, 10408)[3])) if has_bag else None
            self.assertEqual(self.take(client, 12432), {1: role, 12: yuanbao})
            self.take(client, 12432)
            return stack

        def reject(client, request_type, body=b""):
            client.send(request_type, body)
            self.flush_commands(client)

        with patch("global_game.time", return_value=1795536000 - 1) as clock:
            with self.serve(bag=bag, token_shop=shop) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, "TokenShopBuyer")
                    self.read_scene(client, role, config={587: 0, 1345: 1})
                    client.send(10276, integer(1, 1))
                    self.take(client, 11606)
                    self.assertEqual(self.take(client, 12432), {1: role, 12: 25100})
                    clock.return_value += 1
                    reject(client, 11431)
                    reject(client, 12824, coin_request)
                    with closing(web.connect()) as database, database:
                        database.execute("""
                            INSERT INTO global_role_stats (
                                character_id, level, hp, max_hp, mp, max_mp, experience, strength, dexterity, vitality, magic
                            ) VALUES (?, 30, 50, 50, 50, 50, 0, 7, 9, 8, 6)
                        """, (role,))
                    clock.return_value -= 1
                    select(client, role, level=30, yuanbao=25100)
                    reject(client, 11431)
                    reject(client, 12824, coin_request)
                    clock.return_value += 1
                    reject(client, 11431, integer(1, 1))
                    client.send(11431)
                    snapshot(client, coins=0, purchased_coins=0, purchased_items=0)

                    for count in (0, 1001):
                        reject(client, 12824, integer(1, count))
                    saved_sequence = client.sequence
                    client.send(12824, integer(1, 2))
                    self.assertEqual(self.take(client, 12432), {1: role, 12: 25050})
                    snapshot(client, coins=2, purchased_coins=2, purchased_items=0)
                    client.sequence = saved_sequence
                    reject(client, 12824, integer(1, 2))
                    client.send(12824, integer(1, 98))
                    self.assertEqual(self.take(client, 12432), {1: role, 12: 22600})
                    snapshot(client, coins=100, purchased_coins=100, purchased_items=0)
                    reject(client, 10400, item_request)
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_role_stats SET level = 100 WHERE character_id = ?", (role,))
                        database.execute("""
                            INSERT INTO global_bag (character_id, slot, item_id, bound, quantity)
                            VALUES (?, 0, 12276, 0, 999)
                        """, (role,))
                    full = select(client, role, level=100, yuanbao=22600, has_bag=True)
                    reject(client, 10400, item_request)
                    client.send(11431)
                    snapshot(client, coins=100, purchased_coins=100, purchased_items=0)
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_bag SET quantity = 1 WHERE guid = ?", (full[2],))

                    for body in (item_request[:-1], integer(1, 1) + integer(2, 1) + integer(3, 99),
                                 integer(1, 2) + integer(2, 1) + integer(3, 100)):
                        reject(client, 10400, body)
                    client.send(10400, item_request)
                    item = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual(item, {**full, 4: 2})
                    snapshot(client, coins=0, purchased_coins=100, purchased_items=1)
                    client.send(12824, coin_request)
                    self.assertEqual(self.take(client, 12432), {1: role, 12: 20100})
                    snapshot(client, coins=100, purchased_coins=200, purchased_items=1)
                    reject(client, 10400, item_request)
                    reject(client, 12824, integer(1, 801))
                    client.send(12824, integer(1, 800))
                    self.assertEqual(self.take(client, 12432), {1: role, 12: 100})
                    snapshot(client, coins=900, purchased_coins=1000, purchased_items=1)

            with self.serve(bag=bag, token_shop=shop) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    self.assertEqual(select(client, role, level=100, yuanbao=100, has_bag=True), item)
                    clock.return_value += 86400
                    client.send(11431)
                    snapshot(client, coins=900, purchased_coins=1000, purchased_items=1)
                    reject(client, 10400, item_request)
                    clock.return_value = 1796140800
                    reject(client, 11431)
                    reject(client, 12824, integer(1, 1))
                    reject(client, 10400, item_request)


    def test_local_shop_settles_goods_and_balance_only_for_authorized_trades(self):
        shop = {
            "shop_id": 91, "scene_class": 11, "npc_data_id": 612, "radius": 2,
            "starting_balances": {"0": 50, "1": 12},
            "offers": {
                "62": {"item_id": 6000, "buy_currency": 0, "buy_price": 7, "sell_currency": 1, "sell_price": 2},
                "64": {"item_id": 6001, "buy_currency": 1, "buy_price": 15, "sell_currency": 1, "sell_price": 0},
            },
        }
        bag = {"slots": 1, "items": {
            "6000": {"max_stack": 2, "bound": False}, "6001": {"max_stack": 1, "bound": False},
        }}
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))
        buy = integer(1, 91) + integer(2, 62)
        buy_second_offer = integer(1, 91) + integer(2, 64) + integer(3, 1)
        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ShopBuyer")
                self.read_scene(client, role)
                client.send(12131, buy + integer(3, 1))
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 50, 11: 12})

                client.send(13032, position((3, 0, 0)))
                client.send(12131, buy + integer(3, 1))
                self.flush_commands(client)
                client.send(13032, position((0, 0, 0)))
                refused = (
                    buy_second_offer,
                    integer(1, 91) + integer(2, 61) + integer(3, 1),
                    integer(1, 92) + integer(2, 62) + integer(3, 1),
                    buy + integer(3, 0),
                    buy + integer(3, 1) + integer(3, 2),
                    buy + b"\x18",
                )
                for request_body in refused:
                    client.send(12131, request_body)
                    self.flush_commands(client)

                client.send(12131, buy + integer(3, 2))
                item = dict(scalar_fields(self.take(client, 10408)[3]))
                guid = item[2]
                self.assertEqual(item, {1: 6000, 2: guid, 3: 0, 4: 2})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 36})

                client.send(12131, buy + integer(3, 1))
                self.flush_commands(client)

                _, visitor_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, visitor_ticket) as visitor:
                    self.take(visitor, 10003)
                    visitor_role = self.create(visitor, "ShopVisitor")
                    self.read_scene(visitor, visitor_role)
                    visitor.send(10276, integer(1, 1))
                    self.take(visitor, 10870)
                    self.take(visitor, 11606)
                    self.assertEqual(self.take(visitor, 12432), {1: visitor_role, 10: 50, 11: 12})
                    visitor.send(11596, integer(1, 0) + integer(2, guid))
                    self.flush_commands(visitor)

                for pack, candidate in ((1, guid), (0, guid + 1), (0, 2**64 - 1)):
                    client.send(11596, integer(1, pack) + integer(2, candidate))
                    self.flush_commands(client)

                client.send(11596, integer(1, 0) + integer(2, guid))
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[1], 2**64 - 1)
                self.assertEqual(self.take(client, 12432), {1: role, 11: 16})
                client.send(11596, integer(1, 0) + integer(2, guid))
                self.flush_commands(client)

                client.send(12131, buy_second_offer)
                replacement = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((replacement[1], replacement[4]), (6001, 1))
                self.assertNotEqual(replacement[2], guid)
                self.assertEqual(self.take(client, 12432), {1: role, 11: 1})

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), replacement)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 36, 11: 1})
                self.flush_commands(client)

    def test_local_shop_rejects_invalid_daily_limits(self):
        """Reject a daily limit that cannot be represented as a positive count."""
        scene = Scene(11, SPAWN, npcs=(SceneNpc(37, 71011, SPAWN, 1, 0),))
        bag = {"slots": 2, "items": {"71012": {"max_stack": 10, "bound": False}}}
        offer = {"item_id": 71012, "buy_currency": 0, "buy_price": 5, "sell_currency": 0, "sell_price": 0}
        shop = {
            "shop_id": 37, "scene_class": 11, "npc_data_id": 71011, "radius": 4,
            "starting_balances": {"0": 60}, "offers": {"0": offer},
        }
        for value in (0, -1, True, None, 1.5, "3", 2**63):
            with (self.subTest(value=value), self.assertRaisesRegex(Exception, "daily_limit"),
                  self.serve(scene, bag=bag, shop=shop | {"offers": {"0": offer | {"daily_limit": value}}})):
                pass

    def test_local_shop_daily_limit_persists_by_role_and_resets_at_midnight(self):
        """Settle limited NPC purchases once and restore all rows when settlement fails."""
        scene = Scene(11, SPAWN, npcs=(SceneNpc(37, 71011, SPAWN, 1, 0),))
        bag = {"slots": 2, "items": {"71012": {"max_stack": 10, "bound": False}}}
        shop = {
            "shop_id": 37, "scene_class": 11, "npc_data_id": 71011, "radius": 4,
            "starting_balances": {"0": 60},
            "offers": {"0": {"item_id": 71012, "buy_currency": 0, "buy_price": 5,
                             "sell_currency": 0, "sell_price": 0, "daily_limit": 3}},
        }
        order = integer(1, 37) + integer(2, 0)
        midnight = 1796601600
        clock = Mock(return_value=midnight - 1)

        def enter_shop(client, role, balance, quantity=0):
            """Load the selected role's backpack and wallet after acknowledging the scene.

            Args:
                client: Connected TCP client.
                role: Identifier of the active role.
                balance: Expected silver balance.
                quantity: Expected units in the backpack, or zero when empty.
            """
            self.read_scene(client, role)
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            self.take(client, 11606)
            if quantity:
                stack = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((stack[1], stack[3], stack[4]), (71012, 0, quantity))
            self.assertEqual(self.take(client, 12432), {1: role, 10: balance})
            self.flush_commands(client)

        def purchase(client, role, count, quantity, balance):
            """Buy units and check both the new stack quantity and wallet balance.

            Args:
                client: Connected TCP client.
                role: Identifier of the buyer.
                count: Number of units to buy.
                quantity: Expected total units in the backpack after buying.
                balance: Expected silver balance after buying.
            """
            client.send(12131, order + integer(3, count))
            stack = dict(scalar_fields(self.take(client, 10408)[3]))
            self.assertEqual((stack[1], stack[3], stack[4]), (71012, 0, quantity))
            self.assertEqual(self.take(client, 12432), {1: role, 10: balance})

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            web.clock = clock
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuotaBuyer")
                enter_shop(client, role, 60)
                purchase(client, role, 2, 2, 50)
                client.send(12131, order + integer(3, 2))
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER ignore_daily_purchase BEFORE UPDATE ON global_shop_daily_purchases
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(12131, order + integer(3, 1))
                self.assertIsNone(client.receive_before_disconnect())
                with closing(web.connect()) as database:
                    database.execute("DROP TRIGGER ignore_daily_purchase")

            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                other_role = self.create(client, "QuotaVisitor")
                enter_shop(client, other_role, 60)
                purchase(client, other_role, 3, 3, 45)

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            web.clock = clock
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                enter_shop(client, role, 50, quantity=2)
                purchase(client, role, 1, 3, 45)
                client.send(12131, order + integer(3, 1))
                self.flush_commands(client)
                clock.return_value = midnight
                purchase(client, role, 3, 6, 30)

    def test_local_shop_account_daily_limit_shares_quota_and_rolls_back(self):
        """Share only the purchase count across an account's roles and persist it until UTC midnight."""
        scene = Scene(11, SPAWN, npcs=(SceneNpc(37, 71011, SPAWN, 1, 0),))
        bag = {"slots": 2, "items": {"71012": {"max_stack": 10, "bound": False}}}
        shop = {
            "shop_id": 37, "scene_class": 11, "npc_data_id": 71011, "radius": 4,
            "starting_balances": {"0": 60},
            "offers": {"0": {"item_id": 71012, "buy_currency": 0, "buy_price": 5,
                             "sell_currency": 0, "sell_price": 0, "daily_limit": 3,
                             "daily_limit_scope": "account"}},
        }
        order = integer(1, 37) + integer(2, 0)
        midnight = 1796601600
        clock = Mock(return_value=midnight - 1)

        @contextmanager
        def enter(web, game, key, *, name=None, role=None, balance=60, quantity=0):
            """Enter a role and check the persisted bag and wallet."""
            _, ticket = self.ticket(web, key)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                if role is None:
                    role = self.create(client, name)
                else:
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                if quantity:
                    stack = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual((stack[1], stack[3], stack[4]), (71012, 0, quantity))
                self.assertEqual(self.take(client, 12432), {1: role, 10: balance})
                self.flush_commands(client)
                yield client, role

        def buy(client, role, count, quantity, balance):
            """Check the bag and wallet packets for a successful purchase."""
            client.send(12131, order + integer(3, count))
            stack = dict(scalar_fields(self.take(client, 10408)[3]))
            self.assertEqual((stack[1], stack[3], stack[4]), (71012, 0, quantity))
            self.assertEqual(self.take(client, 12432), {1: role, 10: balance})

        legacy_offer = {key: value for key, value in shop["offers"]["0"].items() if key != "daily_limit_scope"}
        legacy_shop = shop | {"offers": {"0": legacy_offer}}
        with self.serve(scene, bag=bag, shop=legacy_shop) as (web, game):
            web.clock = clock
            with enter(web, game, TEST_KEY, name="AccountBuyer") as (client, first):
                buy(client, first, 1, 1, 55)

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            web.clock = clock
            with enter(web, game, TEST_KEY, role=first, balance=55, quantity=1) as (client, role):
                buy(client, role, 2, 3, 45)
            with enter(web, game, TEST_KEY, name="AccountAlt") as (client, second):
                client.send(12131, order + integer(3, 2))
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER ignore_account_purchase BEFORE UPDATE ON global_shop_account_daily_purchases
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(12131, order + integer(3, 1))
                self.assertIsNone(client.receive_before_disconnect())
                with closing(web.connect()) as database:
                    database.execute("DROP TRIGGER ignore_account_purchase")
            with enter(web, game, OTHER_KEY, name="IndependentBuyer") as (client, role):
                buy(client, role, 3, 3, 45)

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            web.clock = clock
            with enter(web, game, TEST_KEY, role=second) as (client, role):
                client.send(12131, order + integer(3, 2))
                self.flush_commands(client)
                buy(client, role, 1, 1, 55)
            with enter(web, game, TEST_KEY, role=first, balance=45, quantity=3) as (client, role):
                client.send(12131, order + integer(3, 1))
                self.flush_commands(client)
                clock.return_value = midnight
                buy(client, role, 3, 6, 30)
            with closing(web.connect()) as database:
                legacy_counts = database.execute("""
                    SELECT purchased FROM global_shop_daily_purchases WHERE character_id = ?
                """, (first,)).fetchall()
                self.assertEqual([row["purchased"] for row in legacy_counts], [1])

    def test_local_shop_rejects_invalid_daily_limit_scopes(self):
        """Require a daily limit and a recognized scope before enabling an account quota."""
        scene = Scene(11, SPAWN, npcs=(SceneNpc(37, 71011, SPAWN, 1, 0),))
        bag = {"slots": 2, "items": {"71012": {"max_stack": 10, "bound": False}}}
        offer = {"item_id": 71012, "buy_currency": 0, "buy_price": 5, "sell_currency": 0, "sell_price": 0}
        shop = {
            "shop_id": 37, "scene_class": 11, "npc_data_id": 71011, "radius": 4,
            "starting_balances": {"0": 60},
        }
        for options in ({"daily_limit_scope": "account"}, {"daily_limit": 3, "daily_limit_scope": "guild"},
                        {"daily_limit": 3, "daily_limit_scope": []}):
            with (self.subTest(options=options), self.assertRaisesRegex(ValueError, "daily_limit_scope"),
                  self.serve(scene, bag=bag, shop=shop | {"offers": {"0": offer | options}})):
                pass

    def test_forger_catalog_charges_once_per_purchase_frame(self):
        """Check the Forger order, slot and silver payloads against captured TCP bytes."""
        forger = SceneNpc(2006627, 22505, (247.87, 308.01, 122.97), 1, 0)
        scene = Scene(592, (245.87, 308.19, 122.97), npcs=(forger,))
        bag = {"slots": 2, "items": {"96568": {"max_stack": 1, "bound": True}}}
        shop = {
            "shop_id": 8, "scene_class": 592, "npc_data_id": 22505, "radius": 5,
            "starting_balances": {"0": 100},
            "offers": {"0": {"item_id": 96568, "profession": 9, "buy_currency": 0,
                             "buy_price": 50, "sell_currency": 0, "sell_price": 0}},
        }
        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ForgeBuyer", profession=9)
                self.read_scene(client, role, class_id=592)
                client.send(10276, integer(1, 1))
                npc = dict(scalar_fields(self.take(client, 10870)[1]))
                self.assertEqual((npc[1], npc[2]), (2006627, 22505))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 100})

                order = protocol_body(12131, "forger_purchase")
                purchase_sequence = client.sequence
                client.send(12131, order)
                body = self.take_body(client, 10408)
                self.assertEqual(body, protocol_body(10408, "forger_first_purchase"))
                slot = dict(scalar_fields(body))
                self.assertEqual((slot[1], slot[2]), (0, 0))
                item = dict(scalar_fields(slot[3]))
                self.assertEqual((item[1], item[3], item[4]), (96568, 1, 1))
                self.assertEqual(self.take_body(client, 12432), protocol_body(12432, "forger_first_purchase"))

                next_sequence = client.sequence
                client.sequence = purchase_sequence
                client.send(12131, order)
                client.sequence = next_sequence
                self.flush_commands(client)

                client.send(12131, order)
                self.assertEqual(self.take_body(client, 10408), protocol_body(10408, "forger_second_purchase"))
                self.assertEqual(self.take_body(client, 12432), protocol_body(12432, "forger_second_purchase"))

            with closing(web.connect()) as database:
                items = database.execute(
                    "SELECT item_id, bound, quantity FROM global_bag WHERE character_id = ?", (role,),
                ).fetchall()
                self.assertEqual([tuple(item) for item in items], [(96568, 1, 1)] * 2)
                self.assertEqual(database.execute(
                    "SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0", (role,),
                ).fetchone()[0], 0)

    def test_shop_catalogs_and_buyback_settle_once_and_expire_on_logout(self):
        pill = {"item_id": 6000, "buy_currency": 0, "buy_price": 400, "sell_currency": 0, "sell_price": 1}
        firework = {"item_id": 25105, "buy_currency": 1, "buy_price": 500, "sell_currency": 0, "sell_price": 1}
        charm = {"item_id": 6600, "buy_currency": 0, "buy_price": 10, "sell_currency": 0, "sell_price": 1}
        recipe = {"item_id": 2071, "buy_currency": 0, "buy_price": 10000, "sell_currency": 0, "sell_price": 1}
        weapon = {"item_id": 96568, "buy_currency": 0, "buy_price": 50, "sell_currency": 0, "sell_price": 0}
        shop = {
            "shop_id": 1, "scene_class": 11, "npc_data_id": 612, "radius": 2, "buyback": True,
            "starting_balances": {"0": 11000, "1": 1500}, "offers": {"62": pill},
            "catalogs": {
                "4": {"0": firework, "4": charm, "10": {**recipe, "min_level": 121}},
                "8": {"0": {**weapon, "profession": 9}},
            },
        }
        bag = {"slots": 1, "items": {
            str(item["item_id"]): {"max_stack": 9999, "bound": True}
            for item in (pill, firework, charm, recipe, weapon)
        }}
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))

        def purchase(client, catalog, offer, quantity):
            client.send(12131, integer(1, catalog) + integer(2, offer) + integer(3, quantity))

        def slot(client):
            fields = self.take(client, 10408)
            return fields[1], fields[2], dict(scalar_fields(fields[3]))

        empty = {1: 2**64 - 1, 2: 0, 3: 0, 4: 0}

        def check_buyback_snapshot(client, *stacks):
            expected = [empty] * (8 - len(stacks)) + list(stacks)
            self.assertEqual([slot(client) for _ in range(8)],
                             [(2, index, stack) for index, stack in enumerate(expected)])

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ShopHistory")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 11000, 11: 1500})
                for args in ((4, 10, 1), (8, 0, 1), (4, 4, 1000)):
                    purchase(client, *args)
                    self.flush_commands(client)
                purchase(client, 1, 62, 2)
                pack, index, pill_stack = slot(client)
                self.assertEqual((pack, index, pill_stack[1], pill_stack[3], pill_stack[4]), (0, 0, 6000, 1, 2))
                self.assertEqual(self.take(client, 12432), {1: role, 10: 10200})
                sell = integer(1, 0) + integer(2, pill_stack[2])
                repurchase = integer(1, 4) + integer(2, pill_stack[2])
                client.send(11596, sell + integer(3, 1))
                self.flush_commands(client)
                sale_sequence = client.sequence
                client.send(11596, sell)
                self.assertEqual(slot(client), (0, 0, empty))
                check_buyback_snapshot(client, pill_stack)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 10202})
                client.send(11596, sell)
                self.flush_commands(client)
                client.send(12393, repurchase)
                self.assertEqual(slot(client), (0, 0, pill_stack))
                self.assertEqual(slot(client), (2, 7, empty))
                self.assertEqual(self.take(client, 12432), {1: role, 10: 10200})
                next_sequence = client.sequence
                client.sequence = sale_sequence
                client.send(11596, sell)
                client.sequence = next_sequence
                self.flush_commands(client)
                client.send(11596, sell)
                self.assertEqual(slot(client)[0], 0)
                check_buyback_snapshot(client, pill_stack)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 10202})
                purchase(client, 4, 0, 1)
                pack, index, firework_stack = slot(client)
                self.assertEqual((pack, index, firework_stack[1], firework_stack[4]), (0, 0, 25105, 1))
                self.assertEqual(self.take(client, 12432), {1: role, 11: 1000})
                client.send(12393, repurchase)
                self.flush_commands(client)
                client.send(11596, integer(1, 0) + integer(2, firework_stack[2]))
                self.assertEqual(slot(client)[0], 0)
                check_buyback_snapshot(client, pill_stack, firework_stack)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 10203})
                for invalid in (integer(1, 3) + integer(2, pill_stack[2]), integer(1, 4) + integer(2, 0)):
                    client.send(12393, invalid)
                    self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_wallet SET balance = 1 WHERE character_id = ? AND currency_type = 0",
                                     (role,))
                client.send(12393, repurchase)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM global_shop_buyback").fetchone()[0], 2)
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 0)
                    self.assertEqual(database.execute("SELECT balance FROM global_wallet WHERE currency_type = 0")
                                     .fetchone()[0], 1)
                    database.execute("UPDATE global_wallet SET balance = 10203 WHERE currency_type = 0")
                with patch("global_game.GameHandler.publish_wallet", side_effect=BrokenPipeError):
                    client.send(12393, repurchase)
                    self.assertEqual(slot(client), (0, 0, pill_stack))
                    self.assertEqual(slot(client), (2, 6, empty))
                    self.assertIsNone(client.receive())

        with self.serve(scene, bag={**bag, "slots": 2}, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(slot(client), (0, 0, pill_stack))
                self.assertEqual(self.take(client, 12432), {1: role, 10: 10201, 11: 1000})
                for guid in (pill_stack[2], firework_stack[2]):
                    client.send(12393, integer(1, 4) + integer(2, guid))
                    self.flush_commands(client)
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_shop_buyback").fetchone()[0], 0)

    def test_shop_buyback_sends_a_full_snapshot_and_evicts_the_oldest_sale(self):
        shop = {
            "shop_id": 4, "scene_class": 11, "npc_data_id": 612, "radius": 2, "buyback": True,
            "starting_balances": {"0": 300},
            "offers": {"4": {"item_id": 6600, "buy_currency": 0, "buy_price": 10,
                             "sell_currency": 0, "sell_price": 1}},
        }
        bag = {"slots": 1, "items": {"6600": {"max_stack": 10, "bound": True}}}
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))
        empty = {1: 2**64 - 1, 2: 0, 3: 0, 4: 0}
        sold = []
        balance = 300

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "BuybackOrder")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: balance})

                for sale_index in range(10):
                    count = sale_index % 2 + 1
                    client.send(12131, integer(1, 4) + integer(2, 4) + integer(3, count))
                    purchase = self.take(client, 10408)
                    self.assertEqual((purchase[1], purchase[2]), (0, 0))
                    stack = dict(scalar_fields(purchase[3]))
                    self.assertEqual((stack[1], stack[3], stack[4]), (6600, 1, count))
                    self.assertEqual(self.take(client, 12432), {1: role, 10: balance - 10 * count})
                    sold.append(stack)

                    client.send(11596, integer(1, 0) + integer(2, stack[2]))
                    cleared = self.take(client, 10408)
                    self.assertEqual((cleared[1], cleared[2], dict(scalar_fields(cleared[3]))), (0, 0, empty))
                    recent = sold[-8:]
                    expected = [empty] * (8 - len(recent)) + recent
                    for slot, wanted in enumerate(expected):
                        update = self.take(client, 10408)
                        self.assertEqual((update[1], update[2], dict(scalar_fields(update[3]))),
                                         (2, slot, wanted), f"sale {sale_index + 1}")
                    balance -= 9 * count
                    self.assertEqual(self.take(client, 12432), {1: role, 10: balance})

                for old in sold[:2]:
                    client.send(12393, integer(1, 4) + integer(2, old[2]))
                    self.flush_commands(client)
                with closing(web.connect()) as database:
                    rows = database.execute("""
                        SELECT slot, guid, bound, quantity FROM global_shop_buyback
                        WHERE character_id = ? ORDER BY sale_id
                    """, (role,)).fetchall()
                    self.assertEqual([tuple(row) for row in rows],
                                     [(slot, stack[2], 1, stack[4]) for slot, stack in enumerate(sold[-8:])])
                    self.assertEqual(database.execute(
                        "SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0", (role,),
                    ).fetchone()[0], balance)
                    self.assertEqual(database.execute(
                        "SELECT COUNT(*) FROM global_bag WHERE character_id = ?", (role,),
                    ).fetchone()[0], 0)

    def test_shop_records_committed_purchase_when_wallet_reply_fails(self):
        shop = {
            "shop_id": 1, "scene_class": 11, "npc_data_id": 612, "radius": 2,
            "starting_balances": {"0": 50},
            "offers": {"0": {"item_id": 6000, "buy_currency": 0, "buy_price": 7,
                             "sell_currency": 0, "sell_price": 1}},
        }
        bag = {"slots": 1, "items": {"6000": {"max_stack": 2, "bound": False}}}
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))
        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "InterruptedBuyer")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.take(client, 12432)
                with (patch("global_game.record") as events,
                      patch("global_game.GameHandler.publish_wallet", side_effect=BrokenPipeError)):
                    client.send(12131, integer(1, 1) + integer(2, 0) + integer(3, 1))
                    item = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual((item[1], item[4]), (6000, 1))
                    self.assertIsNone(client.receive())
                events.assert_any_call("game_shop_trade", role_id=role, shop_id=1, operation="buy", slots=[0])
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT quantity FROM global_bag").fetchone()[0], 1)
                self.assertEqual(database.execute("SELECT balance FROM global_wallet").fetchone()[0], 43)

    def test_shop_recovers_committed_purchase_and_accepts_a_new_buy(self):
        shop = {
            "shop_id": 1, "scene_class": 11, "npc_data_id": 612, "radius": 2,
            "starting_balances": {"0": 850},
            "offers": {"62": {"item_id": 6000, "buy_currency": 0, "buy_price": 400,
                              "sell_currency": 0, "sell_price": 1}},
        }
        bag = {"slots": 2, "items": {"6000": {"max_stack": 9999, "bound": True}}}
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))
        order = integer(1, 1) + integer(2, 62) + integer(3, 1)

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ShopReplyLost")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 850})
                with patch("global_game.GameHandler.publish_bag_slots", side_effect=BrokenPipeError) as publish:
                    client.send(12131, order)
                    self.assertIsNone(client.receive())
                publish.assert_called_once()
            with closing(web.connect()) as database:
                guid, item_id, bound, quantity = database.execute("""
                    SELECT guid, item_id, bound, quantity FROM global_bag WHERE character_id = ?
                """, (role,)).fetchone()
                self.assertEqual((item_id, bound, quantity), (6000, 1, 1))
                self.assertEqual(database.execute("""
                    SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0
                """, (role,)).fetchone()[0], 450)

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {1: 6000, 2: guid, 3: 1, 4: 1})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 450})
                client.send(12131, order)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {1: 6000, 2: guid, 3: 1, 4: 2})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 50})
                client.send(12131, order)
                self.flush_commands(client)
            with closing(web.connect()) as database:
                self.assertEqual([tuple(row) for row in database.execute("""
                    SELECT guid, quantity FROM global_bag WHERE character_id = ?
                """, (role,))], [(guid, 2)])
                self.assertEqual(database.execute("""
                    SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0
                """, (role,)).fetchone()[0], 50)

    def test_forger_purchase_rolls_back_when_wallet_write_is_skipped(self):
        """Keep the Bag and balance when either wallet UPSERT branch is skipped."""
        forger = SceneNpc(2006627, 22505, (247.87, 308.01, 122.97), 1, 0)
        scene = Scene(592, (245.87, 308.19, 122.97), npcs=(forger,))
        bag = {"slots": 1, "items": {"96568": {"max_stack": 1, "bound": True}}}
        shop = {
            "shop_id": 8, "scene_class": 592, "npc_data_id": 22505, "radius": 5,
            "starting_balances": {"0": 50},
            "offers": {"0": {"item_id": 96568, "profession": 9, "buy_currency": 0,
                             "buy_price": 50, "sell_currency": 0, "sell_price": 0}},
        }
        order = integer(1, 8) + integer(2, 0) + integer(3, 1)

        def enter_store(client, role):
            self.read_scene(client, role, class_id=592)
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            self.take(client, 11606)
            self.assertEqual(self.take(client, 12432), {1: role, 10: 50})

        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            for operation, key in (("INSERT", TEST_KEY), ("UPDATE", OTHER_KEY)):
                with self.subTest(operation=operation):
                    _, ticket = self.ticket(web, key)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, f"Wallet{operation}", profession=9)
                        with closing(web.connect()) as database:
                            if operation == "UPDATE":
                                database.execute("INSERT INTO global_wallet VALUES (?, 0, 50)", (role,))
                            database.execute(f"""
                                CREATE TRIGGER ignore_wallet_write BEFORE {operation} ON global_wallet
                                BEGIN SELECT RAISE(IGNORE); END
                            """)
                        try:
                            enter_store(client, role)
                            client.send(12131, order)
                            self.assertIsNone(client.receive())
                        finally:
                            with closing(web.connect()) as database:
                                database.execute("DROP TRIGGER ignore_wallet_write")
                    with closing(web.connect()) as database:
                        self.assertIsNone(database.execute(
                            "SELECT 1 FROM global_bag WHERE character_id = ?", (role,)
                        ).fetchone())
                        self.assertEqual([row[0] for row in database.execute(
                            "SELECT balance FROM global_wallet WHERE character_id = ?", (role,)
                        )], [50] if operation == "UPDATE" else [])

                    _, ticket = self.ticket(web, key)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                        enter_store(client, role)
                        client.send(12131, order)
                        item = dict(scalar_fields(self.take(client, 10408)[3]))
                        self.assertEqual((item[1], item[3], item[4]), (96568, 1, 1))
                        self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                        self.flush_commands(client)
                    with closing(web.connect()) as database:
                        self.assertEqual([tuple(row) for row in database.execute(
                            "SELECT guid, item_id, bound, quantity FROM global_bag WHERE character_id = ?", (role,)
                        )], [(item[2], 96568, 1, 1)])
                        self.assertEqual(database.execute(
                            "SELECT balance FROM global_wallet WHERE character_id = ?", (role,)
                        ).fetchone()[0], 0)

    def test_ged_coin_wallet_rejects_amounts_outside_int32(self):
        maximum = 2**31 - 1
        shop = {
            "shop_id": 1, "scene_class": 11, "npc_data_id": 612, "radius": 2,
            "starting_balances": {"5": maximum + 1},
            "offers": {"0": {"item_id": 6000, "buy_currency": 5, "buy_price": 2,
                             "sell_currency": 5, "sell_price": 1}},
        }
        bag = {"slots": 1, "items": {"6000": {"max_stack": 2, "bound": False}}}
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))
        with self.assertRaisesRegex(ValueError, "Invalid shop currencies or initial balances"):
            with self.serve(scene, bag=bag, shop=shop):
                self.fail("Accepted an out-of-range initial GEDCoin balance")

        shop["starting_balances"]["5"] = maximum
        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "GedMerchant")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 143: maximum})
                self.assertTrue(game.grant_item("local", role, 6000, 1))
                guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                client.send(11596, integer(1, 0) + integer(2, guid))
                self.flush_commands(client)
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid = ?", (guid,)).fetchone()[0], 1)
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_wallet").fetchone()[0], 0)
                database.execute("INSERT INTO global_wallet VALUES (?, 5, ?)", (role, maximum + 1))

        with self.assertRaisesRegex(ValueError, "Stored GEDCoin balance exceeds the client field range"):
            with self.serve(scene, bag=bag, shop=shop):
                self.fail("Accepted an out-of-range stored GEDCoin balance")
        with closing(web.connect()) as database:
            self.assertEqual(database.execute("SELECT balance FROM global_wallet").fetchone()[0], maximum + 1)

    def test_bag_grants_fill_stacks_atomically_and_survive_restart(self):
        """Verify live and restored backpack slots against captured TCP payloads."""
        first_stack = protocol_body(10408, "inserted")
        full_stack = protocol_body(10408, "filled")
        overflow_stack = protocol_body(10408, "overflow")
        bag = {"slots": 2, "items": {"6000": {"max_stack": 5, "bound": True}}}
        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "BagOwner")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 2, 3: 0})

                self.assertFalse(game.grant_item("second", role, 6000, 1))
                self.assertFalse(game.grant_item("local", role, 6100, 1))
                self.assertTrue(game.grant_item("local", role, 6000, 3))
                payload = self.take_body(client, 10408)
                self.assertEqual(payload, first_stack)
                first = dict(scalar_fields(payload))
                self.assertEqual((first[1], first[2], first[4]), (0, 0, 0))
                first_item = dict(scalar_fields(first[3]))
                first_guid = first_item[2]
                self.assertGreater(first_guid, 0)
                self.assertEqual(first_item, {1: 6000, 2: first_guid, 3: 1, 4: 3})

                self.assertTrue(game.grant_item("local", role, 6000, 3))
                payloads = [self.take_body(client, 10408) for _ in range(2)]
                self.assertEqual(payloads, [full_stack, overflow_stack])
                filled, remainder = (dict(scalar_fields(payload)) for payload in payloads)
                self.assertEqual((filled[2], remainder[2], filled[4], remainder[4]), (0, 1, 0, 0))
                self.assertEqual(dict(scalar_fields(filled[3])), {1: 6000, 2: first_guid, 3: 1, 4: 5})
                remainder_item = dict(scalar_fields(remainder[3]))
                self.assertEqual((remainder_item[1], remainder_item[3], remainder_item[4]), (6000, 1, 1))
                self.assertNotEqual(remainder_item[2], first_guid)
                self.assertFalse(game.grant_item("local", role, 6000, 5))
                self.flush_commands(client)

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 2, 3: 0})
                self.assertEqual(self.take_body(client, 10408), full_stack)
                self.assertEqual(self.take_body(client, 10408), overflow_stack)

                alternate = self.create(client, "BagAlternate")
                self.read_scene(client, alternate)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                for slot, case in enumerate(("empty_first", "empty_second")):
                    payload = self.take_body(client, 10408)
                    self.assertEqual(payload, protocol_body(10408, case))
                    cleared = dict(scalar_fields(payload))
                    self.assertEqual((cleared[1], cleared[2], cleared[4]), (0, slot, 0))
                    self.assertEqual(dict(scalar_fields(cleared[3])), {1: 2**64 - 1, 2: 0, 3: 0, 4: 0})
                self.flush_commands(client)

    def test_item_combine_spends_bound_materials_and_publishes_inventory_once(self):
        bag = {"slots": 2, "items": {str(item): {"max_stack": 999, "bound": item != 5001}
                                     for item in (5000, 5001, 6000)}}
        recipes = {"12": {"material": 5000, "quantity": 3, "product": 5001}}
        combine = bytes.fromhex("08 0c 10 01 18 00")
        factory = partial(GlobalGameServer, item_combine=recipes)
        with self.serve(bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "StoneBuilder")
                self.read_scene(client, role)
                self.assertTrue(game.grant_item("local", role, 5000, 6))
                self.assertTrue(game.grant_item("local", role, 6000, 1))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                initial = self.take(client, 10408)
                blocker = self.take(client, 10408)
                original_guid = dict(scalar_fields(initial[3]))[2]
                with closing(web.connect()) as database:
                    sequence_before = database.execute("SELECT seq FROM sqlite_sequence WHERE name='global_bag'").fetchone()[0]
                for body in (b"", combine[:4], combine + b"\x18\x00", combine[:5] + b"\x01", combine):
                    client.send(12104, body)
                    self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    still_owned = database.execute("SELECT quantity FROM global_bag WHERE guid=?", (original_guid,)).fetchone()
                    self.assertEqual(still_owned[0], 6)
                    self.assertEqual(database.execute("SELECT seq FROM sqlite_sequence WHERE name='global_bag'").fetchone()[0],
                                     sequence_before)
                    database.execute("DELETE FROM global_bag WHERE guid=?", (dict(scalar_fields(blocker[3]))[2],))
                    database.execute("""
                        CREATE TRIGGER ignore_combined_insert BEFORE INSERT ON global_bag
                        WHEN NEW.item_id=5001 BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(12104, combine)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER ignore_combined_insert")
                    self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid=?",
                                                      (original_guid,)).fetchone()[0], 6)

                previous = client.sequence
                client.send(12104, combine)
                material, product = self.take(client, 10408), self.take(client, 10408)
                self.assertEqual((material[1], material[2]), (0, 0))
                self.assertEqual(dict(scalar_fields(material[3])), {1: 5000, 2: original_guid, 3: 1, 4: 3})
                self.assertEqual((product[1], product[2]), (0, 1))
                product_guid = dict(scalar_fields(product[3]))[2]
                self.assertGreater(product_guid, sequence_before)
                self.assertEqual(dict(scalar_fields(product[3])), {1: 5001, 2: product_guid, 3: 1, 4: 1})

                client.sequence = previous
                client.send(12104, combine)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER ignore_combined_merge BEFORE UPDATE ON global_bag
                        WHEN NEW.item_id=5001 BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(12104, combine)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER ignore_combined_merge")
                    self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid=?",
                                                      (original_guid,)).fetchone()[0], 3)
                client.send(12104, combine)
                removed, merged = self.take(client, 10408), self.take(client, 10408)
                self.assertEqual(dict(scalar_fields(removed[3])), {1: 2**64 - 1, 2: 0, 3: 0, 4: 0})
                self.assertEqual(dict(scalar_fields(merged[3])), {1: 5001, 2: product_guid, 3: 1, 4: 2})
                client.send(12104, combine)
                self.flush_commands(client)

        with self.serve(bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 10408), merged)
                self.flush_commands(client)

    def test_prepared_knapsack_slots_use_the_backpack_tail_and_keep_their_guid(self):
        from gzip import open as open_gzip

        from global_inventory import kitbag_items_from_catalog

        catalog = self.directory / "row-identifiers.tsv.gz"
        with open_gzip(catalog, "wt", encoding="utf-8") as output:
            output.write("table\tvariant\tid\nKitBagItem\tJD\t5000\nKitBagItem\tHJ\t6000\nCommonItem\tJD\t6000\n")
        items = kitbag_items_from_catalog(catalog)
        self.assertEqual(items, {5000})
        bag = {"slots": 60, "items": {"5000": {"max_stack": 999, "bound": True},
                                     "6000": {"max_stack": 9999, "bound": True}}}
        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "KitBagOwner")
                self.read_scene(client, role)
                self.assertTrue(game.grant_item("local", role, 6000, 4))
                self.assertTrue(game.grant_item("local", role, 5000, 3))
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 60, 3: 0})
                ordinary = self.take(client, 10408)
                prepared = self.take(client, 10408)
                guid = dict(scalar_fields(prepared[3]))[2]
                self.flush_commands(client)
            with closing(web.connect()) as database:
                self.assertIsNone(database.execute("SELECT 1 FROM sqlite_master WHERE name='global_kitbag'").fetchone())

        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, kitbag_items=items))
        with serve() as (web, game):
            with closing(web.connect()) as database, database:
                database.execute("""
                    INSERT INTO global_kitbag (guid, character_id, slot, item_id, bound, quantity)
                    SELECT guid, character_id, 0, item_id, bound, quantity FROM global_bag
                    WHERE character_id = ? AND guid = ?
                """, (role, guid))
                database.execute("DELETE FROM global_bag WHERE character_id = ? AND guid = ?", (role, guid))

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, config={587: 0, 1946: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 60, 3: 0})
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 40, 3: 9})
                self.assertEqual(self.take(client, 10408), ordinary)
                self.assertEqual(self.take(client, 10408), prepared | {2: 60})

                client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                client.send(12172, integer(1, guid))
                self.flush_commands(client)
                self.assertTrue(game.grant_item("local", role, 5000, 1))
                granted = self.take(client, 10408)
                self.assertEqual((granted[1], granted[2]), (0, 1))
                self.assertGreater(dict(scalar_fields(granted[3]))[2], guid)

                alternate = self.create(client, "KitBagAlternate")
                self.read_scene(client, alternate, config={587: 0, 1946: 1})
                self.assertTrue(game.grant_item("local", alternate, 6000, 1))
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_bag SET slot=70 WHERE character_id=?", (alternate,))
                client.send(10276, integer(1, 1))
                empty_item = {1: 2**64 - 1, 2: 0, 3: 0, 4: 0}
                grown = self.take(client, 11606)
                self.assertEqual(grown, {1: 0, 2: 71, 3: 0})
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 40, 3: 9})
                displayed = [None] * 100
                for slot, update in ((0, ordinary), (1, granted), (60, prepared)):
                    displayed[slot] = dict(scalar_fields(update[3]))
                displayed[60:60] = [None] * (grown[2] - 60)
                for slot in (0, 1, 70, 71):
                    update = self.take(client, 10408)
                    self.assertEqual((update[1], update[2], update[4]), (0, slot, 0))
                    item = dict(scalar_fields(update[3]))
                    displayed[slot] = None if item == empty_item else item
                self.assertEqual([slot for slot, item in enumerate(displayed) if item is not None], [70])
                self.assertEqual((displayed[70][1], displayed[70][4]), (6000, 1))
                self.flush_commands(client)

                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, config={587: 0, 1946: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 71, 3: 0})
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 40, 3: 9})
                self.assertEqual(self.take(client, 10408), ordinary)
                self.assertEqual(self.take(client, 10408), granted)
                cleared_legacy = self.take(client, 10408)
                self.assertEqual((cleared_legacy[1], cleared_legacy[2]), (0, 70))
                self.assertEqual(dict(scalar_fields(cleared_legacy[3])), empty_item)
                self.assertEqual(self.take(client, 10408), prepared | {2: 71})
                self.flush_commands(client)
            with closing(web.connect()) as database:
                item = database.execute("SELECT guid, item_id, bound, quantity FROM global_kitbag WHERE character_id=?",
                                        (role,)).fetchone()
                self.assertEqual(tuple(item), (guid, 5000, 1, 3))

    def test_knapsack_rejects_backpack_capacity_or_saved_slot_that_overflows_wire_index(self):
        max_capacity = 2**31 - 40
        bag = {"slots": max_capacity, "items": {"5000": {"max_stack": 999, "bound": True}}}
        oversized_bag = bag | {"slots": max_capacity + 1}
        kitbag_server = partial(GlobalGameServer, kitbag_items={5000})
        with self.assertRaisesRegex(ValueError, "Knapsack.*backpack capacity"):
            with self.serve(bag=oversized_bag, game_factory=kitbag_server):
                self.fail("An oversized backpack started with Knapsack enabled")

        with self.serve(bag=oversized_bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "KitBagLimit")
                self.read_scene(client, role)
                self.assertTrue(game.grant_item("local", role, 5000, 1))
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_bag SET slot=? WHERE character_id=?", (max_capacity - 1, role))

        with self.serve(bag=bag, game_factory=kitbag_server) as (web, game):
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_bag SET slot=? WHERE character_id=?", (max_capacity, role))

        with self.assertRaisesRegex(ValueError, "Knapsack.*saved backpack slot"):
            with self.serve(bag=bag, game_factory=kitbag_server):
                self.fail("Knapsack started with an oversized saved backpack slot")

        with self.serve(bag=bag) as (web, game):
            with closing(web.connect()) as database:
                slot = database.execute("SELECT slot FROM global_bag WHERE character_id=?", (role,)).fetchone()[0]
                self.assertEqual(slot, max_capacity)

    def test_bank_clerk_moves_a_whole_stack_and_restores_the_depot_after_restart(self):
        from global_depot import DepotProfile, load_depot
        from global_inventory import Stack, load_bag

        bank = SceneNpc(2000710, 3419, (188.43, 300.04, 182.04), 10, 1)
        near = (186.93, 300.01, 182.04)
        far = (181.0, 300.01, 182.04)
        archosaur = Scene(6, near, npcs=(bank,))
        alternate_bank = SceneNpc(2005683, 5683, (20, 0, 0), 10, 1)
        alternate = Scene(11, (19, 0, 0), npcs=(alternate_bank,))
        merchant = SceneNpc(2007002, 7002, (20, 0, 0), 10, 1)
        other = Scene(38, (19, 0, 0), npcs=(merchant,))
        bag = {"slots": 1, "items": {"6000": {"max_stack": 5, "bound": True}}}
        factory = partial(GlobalGameServer, depot=DepotProfile(1, frozenset({6000}), {3419: 2, 5683: 2}))
        deposit = protocol_body(10404, "manual_deposit")
        withdrawal = protocol_body(12535, "manual_withdrawal")

        def acknowledge(client, npc):
            client.send(10276, integer(1, 1))
            self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[1], npc.server_id)
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 1, 3: 0})
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 1, 3: 3})

        def slot(client, case):
            """Check a slot update from the local Depot exchange.

            Args:
                client: Game client receiving the update.
                case: Scenario name in the slot update fixtures.
            """
            self.assertEqual(self.take_body(client, 10408), protocol_body(10408, case))

        with self.serve(archosaur, bag=bag, game_factory=factory) as (web, game):
            with closing(web.connect()) as database:
                self.assertIsNone(database.execute("SELECT 1 FROM sqlite_schema WHERE name='global_kitbag'").fetchone())
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "DepotOwner")
                self.read_scene(client, role, class_id=6)
                acknowledge(client, bank)
                self.assertTrue(game.grant_item("local", role, 6000, 4))
                slot(client, "depot_bag_stack")
                client.send(13032, position(far))
                client.send(10404, deposit)
                self.flush_commands(client)
                client.send(13032, position(near))
                client.send(10404, deposit + integer(2, 1))
                self.flush_commands(client)
                client.send(10404, deposit)
                slot(client, "empty_first")
                slot(client, "depot_stored_stack")
                client.send(10404, deposit)
                self.flush_commands(client)

        with self.serve(archosaur, bag=bag, extra_scenes=(alternate, other), game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, class_id=6)
                acknowledge(client, bank)
                slot(client, "depot_stored_stack")
                self.assertTrue(game.transfer_role("local", role, other.class_id))
                self.read_scene(client, role, class_id=other.class_id, include_config=False)
                acknowledge(client, merchant)
                slot(client, "depot_stored_stack")
                for _ in range(2):
                    client.send(12535, withdrawal)
                    self.flush_commands(client)
                    with closing(web.connect()) as database:
                        self.assertEqual(load_bag(database, role), {})
                        self.assertEqual(load_depot(database, role), {0: Stack(6000, 1, True, 4)})
                self.assertTrue(game.transfer_role("local", role, alternate.class_id))
                self.read_scene(client, role, class_id=alternate.class_id, include_config=False)
                acknowledge(client, alternate_bank)
                slot(client, "depot_stored_stack")
                client.send(12535, withdrawal)
                slot(client, "depot_cleared_slot")
                slot(client, "depot_bag_stack")
                client.send(12535, withdrawal)
                self.flush_commands(client)

    def test_depot_withdrawal_with_a_full_backpack_preserves_both_stacks_after_relogin(self):
        """Preserve both stacks when a full backpack blocks a Depot withdrawal.

        Check the persisted rows and restore both slots through a fresh login.
        An unchanged socket alone does not establish that the database is intact.
        """
        from global_depot import DepotProfile, load_depot
        from global_inventory import Stack, item_message, load_bag

        bank = SceneNpc(2000710, 3419, (188.43, 300.04, 182.04), 10, 1)
        scene = Scene(6, (186.93, 300.01, 182.04), npcs=(bank,))
        bag = {"slots": 1, "items": {"6000": {"max_stack": 5, "bound": True},
                                    "6100": {"max_stack": 5, "bound": False}}}
        factory = partial(GlobalGameServer, depot=DepotProfile(1, frozenset({6000}), {3419: 2}))

        def acknowledge(client):
            client.send(10276, integer(1, 1))
            self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[1], bank.server_id)
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 1, 3: 0})

        with self.serve(scene, bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "FullBackpack")
                self.read_scene(client, role, class_id=6)
                acknowledge(client)
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 1, 3: 3})
                self.assertTrue(game.grant_item("local", role, 6000, 4))
                payload = self.take(client, 10408)
                stored = Stack(6000, dict(scalar_fields(payload[3]))[2], True, 4)
                client.send(10404, integer(1, stored.guid))
                self.assertEqual(self.take_body(client, 10408), item_message(0, None))
                self.assertEqual(self.take_body(client, 10408), item_message(0, stored, pack_type=3))
                self.assertTrue(game.grant_item("local", role, 6100, 2))
                payload = self.take(client, 10408)
                carried = Stack(6100, dict(scalar_fields(payload[3]))[2], False, 2)
                self.assertNotEqual(carried.guid, stored.guid)

                client.send(12535, integer(1, stored.guid))
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    self.assertEqual(load_bag(database, role), {0: carried})
                    self.assertEqual(load_depot(database, role), {0: stored})

        with self.serve(scene, bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, class_id=6)
                acknowledge(client)
                self.assertEqual(self.take_body(client, 10408), item_message(0, carried))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 1, 3: 3})
                self.assertEqual(self.take_body(client, 10408), item_message(0, stored, pack_type=3))
                self.flush_commands(client)

    def account_storage_request(self, web, token, role, body=None):
        """Query or update the account storage using the role's JSON route.

        Args:
            web: The local HTTP server.
            token: Session token for the caller.
            role: Character ID in the route.
            body: Transfer request, or None to read the current packs.

        Returns:
            HTTP status and decoded JSON response.
        """
        return request(web.server_port, "GET" if body is None else "POST",
                       f"/characters/{role}/account-storage", token, body)

    def test_owned_inventory_filters_existing_restoration_effects_without_moving_stacks(self):
        """Keep slot addresses and binding when selecting a configured effect."""
        bag = {"slots": 4, "items": {
            "78001": {"max_stack": 10, "bound": False},
            "78002": {"max_stack": 10, "bound": False, "restore_hp": 6,
                      "cooldown_id": 21, "cooldown_ms": 100},
            "78003": {"max_stack": 10, "bound": True, "restore_mp": 3,
                      "cooldown_id": 22, "cooldown_ms": 100},
            "78004": {"max_stack": 10, "bound": False, "restore_vigor": 2},
        }}
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, account_storage_slots=1))
        with serve() as (web, game):
            role = game.create_role("local", "Inventory Reader", {2: 0, 3: 1}, [])["id"]
            for item_id in range(78001, 78005):
                self.assertTrue(game.grant_item("local", role, item_id, 2))
            owner, _ = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            inventory_path = f"/characters/{role}/inventory"
            self.assertEqual(request(web.server_port, "GET", inventory_path, other)[0], 404)
            self.assertEqual(request(web.server_port, "GET", inventory_path)[0], 401)
            status, state = self.account_storage_request(web, owner, role)
            self.assertEqual(status, 200)
            all_items = state["bag"]
            self.assertEqual(request(web.server_port, "GET", inventory_path, owner), (200, all_items))
            for effect, slot, bound in (("hp", 1, False), ("mp", 2, True), ("vigor", 3, False)):
                with self.subTest(effect=effect):
                    matching = all_items["items"][slot]
                    self.assertEqual((matching["slot"], matching["bound"], matching["quantity"]), (slot, bound, 2))
                    self.assertEqual(request(web.server_port, "GET", f"{inventory_path}?restore={effect}", owner),
                                     (200, {"capacity": 4, "items": [matching]}))
            self.assertEqual(request(web.server_port, "GET", f"{inventory_path}?restore=other", owner)[0], 400)
            self.assertEqual(self.account_storage_request(web, owner, role), (200, state))

            health_stack = all_items["items"][1]
            move = {"action": "deposit", "guid": health_stack["guid"]}
            self.assertEqual(self.account_storage_request(web, owner, role, move)[0], 200)
            no_health = {"capacity": 4, "items": []}
            self.assertEqual(request(web.server_port, "GET", f"{inventory_path}?restore=hp", owner), (200, no_health))

        with serve() as (web, _):
            owner, _ = self.ticket(web, TEST_KEY)
            self.assertEqual(request(web.server_port, "GET", f"{inventory_path}?restore=hp", owner), (200, no_health))
            move["action"] = "withdraw"
            self.assertEqual(self.account_storage_request(web, owner, role, move)[0], 200)
            self.assertEqual(request(web.server_port, "GET", inventory_path, owner), (200, all_items))

        with self.serve(bag=bag) as (web, _):
            owner, _ = self.ticket(web, TEST_KEY)
            self.assertEqual(self.account_storage_request(web, owner, role)[0], 404)
            self.assertEqual(request(web.server_port, "GET", inventory_path, owner), (200, all_items))

    def test_owned_inventory_splits_into_an_empty_slot_and_replays_after_restart(self):
        """Keep both stack identities and prevent a delayed duplicate split."""
        bag = {"slots": 3, "items": {"78020": {"max_stack": 10, "bound": False},
                                    "78021": {"max_stack": 1, "bound": True}}}
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, account_storage_slots=1))
        with serve() as (web, game):
            role = game.create_role("local", "Stack Keeper", {2: 0, 3: 1}, [])["id"]
            foreign = game.create_role("second", "Other Keeper", {2: 0, 3: 1}, [])["id"]
            self.assertTrue(game.grant_item("local", role, 78020, 6))
            self.assertTrue(game.grant_item("local", role, 78021, 1))
            self.assertTrue(game.grant_item("second", foreign, 78020, 4))
            owner, _ = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            path = f"/characters/{role}/inventory"
            _, before = request(web.server_port, "GET", path, owner)
            original, neighbour = before["items"]
            _, other_bag = request(web.server_port, "GET", f"/characters/{foreign}/inventory", other)
            other_stack, = other_bag["items"]
            command = {"action": "split", "request_id": "split-once", "guid": original["guid"],
                       "quantity": 2, "destination_slot": 2}
            self.assertEqual(request(web.server_port, "POST", path, other, command)[0], 404)
            for change, code in (({"quantity": 0}, 400), ({"destination_slot": -1}, 400),
                                 ({"destination_slot": 3}, 409), ({"destination_slot": 0}, 409),
                                 ({"destination_slot": 1}, 409), ({"quantity": 6}, 409),
                                 ({"guid": other_stack["guid"]}, 409)):
                with self.subTest(change=change):
                    self.assertEqual(request(web.server_port, "POST", path, owner, command | change)[0], code)
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, before))

            status, after = request(web.server_port, "POST", path, owner, command)
            self.assertEqual(status, 200, after)
            kept, unchanged, separated = after["items"]
            self.assertEqual(kept, original | {"quantity": 4})
            self.assertEqual(unchanged, neighbour)
            self.assertNotIn(separated["guid"], {original["guid"], neighbour["guid"], other_stack["guid"]})
            self.assertEqual(separated, original | {"guid": separated["guid"], "slot": 2, "quantity": 2})
            self.assertEqual(request(web.server_port, "POST", path, owner, command), (200, after))
            self.assertEqual(request(web.server_port, "POST", path, owner, command | {"request_id": "full-pack"})[0],
                             409)
            self.assertEqual(self.account_storage_request(web, owner, role, {
                "action": "deposit", "guid": separated["guid"],
            })[0], 200)
            self.assertEqual(request(web.server_port, "GET", path, owner),
                             (200, after | {"items": [kept, neighbour]}))

        with serve() as (web, _):
            owner, _ = self.ticket(web, TEST_KEY)
            current = after | {"items": [kept, neighbour]}
            self.assertEqual(request(web.server_port, "POST", path, owner, command), (200, after))
            self.assertEqual(request(web.server_port, "POST", path, owner, command | {"quantity": 1})[0], 409)
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, current))
            self.assertEqual(self.account_storage_request(web, owner, role)[1]["storage"]["items"],
                             [separated | {"slot": 0}])

    def test_owned_inventory_split_restores_the_original_stack_when_a_write_is_skipped(self):
        """Roll back a skipped destination or receipt, then split the bound stack once."""
        from global_inventory import MAX_BAG_GUID

        bag = {"slots": 3, "items": {"78020": {"max_stack": 10, "bound": True}}}
        with self.serve(bag=bag) as (web, game):
            role = game.create_role("local", "Bound Keeper", {2: 0, 3: 1}, [])["id"]
            self.assertTrue(game.grant_item("local", role, 78020, 5))
            owner, _ = self.ticket(web, TEST_KEY)
            path = f"/characters/{role}/inventory"
            _, before = request(web.server_port, "GET", path, owner)
            original, = before["items"]
            command = {"action": "split", "request_id": "split-retry", "guid": original["guid"],
                       "quantity": 3, "destination_slot": 2}
            with closing(web.connect()) as database, database:
                next_guid_limit, = database.execute("SELECT seq FROM sqlite_sequence WHERE name='global_bag'").fetchone()
                database.execute("UPDATE sqlite_sequence SET seq=? WHERE name='global_bag'", (MAX_BAG_GUID,))
            self.assertEqual(request(web.server_port, "POST", path, owner, command)[0], 409)
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, before))
            with closing(web.connect()) as database, database:
                database.execute("UPDATE sqlite_sequence SET seq=? WHERE name='global_bag'", (next_guid_limit,))
            for table, condition in (("global_bag", "NEW.slot = 2"),
                                     ("global_bag_split_receipts", "NEW.request_id = 'split-retry'")):
                with self.subTest(table=table), closing(web.connect()) as database, database:
                    database.execute(f"""
                        CREATE TRIGGER ignore_split_write BEFORE INSERT ON {table}
                        WHEN {condition} BEGIN SELECT RAISE(IGNORE); END
                    """)
                    self.assertEqual(request(web.server_port, "POST", path, owner, command),
                                     (503, {"error": "storage_unavailable"}))
                    self.assertEqual(request(web.server_port, "GET", path, owner), (200, before))
                    database.execute("DROP TRIGGER ignore_split_write")
            status, after = request(web.server_port, "POST", path, owner, command)
            self.assertEqual(status, 200, after)
            kept, separated = after["items"]
            self.assertEqual(kept, original | {"quantity": 2})
            self.assertNotEqual(separated["guid"], original["guid"])
            self.assertEqual(separated, original | {"guid": separated["guid"], "slot": 2, "quantity": 3})
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, after))

    def test_equipped_container_transfers_owned_whole_stacks_and_survives_restart(self):
        """Keep whole stacks tied to one equipped instance through refusals and restart."""
        from global_equipment import move_equipment

        bag = {"slots": 4, "container": {"item_id": 78031, "slots": 1}, "items": {
            "78031": {"max_stack": 1, "bound": True},
            "78032": {"max_stack": 10, "bound": False},
            "78033": {"max_stack": 1, "bound": False},
        }}
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))
        shop = {
            "shop_id": 91, "scene_class": 11, "npc_data_id": 612, "radius": 2,
            "starting_balances": {"0": 50},
            "offers": {"1": {
                "item_id": 78032, "buy_currency": 0, "buy_price": 7, "sell_currency": 0, "sell_price": 2,
            }},
        }
        with self.serve(scene, bag=bag, shop=shop) as (web, game):
            owner_fields = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
            role = game.create_role("local", "ContainerOwner", owner_fields, [42, 131])["id"]
            sibling = game.create_role("local", "ContainerSibling", {2: 0, 3: 1}, [])["id"]
            foreign = game.create_role("second", "ContainerForeign", {2: 0, 3: 1}, [])["id"]
            for item_id, quantity in ((78031, 2), (78032, 6), (78033, 1)):
                self.assertTrue(game.grant_item("local", role, item_id, quantity))
            self.assertTrue(game.grant_item("second", foreign, 78032, 4))
            self.assertTrue(game.grant_item("local", sibling, 78031, 1))
            owner, owner_ticket = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            path = f"/characters/{role}/equipped-container"

            def move(action, guid):
                return request(web.server_port, "POST", path, owner, {"action": action, "guid": guid})

            self.assertEqual(request(web.server_port, "GET", path)[0], 401)
            self.assertEqual(request(web.server_port, "GET", path, other)[0], 404)
            status, state = request(web.server_port, "GET", path, owner)
            self.assertEqual(status, 200)
            self.assertIsNone(state["container"])
            container, spare, stack, ordinary = state["bag"]["items"]
            self.assertEqual(move("deposit", stack["guid"])[0], 409)
            self.assertEqual(move("equip", stack["guid"])[0], 409)
            self.assertEqual(move("equip", container["guid"])[0], 200)
            self.assertEqual(move("equip", spare["guid"])[0], 409)
            self.assertEqual(move("deposit", spare["guid"])[0], 409)
            self.assertEqual(move("deposit", container["guid"])[0], 409)
            other_bag = request(web.server_port, "GET", f"/characters/{foreign}/inventory", other)[1]
            self.assertEqual(move("deposit", other_bag["items"][0]["guid"])[0], 409)
            second_path = f"/characters/{sibling}/equipped-container"
            command = {"action": "deposit", "guid": stack["guid"]}
            self.assertEqual(request(web.server_port, "POST", second_path, owner, command)[0], 409)
            self.assertEqual(request(web.server_port, "POST", path, other, command)[0], 404)
            self.assertEqual(request(web.server_port, "POST", path, owner, command | {"quantity": 1})[0], 400)
            second_state = request(web.server_port, "GET", second_path, owner)[1]
            second_guid = second_state["bag"]["items"][0]["guid"]
            self.assertEqual(request(web.server_port, "POST", second_path, owner,
                                     {"action": "equip", "guid": second_guid})[0], 200)

            for table, op in (("global_equipped_container", "INSERT"), ("global_bag", "DELETE")):
                before = request(web.server_port, "GET", path, owner)
                with self.subTest(table=table), closing(web.connect()) as database, database:
                    database.execute(f"""
                        CREATE TRIGGER skip_container_move BEFORE {op} ON {table}
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                    self.assertEqual(move("deposit", stack["guid"]), (503, {"error": "storage_unavailable"}))
                    self.assertEqual(request(web.server_port, "GET", path, owner), before)
                    database.execute("DROP TRIGGER skip_container_move")

            status, loaded = move("deposit", stack["guid"])
            self.assertEqual(status, 200)
            self.assertEqual(loaded["container"],
                             {"guid": container["guid"], "capacity": 1, "items": [stack | {"slot": 0}]})
            self.assertEqual(loaded["bag"]["items"], [spare, ordinary])
            self.assertEqual(move("deposit", ordinary["guid"])[0], 409)
            self.assertEqual(move("unequip", container["guid"])[0], 409)
            self.assertEqual(request(web.server_port, "POST", second_path, owner,
                                     command | {"action": "withdraw"})[0], 409)
            with self.connect(game, owner_ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                for _ in range(3):
                    self.take(client, 10408)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 50})
                client.send(10657, integer(1, container["guid"]))
                self.flush_commands(client)
                for pack in (0, 4):
                    client.send(11596, integer(1, pack) + integer(2, stack["guid"]))
                    self.flush_commands(client)
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, loaded))
            self.assertTrue(game.grant_item("local", role, 78033, 2))
            status, full = request(web.server_port, "GET", path, owner)
            self.assertEqual(status, 200)
            self.assertEqual(move("withdraw", stack["guid"])[0], 409)
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, full))

        disabled = {key: value for key, value in bag.items() if key != "container"} | {"slots": 5}
        with self.serve(bag=disabled) as (web, game):
            owner, _ = self.ticket(web, TEST_KEY)
            self.assertEqual(request(web.server_port, "GET", path, owner)[0], 404)
            with closing(web.connect()) as database, database:
                database.execute("BEGIN IMMEDIATE")
                self.assertIsNone(move_equipment(database, game.bag, {"id": role}, container["guid"], equip=False))
                self.assertIsNotNone(move_equipment(database, game.bag, {"id": sibling}, second_guid, equip=False))

        with self.serve(bag=bag, game_factory=partial(GlobalGameServer, account_storage_slots=2)) as (web, _):
            owner, _ = self.ticket(web, TEST_KEY)
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, full))
            filler = full["bag"]["items"][0]
            deposit = {"action": "deposit", "guid": filler["guid"]}
            self.assertEqual(self.account_storage_request(web, owner, role, deposit | {"guid": stack["guid"]})[0], 409)
            self.assertEqual(self.account_storage_request(web, owner, role, deposit)[0], 200)
            before = request(web.server_port, "GET", path, owner)
            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_container_withdrawal BEFORE INSERT ON global_bag
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                self.assertEqual(move("withdraw", stack["guid"]), (503, {"error": "storage_unavailable"}))
                self.assertEqual(request(web.server_port, "GET", path, owner), before)
                database.execute("DROP TRIGGER skip_container_withdrawal")
            status, unloaded = move("withdraw", stack["guid"])
            self.assertEqual(status, 200)
            self.assertEqual(unloaded["container"]["items"], [])
            self.assertIn(stack | {"slot": filler["slot"]}, unloaded["bag"]["items"])
            self.assertEqual(move("unequip", container["guid"])[0], 409)
            self.assertEqual(
                self.account_storage_request(web, owner, role, deposit | {"guid": ordinary["guid"]})[0], 200,
            )
            status, emptied = move("unequip", container["guid"])
            self.assertEqual(status, 200)
            self.assertIsNone(emptied["container"])
            self.assertIn(container | {"slot": ordinary["slot"]}, emptied["bag"]["items"])

    def test_account_storage_transfers_one_stack_between_owned_roles(self):
        """Share unbound stacks only between roles of the authenticated account."""
        bag = {"slots": 2, "items": {
            "71001": {"max_stack": 10, "bound": False},
            "71002": {"max_stack": 10, "bound": True},
        }}
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, account_storage_slots=1))
        storage = self.account_storage_request
        with serve() as (web, game):
            first = game.create_role("local", "First Keeper", {2: 0, 3: 1}, [])["id"]
            second = game.create_role("local", "Second Keeper", {2: 0, 3: 1}, [])["id"]
            foreign = game.create_role("second", "Other Keeper", {2: 0, 3: 1}, [])["id"]
            self.assertTrue(game.grant_item("local", first, 71001, 4))
            self.assertTrue(game.grant_item("local", second, 71002, 2))
            owner, _ = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            status, state = storage(web, owner, first)
            self.assertEqual(status, 200)
            stack, = state["bag"]["items"]
            self.assertEqual((stack["slot"], stack["item_id"], stack["bound"], stack["quantity"]),
                             (0, 71001, False, 4))
            self.assertEqual(state["storage"], {"capacity": 1, "items": []})
            deposit = {"action": "deposit", "guid": stack["guid"]}
            withdraw = deposit | {"action": "withdraw"}

            _, second_state = storage(web, owner, second)
            bound, = second_state["bag"]["items"]
            self.assertEqual(storage(web, owner, second, deposit | {"guid": bound["guid"]})[0], 409)
            self.assertEqual(storage(web, owner, first, deposit), (200, {
                "bag": {"capacity": 2, "items": []},
                "storage": {"capacity": 1, "items": [stack]},
            }))
            self.assertEqual(storage(web, owner, second)[1], second_state | {
                "storage": {"capacity": 1, "items": [stack]},
            })
            self.assertEqual(storage(web, owner, first, deposit)[0], 409)
            self.assertEqual(storage(web, other, foreign)[1]["storage"]["items"], [])
            self.assertEqual(storage(web, other, foreign, withdraw)[0], 409)
            self.assertEqual(storage(web, other, first, withdraw)[0], 404)

        with serve() as (web, _):
            owner, _ = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            self.assertEqual(storage(web, owner, second)[1]["storage"]["items"], [stack])
            self.assertEqual(storage(web, other, foreign)[1]["storage"]["items"], [])

            gate = Barrier(2)

            def withdraw_together(role):
                """Request the same stored stack after both callers are ready.

                Args:
                    role: Owned role that requests the stack.

                Returns:
                    HTTP status for the attempted withdrawal.
                """
                gate.wait(timeout=5)
                return storage(web, owner, role, withdraw)[0]

            with ThreadPoolExecutor(max_workers=2) as workers:
                statuses = list(workers.map(withdraw_together, (first, second)))
            self.assertEqual(sorted(statuses), [200, 409])
            bags = [storage(web, owner, role)[1] for role in (first, second)]
            self.assertTrue(all(not state["storage"]["items"] for state in bags))
            expected_items = [[], [bound]]
            winner = expected_items[statuses.index(200)]
            winner.append(stack | {"slot": len(winner)})
            self.assertEqual([state["bag"]["items"] for state in bags], expected_items)

        with serve() as (web, _):
            owner, _ = self.ticket(web, TEST_KEY)
            self.assertEqual([storage(web, owner, role)[1] for role in (first, second)], bags)

    def test_account_storage_failed_transfers_keep_their_source_stacks(self):
        """Keep both packs intact when full or when a storage write is skipped."""
        bag = {"slots": 1, "items": {"71001": {"max_stack": 10, "bound": False}}}
        factory = partial(GlobalGameServer, account_storage_slots=1)
        with self.serve(bag=bag, game_factory=factory) as (web, game):
            owner, _ = self.ticket(web, TEST_KEY)
            first = game.create_role("local", "Storage Owner", {2: 0, 3: 1}, [])["id"]
            second = game.create_role("local", "Storage Partner", {2: 0, 3: 1}, [])["id"]
            self.assertTrue(game.grant_item("local", first, 71001, 4))
            self.assertTrue(game.grant_item("local", second, 71001, 6))
            storage = partial(self.account_storage_request, web, owner)
            first_before = storage(first)
            stack, = first_before[1]["bag"]["items"]
            deposit = {"action": "deposit", "guid": stack["guid"]}
            withdraw = deposit | {"action": "withdraw"}

            self.assertEqual(self.account_storage_request(web, None, first)[0], 401)
            self.assertEqual(storage(first, deposit | {"quantity": 1})[0], 400)
            with closing(web.connect()) as database:
                database.execute("""
                    CREATE TRIGGER skip_account_storage BEFORE INSERT ON global_account_storage
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(storage(first, deposit)[0], 503)
            self.assertEqual(storage(first), first_before)
            with closing(web.connect()) as database:
                database.execute("DROP TRIGGER skip_account_storage")

            self.assertEqual(storage(first, deposit)[0], 200)
            second_before = storage(second)
            second_stack, = second_before[1]["bag"]["items"]
            self.assertEqual(storage(second, deposit | {"guid": second_stack["guid"]})[0], 409)
            self.assertEqual(storage(second, withdraw)[0], 409)
            self.assertEqual(storage(second), second_before)
            self.assertEqual(storage(first, withdraw), first_before)

    def test_account_storage_withdrawal_can_go_to_another_role_during_a_bag_write_failure(self):
        """Keep a stored stack available to another role when one bag rejects it."""
        bag = {"slots": 2, "items": {"71001": {"max_stack": 10, "bound": False}}}
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, account_storage_slots=1))
        with serve() as (web, game):
            owner, _ = self.ticket(web, TEST_KEY)
            sender = game.create_role("local", "Storage Sender", {2: 0, 3: 1}, [])["id"]
            blocked = game.create_role("local", "Storage Blocked", {2: 0, 3: 1}, [])["id"]
            receiver = game.create_role("local", "Storage Receiver", {2: 0, 3: 1}, [])["id"]
            self.assertTrue(game.grant_item("local", sender, 71001, 4))
            self.assertTrue(game.grant_item("local", blocked, 71001, 6))
            storage = partial(self.account_storage_request, web, owner)
            stack, = storage(sender)[1]["bag"]["items"]
            deposit = {"action": "deposit", "guid": stack["guid"]}
            withdraw = deposit | {"action": "withdraw"}
            self.assertEqual(storage(sender, deposit)[0], 200)
            blocked_before = storage(blocked)
            receiver_before = storage(receiver)
            self.assertEqual(receiver_before[1]["storage"]["items"], [stack])
            self.assertEqual(receiver_before[1]["bag"]["items"], [])

            with closing(web.connect()) as database:
                database.execute(f"""
                    CREATE TRIGGER skip_blocked_withdrawal BEFORE INSERT ON global_bag
                    WHEN NEW.character_id = {blocked}
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(storage(blocked, withdraw), (503, {"error": "storage_unavailable"}))
            self.assertEqual(storage(blocked), blocked_before)
            self.assertEqual(storage(receiver), receiver_before)

            empty_storage = {"capacity": 1, "items": []}
            blocked_after = (200, blocked_before[1] | {"storage": empty_storage})
            receiver_after = (200, {"bag": {"capacity": 2, "items": [stack]}, "storage": empty_storage})
            self.assertEqual(storage(receiver, withdraw), receiver_after)
            self.assertEqual(storage(blocked, withdraw), (409, {"error": "storage_transfer_unavailable"}))
            self.assertEqual(storage(blocked), blocked_after)
            self.assertEqual(storage(receiver), receiver_after)

        with serve() as (web, _):
            owner, _ = self.ticket(web, TEST_KEY)
            storage = partial(self.account_storage_request, web, owner)
            self.assertEqual(storage(blocked), blocked_after)
            self.assertEqual(storage(receiver), receiver_after)

    def test_account_storage_withdrawal_can_resume_after_bag_write_failure(self):
        """Recover the same stored stack after a failed withdrawal and restart."""
        bag = {"slots": 1, "items": {"71001": {"max_stack": 10, "bound": False}}}
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, account_storage_slots=1))
        with serve() as (web, game):
            owner, _ = self.ticket(web, TEST_KEY)
            first = game.create_role("local", "Storage Owner", {2: 0, 3: 1}, [])["id"]
            second = game.create_role("local", "Storage Partner", {2: 0, 3: 1}, [])["id"]
            self.assertTrue(game.grant_item("local", first, 71001, 4))
            storage = partial(self.account_storage_request, web, owner)
            stack, = storage(first)[1]["bag"]["items"]
            deposit = {"action": "deposit", "guid": stack["guid"]}
            withdraw = deposit | {"action": "withdraw"}
            empty = {"capacity": 1, "items": []}
            occupied = {"capacity": 1, "items": [stack]}
            stored = (200, {"bag": empty, "storage": occupied})
            self.assertEqual(storage(first, deposit), stored)
            self.assertEqual(storage(second), stored)

            with closing(web.connect()) as database:
                database.execute("""
                    CREATE TRIGGER skip_withdrawal BEFORE INSERT ON global_bag
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            failure = storage(second, withdraw)
            self.assertEqual([storage(first), storage(second)], [stored, stored])
            self.assertEqual(failure[0], 503)

        with serve() as (web, _):
            owner, _ = self.ticket(web, TEST_KEY)
            storage = partial(self.account_storage_request, web, owner)
            self.assertEqual([storage(first), storage(second)], [stored, stored])
            with closing(web.connect()) as database:
                database.execute("DROP TRIGGER skip_withdrawal")
            received = (200, {"bag": occupied, "storage": empty})
            self.assertEqual(storage(second, withdraw), received)
            self.assertEqual(storage(second, withdraw)[0], 409)
            self.assertEqual(storage(first), (200, {"bag": empty, "storage": empty}))
            self.assertEqual(storage(second), received)

    def test_depot_deposits_clear_only_the_selected_backpack_or_knapsack_slot(self):
        from global_depot import depot_from_tables, load_depot
        from global_inventory import add_items, load_bag, parse_bag

        bank = SceneNpc(2000710, 3419, (188.43, 300.04, 182.04), 10, 1)
        scene = Scene(6, (186.93, 300.01, 182.04), npcs=(bank,))
        bag_counts = {6000: 9999, 6100: 9999, 2000: 9999, 5100: 999, 5000: 999, 5200: 999}
        bag = parse_bag({"slots": 60, "items": {str(item): {"max_stack": count, "bound": True}
                                                for item, count in bag_counts.items()}})
        (self.directory / "CommonItem_JD.txt").write_text(
            "Id\tIsCanStorage\n" + "".join(f"{item}\t1\n" for item in bag_counts), encoding="utf-8",
        )
        (self.directory / "NpcAttr_JD.txt").write_text("Id\tDialogID\tDialogRadius\n3419\t381\t2\n",
                                                      encoding="utf-8")
        (self.directory / "NpcDialog_JD.txt").write_text("Id\tOptionText1\n381\tOpen the Depot\n",
                                                        encoding="utf-8")
        depot = depot_from_tables(self.directory, bag, slots=2, npc_data_ids={3419})
        factory = partial(GlobalGameServer, depot=depot, kitbag_items={5100, 5000, 5200})

        def acknowledge(client):
            client.send(10276, integer(1, 1))
            self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[1], bank.server_id)
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 60, 3: 0})
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 40, 3: 9})

        def read_stack(client, pack, slot, stack):
            update = self.take(client, 10408)
            self.assertEqual((update[1], update[2], update[4]), (pack, slot, 0))
            item = ({1: 2**64 - 1, 2: 0, 3: 0, 4: 0} if stack is None else
                    {1: stack.item_id, 2: stack.guid, 3: int(stack.bound), 4: stack.quantity})
            self.assertEqual(dict(scalar_fields(update[3])), item)

        with self.serve(scene, bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "KnapsackDepotOwner")
                self.read_scene(client, role, class_id=6, config={587: 0, 1946: 1})
                with closing(web.connect()) as database, database:
                    for item, count in ((6000, 4), (6100, 2), (2000, 5)):
                        self.assertTrue(add_items(database, role, bag, item, count))
                    for item, count in ((5100, 1), (5000, 3), (5200, 2)):
                        self.assertTrue(add_items(database, role, bag, item, count, kitbag=True))
                    ordinary = load_bag(database, role)
                    materials = load_bag(database, role, kitbag=True)
                acknowledge(client)
                for slot, stack in ordinary.items():
                    read_stack(client, 0, slot, stack)
                for slot, stack in materials.items():
                    read_stack(client, 0, 60 + slot, stack)
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 2, 3: 3})

                mana, crimson = ordinary.pop(1), materials.pop(1)
                client.send(13032, position((181.0, 300.01, 182.04)))
                client.send(10404, integer(1, crimson.guid))
                self.flush_commands(client)
                client.send(13032, position(scene.spawn))
                for tail_slot, depot_slot, item in ((1, 0, mana), (61, 1, crimson)):
                    client.send(10404, integer(1, item.guid))
                    client.send(1)
                    read_stack(client, 0, tail_slot, None)
                    read_stack(client, 3, depot_slot, item)
                    self.take(client, 2)

                client.send(10404, integer(1, crimson.guid))
                client.send(10404, integer(1, materials[0].guid))
                self.flush_commands(client)
            with closing(web.connect()) as database:
                self.assertEqual(load_bag(database, role), ordinary)
                self.assertEqual(load_bag(database, role, kitbag=True), materials)
                self.assertEqual(load_depot(database, role), {0: mana, 1: crimson})

        with self.serve(scene, bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=6, config={587: 0, 1946: 1})
                acknowledge(client)
                for slot, stack in ordinary.items():
                    read_stack(client, 0, slot, stack)
                for slot, stack in materials.items():
                    read_stack(client, 0, 60 + slot, stack)
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 2, 3: 3})
                read_stack(client, 3, 0, mana)
                read_stack(client, 3, 1, crimson)
                self.flush_commands(client)

    def test_conflicting_knapsack_and_depot_guid_leaves_both_packs_and_connection_unchanged(self):
        from global_depot import DepotProfile, load_depot
        from global_inventory import add_items, load_bag, parse_bag

        bank = SceneNpc(2000710, 3419, (188.43, 300.04, 182.04), 10, 1)
        scene = Scene(6, (186.93, 300.01, 182.04), npcs=(bank,))
        bag = parse_bag({"slots": 60, "items": {"5000": {"max_stack": 999, "bound": True}}})
        depot = DepotProfile(2, frozenset({5000}), {3419: 2})

        def acknowledge(client, *, knapsack):
            client.send(10276, integer(1, 1))
            self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[1], bank.server_id)
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 60, 3: 0})
            if knapsack:
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 40, 3: 9})
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 2, 3: 3})

        def assert_saved_packs(web):
            with closing(web.connect()) as database:
                self.assertEqual(load_bag(database, role), {})
                self.assertEqual(load_bag(database, role, kitbag=True), {0: stone})
                self.assertEqual(load_depot(database, role), {0: stone})

        factory = partial(GlobalGameServer, depot=depot, kitbag_items={5000})
        with self.serve(scene, bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ConflictingDepotOwner")
                self.read_scene(client, role, class_id=6, config={587: 0, 1946: 1})
                acknowledge(client, knapsack=True)
                with closing(web.connect()) as database, database:
                    stone = add_items(database, role, bag, 5000, 3, kitbag=True)[0]
                    database.execute("""
                        INSERT INTO global_depot (guid, character_id, slot, item_id, bound, quantity)
                        VALUES (?, ?, 0, ?, ?, ?)
                    """, (stone.guid, role, stone.item_id, stone.bound, stone.quantity))
                for message in (10404, 12535):
                    client.send(message, integer(1, stone.guid))
                    self.flush_commands(client)
                    assert_saved_packs(web)

        with self.serve(scene, bag=bag, game_factory=partial(GlobalGameServer, depot=depot)) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=6)
                acknowledge(client, knapsack=False)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[2], stone.guid)
                client.send(12535, integer(1, stone.guid))
                self.flush_commands(client)
                assert_saved_packs(web)

    def pickup_bag_from_tables(self, *, slots=1, crimson_stack=1, crimson_bind=0):
        from global_item_data import backpack_from_tables

        common = (
            "Id\tMaxStackSize\tBindType\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
            "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\n"
            f"5000\t{crimson_stack}\t{crimson_bind}\t0\t1\t999\t-1\t0\t-1\t-1\n"
            "6000\t5\t1\t0\t1\t999\t-1\t0\t-1\t-1\n"
            "36179\t1\t2\t0\t1\t999\t-1\t0\t-1\t-1\n"
        )
        uses = "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
        (self.directory / "CommonItem_JD.txt").write_text(common, encoding="utf-8")
        (self.directory / "UsableItem_JD.txt").write_text(uses, encoding="utf-8")
        items = {str(item): {"bound": False} for item in (5000, 6000, 36179)}
        return backpack_from_tables(self.directory, {"slots": slots, "items": items})

    def test_private_drop_pickup_retries_after_full_bag_and_disconnect(self):
        bag = self.pickup_bag_from_tables()
        ground = (SPAWN[0] + 6, SPAWN[1], SPAWN[2])

        def pickup(client, obj_id, *, result=1):
            client.send(10483, integer(1, obj_id))
            client.send(1)
            if result == 0:
                update = self.take(client, 10408)
                self.assertEqual((update[1], update[2], update[4]), (0, 0, 0))
                item = dict(scalar_fields(update[3]))
                self.assertGreater(item.pop(2), 0)
                self.assertEqual(item, {1: 6000, 3: 1, 4: 2})
            self.assertEqual(self.take(client, 12749), {1: obj_id, 2: result})
            self.assertEqual(self.take(client, 2), {})

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "DropOwner")
                self.read_scene(client, role)
                client.send(10483, integer(1, 123))
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                for body in (b"", bytes((8, 128)), bytes((10, 1, 123)), integer(1, 2**31),
                             integer(1, 123) + integer(1, 124), integer(1, 123) + integer(2, 1)):
                    client.send(10483, body)
                    self.flush_commands(client)
                pickup(client, 123)

                self.assertIsNone(game.spawn_bag_drop("second", role, 6000, 2))
                self.assertIsNone(game.spawn_bag_drop("local", role, 6000, 6))
                self.assertIsNone(game.spawn_bag_drop("local", role, 36179, 1))
                obj_id = game.spawn_bag_drop("local", role, 6000, 2, position=ground)
                self.assertIsNotNone(obj_id)
                coordinates = {4 + index: struct.pack("<f", axis) for index, axis in enumerate(ground)}
                expected = {1: obj_id, 2: role, 3: 6000, 7: 1, 8: 2, **coordinates,
                            **{field + 5: value for field, value in coordinates.items()}}
                self.assertEqual(self.take(client, 11292), expected)

                _, other_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, other_ticket) as other:
                    self.take(other, 10003)
                    other_role = self.create(other, "DropVisitor")
                    self.read_scene(other, other_role)
                    other.send(10276, integer(1, 1))
                    self.take(other, 11606)
                    other.send(13032, position(ground) + integer(4, 1))
                    self.flush_commands(other)
                    pickup(other, obj_id)

                pickup(client, obj_id)
                self.assertTrue(game.grant_item("local", role, 5000, 1))
                self.take(client, 10408)
                client.send(13032, position(ground) + integer(4, 1))
                self.flush_commands(client)
                pickup(client, obj_id)

            with closing(web.connect()) as database:
                database.execute("DELETE FROM global_bag WHERE character_id = ? AND item_id = 5000", (role,))

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 11292), expected)
                pickup(client, obj_id, result=0)
                pickup(client, obj_id)
            with closing(web.connect()) as database:
                row = database.execute("""
                    SELECT item_id, bound, quantity FROM global_bag WHERE character_id = ? AND slot = 0
                """, (role,)).fetchone()
                self.assertEqual(tuple(row), (6000, 1, 2))

    def test_private_drop_rolls_back_if_claim_write_fails(self):
        self.check_pickup_rollback(6000)

    def test_knapsack_pickup_rolls_back_if_claim_write_fails(self):
        self.check_pickup_rollback(5000, kitbag_items={5000})

    def test_knapsack_pickup_rolls_back_if_claim_delete_is_ignored(self):
        """Keep the drop and reject the transfer when SQLite leaves the source in place."""
        self.check_pickup_rollback(5000, kitbag_items={5000}, claim_ignored=True)

    def check_pickup_rollback(self, item_id, *, kitbag_items=None, claim_ignored=False):
        """Check that a failed source removal rolls back a pickup.

        Inject the failure after the destination write so the test observes
        whether both containers and the source drop stay consistent.

        Args:
            item_id: Catalog item ID of the test drop.
            kitbag_items: Optional set of IDs eligible for Knapsack.
            claim_ignored: Simulate an ignored deletion instead of a SQL error.
        """
        bag = (self.pickup_bag_from_tables() if kitbag_items is None else
               self.pickup_bag_from_tables(slots=60, crimson_stack=999, crimson_bind=1))
        target = "global_bag" if kitbag_items is None else "global_kitbag"
        game_factory = partial(GlobalGameServer, kitbag_items=kitbag_items)
        with self.serve(bag=bag, game_factory=game_factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "DropRollback")
                self.read_scene(client, role, config=None if kitbag_items is None else {587: 0, 1946: 1})
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                if kitbag_items is not None:
                    self.take(client, 11606)
                client.send(10483, integer(1, 123))
                client.send(1)
                self.assertEqual(self.take(client, 12749), {1: 123, 2: 1})
                self.assertEqual(self.take(client, 2), {})

                obj_id = game.spawn_bag_drop("local", role, item_id, 2)
                self.assertEqual(self.take(client, 11292)[1], obj_id)
                action = "IGNORE" if claim_ignored else "FAIL, 'test claim write failure'"
                with closing(web.connect()) as database:
                    database.execute(f"""
                        CREATE TRIGGER reject_pickup BEFORE DELETE ON global_ground_drops
                        WHEN EXISTS (SELECT 1 FROM {target} WHERE item_id = OLD.item_id)
                        BEGIN SELECT RAISE({action}); END
                    """)
                client.send(10483, integer(1, obj_id))
                try:
                    self.assertIsNone(client.receive())
                except TimeoutError:
                    self.fail("Pickup did not reach the rejected claim")

            with closing(web.connect()) as database:
                self.assertIsNone(database.execute("SELECT guid FROM global_bag WHERE character_id = ?",
                                                   (role,)).fetchone())
                if kitbag_items is not None:
                    self.assertIsNone(database.execute("SELECT guid FROM global_kitbag").fetchone())
                    self.assertIsNone(database.execute("SELECT seq FROM sqlite_sequence WHERE name='global_bag'")
                                      .fetchone())
                self.assertEqual(database.execute("SELECT quantity FROM global_ground_drops WHERE obj_id = ?",
                                                  (obj_id,)).fetchone()[0], 2)

    def test_private_pickup_prefers_knapsack_and_preserves_a_shared_sequence(self):
        bag = self.pickup_bag_from_tables(slots=60, crimson_stack=999, crimson_bind=1)
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, kitbag_items={5000}))
        saved_guid = 2**40
        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "KnapsackPickup")
                self.read_scene(client, role, config={587: 0, 1946: 1})
            with closing(web.connect()) as database, database:
                database.execute("""
                    INSERT INTO global_kitbag (guid, character_id, slot, item_id, bound, quantity)
                    VALUES (?, ?, 3, 5000, 1, 999)
                """, (saved_guid, role))

        @contextmanager
        def reconnect(web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, config={587: 0, 1946: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 60, 3: 0})
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 40, 3: 9})
                yield client

        def read_item(client, index, item_id, guid, count, *, bound=1):
            update = self.take(client, 10408)
            self.assertEqual((update[1], update[2], update[4]), (0, index, 0))
            self.assertEqual(dict(scalar_fields(update[3])), {1: item_id, 2: guid, 3: bound, 4: count})

        def pickup(client, game, item_id, count, index, guid, total):
            obj_id = game.spawn_bag_drop("local", role, item_id, count)
            self.assertIsNotNone(obj_id)
            drop = self.take(client, 11292)
            self.assertEqual((drop[1], drop[2], drop[3], drop[8]), (obj_id, role, item_id, count))
            client.send(10483, integer(1, obj_id))
            read_item(client, index, item_id, guid, total)
            self.assertEqual(self.take(client, 12749), {1: obj_id, 2: 0})
            client.send(10483, integer(1, obj_id))
            self.assertEqual(self.take(client, 12749), {1: obj_id, 2: 1})
            self.flush_commands(client)

        with serve() as (web, game), reconnect(web, game) as client:
            read_item(client, 63, 5000, saved_guid, 999)
            pickup(client, game, 6000, 2, 0, saved_guid + 1, 2)
            pickup(client, game, 5000, 1, 60, saved_guid + 2, 1)
            pickup(client, game, 5000, 1, 60, saved_guid + 2, 2)
            self.assertTrue(game.grant_item("local", role, 5000, 1))
            read_item(client, 1, 5000, saved_guid + 3, 1, bound=0)
            with closing(web.connect()) as database, database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_ground_drops").fetchone()[0], 0)
                database.execute("UPDATE global_kitbag SET guid=? WHERE character_id=? AND slot=3",
                                 (2**63 - 1, role))

        with serve() as (web, game), reconnect(web, game) as client:
            read_item(client, 0, 6000, saved_guid + 1, 2)
            read_item(client, 1, 5000, saved_guid + 3, 1, bound=0)
            read_item(client, 60, 5000, saved_guid + 2, 2)
            read_item(client, 63, 5000, 2**63 - 1, 999)
            self.flush_commands(client)
            obj_id = game.spawn_bag_drop("local", role, 5000, 999)
            self.assertIsNotNone(obj_id)
            self.assertEqual(self.take(client, 11292)[1], obj_id)
            client.send(10483, integer(1, obj_id))
            self.assertEqual(self.take(client, 12749), {1: obj_id, 2: 1})
            pickup(client, game, 5000, 1, 60, saved_guid + 2, 3)
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT quantity FROM global_ground_drops WHERE obj_id=?",
                                                  (obj_id,)).fetchone()[0], 999)

    def test_knapsack_pickup_falls_back_to_bag_and_preserves_full_packs(self):
        """Keep items and ground drops intact when neither pack can accept them."""
        bag_slots = 40
        bag = self.pickup_bag_from_tables(slots=bag_slots, crimson_stack=999, crimson_bind=1)
        game_factory = partial(GlobalGameServer, kitbag_items={5000})
        with self.serve(bag=bag, game_factory=game_factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "NearlyFullKnapsack")
                self.read_scene(client, role, config={587: 0, 1946: 1})
                with closing(web.connect()) as database, database:
                    database.executemany("""
                        INSERT INTO global_kitbag (guid, character_id, slot, item_id, bound, quantity)
                        VALUES (?, ?, ?, 5000, 1, ?)
                    """, ((100 + slot, role, slot, 998 if slot == 0 else 999) for slot in range(40)))
                    database.executemany("""
                        INSERT INTO global_bag (guid, character_id, slot, item_id, bound, quantity)
                        VALUES (?, ?, ?, 6000, 1, 5)
                    """, ((139 + slot, role, slot) for slot in range(1, bag_slots)))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 11606)
                for slot in range(1, bag_slots):
                    self.assertEqual(self.take(client, 10408)[2], slot)
                for slot in range(40):
                    self.assertEqual(self.take(client, 10408)[2], bag_slots + slot)
                obj_id = game.spawn_bag_drop("local", role, 5000, 999)
                self.assertIsNotNone(obj_id)
                self.assertEqual(self.take(client, 11292)[1], obj_id)
                client.send(10483, integer(1, obj_id))
                update = self.take(client, 10408)
                self.assertEqual((update[1], update[2]), (0, 0))
                item = dict(scalar_fields(update[3]))
                self.assertEqual((item[1], item[3], item[4]), (5000, 1, 999))
                self.assertEqual(self.take(client, 12749), {1: obj_id, 2: 0})
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    self.assertEqual(database.execute("SELECT SUM(quantity) FROM global_kitbag").fetchone()[0],
                                     40 * 999 - 1)

                final_piece = game.spawn_bag_drop("local", role, 5000, 1)
                self.assertEqual(self.take(client, 11292)[1], final_piece)
                client.send(10483, integer(1, final_piece))
                update = self.take(client, 10408)
                self.assertEqual((update[1], update[2]), (0, bag_slots))
                self.assertEqual(dict(scalar_fields(update[3])), {1: 5000, 2: 100, 3: 1, 4: 999})
                self.assertEqual(self.take(client, 12749), {1: final_piece, 2: 0})

                rejected_drops = {}
                for item_id in (5000, 6000):
                    with self.subTest(item_id=item_id):
                        drop_id = game.spawn_bag_drop("local", role, item_id, 1)
                        self.assertEqual(self.take(client, 11292)[1], drop_id)
                        client.send(10483, integer(1, drop_id))
                        self.assertEqual(self.take(client, 12749), {1: drop_id, 2: 1})
                        self.flush_commands(client)
                        rejected_drops[drop_id] = (item_id, 1)

            with closing(web.connect()) as database:
                self.assertEqual([tuple(row) for row in database.execute("""
                    SELECT slot, guid, item_id, bound, quantity FROM global_bag WHERE character_id = ? ORDER BY slot
                """, (role,))], [(0, item[2], 5000, 1, 999)]
                    + [(slot, 139 + slot, 6000, 1, 5) for slot in range(1, bag_slots)])
                self.assertEqual([tuple(row) for row in database.execute("""
                    SELECT slot, guid, item_id, bound, quantity FROM global_kitbag WHERE character_id = ? ORDER BY slot
                """, (role,))], [(slot, 100 + slot, 5000, 1, 999) for slot in range(40)])
                self.assertEqual({row[0]: tuple(row)[1:] for row in database.execute("""
                    SELECT obj_id, item_id, quantity FROM global_ground_drops
                """)}, rejected_drops)

    def test_discard_removes_only_the_selected_allowed_owned_stack(self):
        """Discard the whole stack once and keep protected or foreign stacks."""
        bag = {"slots": 2, "items": {
            "71001": {"max_stack": 10, "bound": False, "discardable": True},
            "71002": {"max_stack": 10, "bound": True},
        }}

        def filled_bag(client, game, account, name, items):
            """Load an authorized role and return its initial item GUIDs."""
            self.take(client, 10003)
            role = self.create(client, name)
            self.read_scene(client, role)
            for item, quantity in items:
                self.assertTrue(game.grant_item(account, role, item, quantity))
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            stacks = [dict(scalar_fields(self.take(client, 10408)[3])) for _ in items]
            return role, [stack[2] for stack in stacks]

        with self.serve(bag=bag) as (web, game):
            _, owner_ticket = self.ticket(web, TEST_KEY)
            _, other_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, owner_ticket) as owner, self.connect(game, other_ticket) as other:
                role, (discardable, protected) = filled_bag(
                    owner, game, "local", "DiscardOwner", [(71001, 3), (71002, 2)],
                )
                _, (foreign,) = filled_bag(other, game, "second", "DiscardOther", [(71001, 2)])
                for payload in (integer(1, protected), integer(1, foreign),
                                integer(1, discardable) + integer(2, 1)):
                    owner.send(10310, payload)
                    self.flush_commands(owner)
                owner.send(10310, integer(1, discardable))
                cleared = self.take(owner, 10408)
                self.assertEqual((cleared[1], cleared[2]), (0, 0))
                self.assertEqual(dict(scalar_fields(cleared[3])), {1: 2**64 - 1, 2: 0, 3: 0, 4: 0})
                owner.send(10310, integer(1, discardable))
                self.flush_commands(owner)
                self.flush_commands(other)
                with closing(web.connect()) as database:
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM global_ground_drops").fetchone()[0], 0)
                    saved = [tuple(row) for row in database.execute(
                        "SELECT guid, quantity FROM global_bag ORDER BY guid",
                    )]
                    self.assertEqual(saved, [(protected, 2), (foreign, 2)])

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as owner:
                self.take(owner, 10003)
                owner.send(11271, integer(1, role))
                self.take(owner, 12354)
                self.read_scene(owner, role)
                owner.send(10276, integer(1, 1))
                self.take(owner, 11606)
                remaining = self.take(owner, 10408)
                self.assertEqual((remaining[2], dict(scalar_fields(remaining[3]))[2]), (1, protected))
                self.flush_commands(owner)

    def test_bag_merge_keeps_bound_stack_and_survives_restart(self):
        bag = {"slots": 7, "items": {str(item): {"max_stack": 5, "bound": True} for item in (5000, 6000, 6001)}}
        before = (
            (0, 6000, 51, 1, 3), (1, 6000, 52, 0, 2),
            (2, 5000, 53, 1, 3), (3, 5000, 54, 0, 3),
            (4, 6001, 55, 1, 1), (5, 6001, 56, 0, 1), (6, 6001, 57, 0, 1),
        )
        merged = (0, 6000, 51, 1, 5)
        merge = integer(1, 52)

        def read_slot(client):
            packet = self.take(client, 10408)
            self.assertEqual((packet[1], packet[4]), (0, 0))
            item = dict(scalar_fields(packet[3]))
            return (packet[2], item[1], item[2], item[3], item[4])

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "MergeOwner")
                self.read_scene(client, role)
                with closing(web.connect()) as database, database:
                    database.executemany("""
                        INSERT INTO global_bag (character_id, slot, item_id, guid, bound, quantity)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, ((role, *stack) for stack in before))

                _, other_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, other_ticket) as other:
                    self.take(other, 10003)
                    other_role = self.create(other, "MergeVisitor")
                    self.read_scene(other, other_role)
                    other.send(10276, integer(1, 1))
                    self.take(other, 11606)
                    other.send(12172, merge)
                    self.flush_commands(other)

                client.send(12172, merge)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(tuple(read_slot(client) for _ in before), before)

                for payload in (
                    b"", bytes((8, 128)), bytes((10, 1, 52)), integer(1, 0), integer(1, 2**63),
                    merge + integer(1, 51), merge + integer(2, 1), integer(1, 54), integer(1, 55),
                ):
                    with self.subTest(payload=payload.hex()):
                        client.send(12172, payload)
                        self.flush_commands(client)

                client.send(12172, merge)
                client.send(1)
                self.assertEqual(read_slot(client), merged)
                self.assertEqual(read_slot(client), (1, 2**64 - 1, 0, 0, 0))
                self.assertEqual(self.take(client, 2), {})

                for guid in (51, 52):
                    client.send(12172, integer(1, guid))
                    self.flush_commands(client)

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                expected = (merged, *before[2:])
                self.assertEqual(tuple(read_slot(client) for _ in expected), expected)
                self.flush_commands(client)

    def test_bag_merge_records_committed_result_when_client_disconnects(self):
        bag = {"slots": 2, "items": {"6000": {"max_stack": 5, "bound": True}}}
        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "DisconnectedMerge")
                self.read_scene(client, role)
                with closing(web.connect()) as database, database:
                    database.executemany("""
                        INSERT INTO global_bag (character_id, slot, item_id, guid, bound, quantity)
                        VALUES (?, ?, 6000, ?, ?, ?)
                    """, ((role, 0, 6, 1, 3), (role, 1, 8, 0, 1)))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 10408)
                self.take(client, 10408)
                with (patch("global_game.record") as events,
                      patch("global_game.GameHandler.publish_bag_slots", side_effect=BrokenPipeError)):
                    client.send(12172, integer(1, 8))
                    self.assertIsNone(client.receive())
                events.assert_any_call("game_bag_merged", role_id=role, guid=8, slots=[0, 1])
            with closing(web.connect()) as database:
                stacks = database.execute("SELECT guid, bound, quantity FROM global_bag")
                self.assertEqual(list(map(tuple, stacks)), [(6, 1, 4)])

    def test_bag_merge_rolls_back_if_either_stack_write_fails(self):
        """Preserve both stacks after a failed merge and allow a retry after reconnect."""
        from global_inventory import Stack, load_bag

        bag = {"slots": 2, "items": {"6000": {"max_stack": 5, "bound": True}}}
        before = {0: Stack(6000, 61, False, 2), 1: Stack(6000, 62, True, 2)}
        merged = Stack(6000, 62, True, 4)
        request = integer(1, merged.guid)
        failures = (
            ("DELETE", 61, "RAISE(FAIL, 'test merge write failure')"),
            ("DELETE", 61, "RAISE(IGNORE)"),
            ("UPDATE OF quantity", 62, "RAISE(IGNORE)"),
        )

        def slot(client, index, stack):
            self.assertEqual(self.take(client, 10408), {1: 0, 2: index, 3: stack.packet(), 4: 0})

        for index, (operation, guid, failure) in enumerate(failures):
            with self.subTest(operation=operation, failure=failure):
                self.database = self.directory / f"merge-rollback-{index}.sqlite3"
                with self.serve(bag=bag) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, "MergeRollback")
                        self.read_scene(client, role)
                        with closing(web.connect()) as database, database:
                            database.executemany("""
                                INSERT INTO global_bag (character_id, slot, item_id, guid, bound, quantity)
                                VALUES (?, ?, ?, ?, ?, ?)
                            """, ((role, index, stack.item_id, stack.guid, stack.bound, stack.quantity)
                                  for index, stack in before.items()))
                            database.execute(f"""
                                CREATE TRIGGER reject_merge BEFORE {operation} ON global_bag WHEN OLD.guid = {guid}
                                BEGIN SELECT {failure}; END
                            """)
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        for index, stack in before.items():
                            slot(client, index, stack)
                        client.send(12172, request)
                        reply = client.receive()

                    with closing(web.connect()) as database, database:
                        self.assertEqual((reply, load_bag(database, role)), (None, before))
                        database.execute("DROP TRIGGER reject_merge")

                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                        self.read_scene(client, role)
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        for index, stack in before.items():
                            slot(client, index, stack)
                        client.send(12172, request)
                        slot(client, 0, Stack(-1, 0, False, 0))
                        slot(client, 1, merged)
                        client.send(12172, request)
                        self.flush_commands(client)
                    with closing(web.connect()) as database:
                        self.assertEqual(load_bag(database, role), {1: merged})

    def test_bag_sort_compacts_whole_stacks_and_survives_restart(self):
        bag = {"slots": 5, "items": {}}
        before = (
            (0, 5000, 41, 1, 9), (1, 36179, 42, 0, 1), (2, 6000, 44, 1, 2), (4, 6000, 43, 1, 1),
        )
        after = (
            before[0], (1, 6000, 44, 1, 2), (2, 6000, 43, 1, 1), (3, 36179, 42, 0, 1),
        )
        no_auto_sell = integer(4, 2**64 - 1)
        sort_request = integer(1, 0) + integer(2, 1) + no_auto_sell

        def read_slot(client):
            packet = self.take(client, 10408)
            self.assertEqual((packet[1], packet[4]), (0, 0))
            item = dict(scalar_fields(packet[3]))
            return (packet[2], item[1], item[2], item[3], item[4])

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "SortOwner")
                self.read_scene(client, role)
                with closing(web.connect()) as database, database:
                    database.executemany("""
                        INSERT INTO global_bag (character_id, slot, item_id, guid, bound, quantity)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, ((role, *stack) for stack in before))

                _, other_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, other_ticket) as other:
                    self.take(other, 10003)
                    other.send(11271, integer(1, role))
                    self.assertEqual(self.take(other, 12354), {1: 1})
                    other.send(10562, sort_request)
                    self.flush_commands(other)

                client.send(10562, sort_request)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 5, 3: 0})
                self.assertEqual(tuple(read_slot(client) for _ in before), before)

                for payload in (
                    b"", sort_request[:-1], integer(1, 10) + integer(2, 1) + no_auto_sell,
                    integer(1, 0) + integer(2, 2) + no_auto_sell,
                    integer(1, 0) + integer(2, 1) + integer(4, 0),
                    sort_request + integer(3, 1), sort_request + integer(5, role),
                    sort_request + integer(1, 0),
                ):
                    with self.subTest(payload=payload.hex()):
                        client.send(10562, payload)
                        self.flush_commands(client)

                client.send(10562, sort_request)
                client.send(1)
                changes = after[1:] + ((4, 2**64 - 1, 0, 0, 0),)
                self.assertEqual(tuple(read_slot(client) for _ in changes), changes)
                self.assertEqual(self.take(client, 2), {})

                client.send(10562, sort_request)
                self.flush_commands(client)

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), {1: 0, 2: 5, 3: 0})
                self.assertEqual(tuple(read_slot(client) for _ in after), after)
                self.flush_commands(client)

    def test_bag_sort_rolls_back_if_slot_write_fails(self):
        """Preserve both stacks and suppress slot updates when a sort cannot finish."""
        bag = {"slots": 5, "items": {}}
        before = ((2, 6000, 31, 1, 4), (4, 5000, 32, 0, 1))
        sort_request = integer(1, 0) + integer(2, 1) + integer(4, 2**64 - 1)
        for scenario, condition, action in (
            ("rejected_destination", "NEW.slot = 1", "FAIL, 'test sort write failure'"),
            ("skipped_temporary_slot", "NEW.slot >= 5", "IGNORE"),
            ("skipped_destination", "NEW.slot = 1", "IGNORE"),
        ):
            with self.subTest(scenario=scenario):
                self.database = self.directory / f"sort-{scenario}.sqlite3"
                with self.serve(bag=bag) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, "SortRollback")
                        self.read_scene(client, role)
                        with closing(web.connect()) as database, database:
                            database.executemany("""
                                INSERT INTO global_bag (character_id, slot, item_id, guid, bound, quantity)
                                VALUES (?, ?, ?, ?, ?, ?)
                            """, ((role, *stack) for stack in before))
                            database.execute(f"""
                                CREATE TRIGGER reject_sort BEFORE UPDATE OF slot ON global_bag
                                WHEN OLD.guid = 31 AND {condition}
                                BEGIN SELECT RAISE({action}); END
                            """)
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        for _ in before:
                            self.take(client, 10408)
                        client.send(10562, sort_request)
                        reply = client.receive_before_disconnect()

                    with closing(web.connect()) as database:
                        rows = database.execute("""
                            SELECT slot, item_id, guid, bound, quantity FROM global_bag
                            WHERE character_id = ? ORDER BY slot
                        """, (role,))
                        self.assertEqual((tuple(map(tuple, rows)), reply), (before, None))

    def test_table_backpack_uses_source_amount_stack_cooldown_and_level(self):
        from global_item_data import backpack_from_tables

        tables = {
            "CommonItem": (
                "Id\tMaxStackSize\tBindType\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
                "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\tIsCanBatchUse\n"
                "70001\t2\t1\t1\t1\t9\t-1\t0\t-1\t-1\t\n"
                "70002\t9\t1\t1\t2\t9\t-1\t0\t-1\t-1\t0\n"
                "70003\t9\t1\t1\t1\t9\t-1\t0\t-1\t-1\t0\n"
            ),
            "UsableItem": (
                "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
                "70001\t202\t0\t1\t1\t17\t401\n"
                "70002\t202\t0\t1\t1\t23\t402\n"
                "70003\t202\t0\t1\t3\t27\t403\n"
            ),
            "CoolDownTimeInfo": "Id\tCDTime\n401\t15400\n402\t22000\n",
        }
        for table, content in tables.items():
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        selection = {"slots": 4, "items": {str(item): {"bound": True} for item in (70001, 70002, 70003)}}
        bag = backpack_from_tables(self.directory, selection)

        with self.serve(bag=bag, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TablePills")
                self.read_scene(client, role)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET hp = 12 WHERE character_id = ?", (role,))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432)[2], 12)

                self.assertTrue(game.grant_item("local", role, 70001, 3))
                pills = [dict(scalar_fields(self.take(client, 10408)[3])) for _ in range(2)]
                self.assertEqual([pill[4] for pill in pills], [2, 1])
                for rejected in (70002, 70003):
                    self.assertTrue(game.grant_item("local", role, rejected, 1))
                    guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                    client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                    self.flush_commands(client)
                self.assertEqual(game.role("local", role)["hp"], 12)

                client.send(10894, integer(1, 0) + integer(2, pills[0][2]) + integer(3, 1))
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 1)
                self.assertEqual(self.take(client, 12432)[2], 29)
                self.assertEqual(self.take(client, 10241), {1: 401, 2: 15400})

        (self.directory / "CoolDownTimeInfo_JD.txt").write_text("Id\tCDTime\n402\t22000\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "CoolDownTimeInfo.*401"):
            backpack_from_tables(self.directory, selection)

    def currency_items_from_tables(self):
        from global_item_data import backpack_from_tables

        items = ((802, 0, 10000), (511, 1, 1000), (545, 2, 1), (512, 3, 98), (549, 4, 20), (720, 30001, 100))
        common = (
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\tIsSeasonLimit\t"
            "ProfessionRequire\tSexReq\tIsCanBatchUse\n"
            + "".join(f"{item}\t999\t1\t1\t999\t-1\t0\t-1\t-1\t1\n" for item, _, _ in items)
        )
        uses = (
            "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
            + "".join(f"{item}\t233\t0\t1\t{currency}\t{amount}\t-1\n" for item, currency, amount in items)
        )
        for table, content in (("CommonItem", common), ("UsableItem", uses)):
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        return backpack_from_tables(self.directory, {"slots": 8, "items": {str(item): {"bound": True}
                                                                          for item, _, _ in items}})

    def test_currency_items_use_their_source_wallet_fields_and_survive_reconnect(self):
        bag = self.currency_items_from_tables()
        amounts = {511: (11, 1000), 545: (12, 1), 512: (13, 98), 549: (51, 20)}

        def use(guid, count):
            return integer(1, 0) + integer(2, guid) + integer(3, count)

        def read_stack(client):
            return dict(scalar_fields(self.take(client, 10408)[3]))

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "CurrencyOwner")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0, 11: 0, 12: 0, 13: 0, 51: 0})
                self.assertTrue(game.grant_item("local", role, 802, 3))
                silver_guid = read_stack(client)[2]
                client.send(10894, use(silver_guid, 2) + integer(5, 1))
                client.send(10894, use(silver_guid, 2) + integer(4, 1))
                client.send(10894, use(silver_guid, 4))
                self.flush_commands(client)
                client.send(10894, use(silver_guid, 2))
                self.assertEqual(read_stack(client), {1: 802, 2: silver_guid, 3: 1, 4: 1})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 20000})
                for item, (field, amount) in amounts.items():
                    with self.subTest(item=item):
                        self.assertTrue(game.grant_item("local", role, item, 1))
                        request = use(read_stack(client)[2], 1)
                        client.send(10894, request)
                        self.assertEqual(read_stack(client)[4], 0)
                        self.assertEqual(self.take(client, 12432), {1: role, field: amount})
                        client.send(10894, request)
                        self.flush_commands(client)
                self.assertTrue(game.grant_item("local", role, 720, 1))
                unsupported = read_stack(client)
                client.send(10894, use(unsupported[2], 1))
                self.flush_commands(client)

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(read_stack(client), {1: 802, 2: silver_guid, 3: 1, 4: 1})
                self.assertEqual(read_stack(client), unsupported)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 20000, 11: 1000, 12: 1, 13: 98, 51: 20})
                request = use(silver_guid, 1)
                client.send(10894, request)
                self.assertEqual(read_stack(client)[4], 0)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 30000})
                client.send(10894, request)
                self.flush_commands(client)

    def test_currency_item_overflow_and_wallet_write_error_preserve_the_stack(self):
        bag = self.currency_items_from_tables()
        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "WalletRollback")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 12432)
                self.assertTrue(game.grant_item("local", role, 802, 1))
                guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                request = integer(1, 0) + integer(2, guid) + integer(3, 1)
                with closing(web.connect()) as database, database:
                    database.execute("INSERT INTO global_wallet VALUES (?, 0, ?)", (role, 2**63 - 10000))
                client.send(10894, request)
                self.flush_commands(client)
                with closing(web.connect()) as database, database:
                    self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid=?", (guid,))
                                     .fetchone()[0], 1)
                    self.assertEqual(database.execute("SELECT balance FROM global_wallet").fetchone()[0], 2**63 - 10000)
                    database.execute("UPDATE global_wallet SET balance=9")
                    database.execute("""
                        CREATE TRIGGER reject_voucher BEFORE UPDATE ON global_wallet
                        BEGIN SELECT RAISE(FAIL, 'test currency write failure'); END
                    """)
                client.send(10894, request)
                self.assertIsNone(client.receive())
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid=?", (guid,))
                                 .fetchone()[0], 1)
                self.assertEqual(database.execute("SELECT balance FROM global_wallet").fetchone()[0], 9)

    def mount_skin_items_from_tables(self, *, selection=None, enabled=True, mount_profile=None,
                                    auto_item=20136, fashion_id=91):
        from global_item_data import backpack_from_tables

        common = ("Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\t"
                  "IsSeasonLimit\tProfessionRequire\tSexReq\tClassID\tSubClassID\tBindType\tIsCanBatchUse\n")
        usable = ("Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tUseParamC\tUseParamD\t"
                  "UseParamE\tUseParamF\tCoolDownId\n")
        items = {auto_item: (1, 0, -1, 1), 20135: (999, 0, 10080, 1), 20137: (999, 1, 10080, 0),
                 20138: (1, 1, -1, 0), 20140: (1, 2, -1, 0)}
        for item, (stack, color_index, duration, flag) in items.items():
            common += f"{item}\t{stack}\t1\t1\t999\t-1\t0\t-1\t-1\t8\t1\t1\t0\n"
            usable += f"{item}\t221\t0\t1\t{fashion_id}\t{color_index}\t{duration}\t{flag}\t0\t0\t-1\n"
        (self.directory / "CommonItem_JD.txt").write_text(common, encoding="utf-8-sig")
        (self.directory / "UsableItem_JD.txt").write_text(usable, encoding="utf-8-sig")
        bag = {"slots": 4, "items": {str(item): {"bound": True} for item in (selection or items)}}
        profiles = {str(fashion_id): [22, 7, 1, -1, -1] if mount_profile is None else mount_profile}
        return backpack_from_tables(self.directory, bag, mount_skins=profiles if enabled else None)

    def test_scene_entry_opens_fashion_only_for_mount_skin_profiles(self):
        for name, bag, flags in (
                ("NoBackpack", None, {587: 0}),
                ("LegacyBackpack", self.mount_skin_items_from_tables(enabled=False), {587: 0}),
                ("MountWardrobe", self.mount_skin_items_from_tables(), {587: 0, 801: 1})):
            with self.subTest(name=name), self.serve(bag=bag) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name, profession=4)
                    self.read_scene(client, role, config=flags)

    def test_permanent_mount_skins_use_source_colors_and_survive_restart(self):
        bag = self.mount_skin_items_from_tables()
        unequipped = [(2, 2**64 - 1)] * 9 + [(3, 0)] * 9
        for item, index, color in ((20138, 1, 7), (20140, 2, 1)):
            with self.subTest(item=item):
                self.database = self.directory / f"game-{item}.sqlite3"
                expected_skin = [(1, 91), (2, 2**64 - 1), *((3, int(pos == index)) for pos in range(5)),
                                 (4, 100000000 + color)]

                with self.serve(bag=bag) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, "MountOwner", profession=4)
                        self.read_scene(client, role, config={587: 0, 801: 1})
                        client.send(10276, integer(1, 1))
                        client.send(1)
                        self.take(client, 11606)
                        self.assertEqual(self.take(client, 10431, repeated=True), unequipped)
                        self.take(client, 2)

                        kept = []
                        for rejected in (20136, 20137):
                            self.assertTrue(game.grant_item("local", role, rejected, 1))
                            stack = dict(scalar_fields(self.take(client, 10408)[3]))
                            kept.append(stack)
                            client.send(10894, integer(1, 0) + integer(2, stack[2]) + integer(3, 1))
                            self.flush_commands(client)

                        self.assertTrue(game.grant_item("local", role, item, 1))
                        stack = dict(scalar_fields(self.take(client, 10408)[3]))
                        self.assertEqual((stack[1], stack[3]), (item, 1))
                        request = integer(1, 0) + integer(2, stack[2]) + integer(3, 1)
                        client.send(10894, request)
                        self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 0)
                        add = self.take(client, 13062)
                        self.assertEqual(list(scalar_fields(add[1])), expected_skin)
                        client.send(10894, request)
                        self.flush_commands(client)

                        other = 20140 if item == 20138 else 20138
                        self.assertTrue(game.grant_item("local", role, other, 1))
                        duplicate = dict(scalar_fields(self.take(client, 10408)[3]))
                        kept.append(duplicate)
                        client.send(10894, integer(1, 0) + integer(2, duplicate[2]) + integer(3, 1))
                        self.flush_commands(client)
                    with closing(web.connect()) as database, database:
                        database.execute("ALTER TABLE global_mount_skins DROP COLUMN auto_mount_id")
                        database.execute("ALTER TABLE global_mount_skins DROP COLUMN charm_value")

                with self.serve(bag=self.mount_skin_items_from_tables(selection=(20136, 20137))) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                        self.read_scene(client, role, config={587: 0, 801: 1})
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        for stack in kept:
                            self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), stack)
                        client.send(1)
                        sync = self.take(client, 10431, repeated=True)
                        self.assertEqual(sync[0][0], 1)
                        self.assertEqual(list(scalar_fields(sync[0][1])), expected_skin)
                        self.assertEqual(sync[1:], unequipped)
                        self.take(client, 2)

                with self.serve(bag=self.mount_skin_items_from_tables(enabled=False)) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                        self.read_scene(client, role)
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        for stack in kept:
                            self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), stack)
                        self.flush_commands(client)

    def test_automatic_mount_appearance_uses_resource_metadata_and_survives_restart(self):
        for item, fashion, mount, base_charm, color, color_charm in (
                (20136, 91, 14, 10, 22, 4), (20731, 119, 17, 26, 13, 3)):
            with self.subTest(item=item):
                self.database = self.directory / f"game-{item}.sqlite3"
                profile = {"colors": [color, 7, 1, -1, -1], "mount_id": mount, "charm_value": base_charm,
                           "color_charm_values": [color_charm, 8, 4, 0, 0]}
                bag = self.mount_skin_items_from_tables(mount_profile=profile, auto_item=item, fashion_id=fashion)
                self.assertIsNone(bag.items[20135].mount_skin)
                no_mount = 2**64 - 1
                charm = {1: base_charm + color_charm, 2: 0}
                skin_prefix = [(1, fashion), (2, no_mount), (3, 1)]
                skin_suffix = [(4, 100000000 + color)]

                with self.serve(bag=bag) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, "AutoMountOwner", profession=4)
                        self.read_scene(client, role, config={587: 0, 801: 1})
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        self.assertNotIn(1, self.take(client, 10431))
                        self.assertEqual(self.take(client, 12336), {1: 0, 2: no_mount})
                        client.send(12356)
                        self.assertNotIn(160, dict(scalar_fields(self.take(client, 10333)[1])))
                        self.assertTrue(game.grant_item("local", role, item, 1))
                        stack = dict(scalar_fields(self.take(client, 10408)[3]))
                        request = integer(1, 0) + integer(2, stack[2]) + integer(3, 1)
                        client.send(10894, request)
                        self.assertEqual(self.take(client, 12299), {1: role, 2: mount, 3: fashion, 4: no_mount})
                        self.assertEqual(self.take(client, 12336), {1: mount, 2: no_mount})
                        add = self.take(client, 13062)
                        self.assertEqual(list(scalar_fields(add[1])), skin_prefix + [(3, 0)] * 49 + skin_suffix)
                        self.assertEqual(self.take(client, 12366), charm)
                        self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[1], no_mount)
                        client.send(12356)
                        self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[160], charm[1])
                        client.send(10894, request)
                        self.flush_commands(client)

                        self.assertTrue(game.grant_item("local", role, item, 1))
                        duplicate = dict(scalar_fields(self.take(client, 10408)[3]))
                        client.send(10894, integer(1, 0) + integer(2, duplicate[2]) + integer(3, 1))
                        self.flush_commands(client)

                legacy = self.mount_skin_items_from_tables(selection=(20137,), auto_item=item, fashion_id=fashion)
                with self.serve(bag=legacy) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                        self.read_scene(client, role, config={587: 0, 801: 1})
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), duplicate)
                        sync = self.take(client, 10431)
                        self.assertEqual(list(scalar_fields(sync[1])), skin_prefix + [(3, 0)] * 49 + skin_suffix)
                        self.assertEqual((sync[2], sync[3]), (no_mount, 0))
                        self.assertEqual(self.take(client, 12336), {1: mount, 2: no_mount})
                        self.assertEqual(self.take(client, 12366), charm)
                        client.send(12356)
                        self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[160], charm[1])
                        diagnostics = game.client_properties("local", role)["messages"]["10333"]["fields"]["160"]
                        self.assertEqual((diagnostics["status"], diagnostics["value"]), ("sent", charm[1]))
                        self.flush_commands(client)

    def test_selecting_the_same_mount_appearance_saves_its_new_configured_id(self):
        role_id, fashion_id = 1, 91
        with closing(sqlite3.connect(":memory:")) as database:
            create_mount_skin_schema(database)
            with database:
                collect_mount_skin(database, role_id, MountSkin(fashion_id, 0, 7, 3, auto_mount_id=14))
            with database:
                selected = mark_owned_mount(database, role_id, 29, {fashion_id: 29})
            self.assertEqual(selected, MountSkin(fashion_id, 0, 7, 3, auto_mount_id=29))
            self.assertEqual(load_mount_skins(database, role_id), [selected])

    def test_selecting_an_owned_mount_on_foot_persists_the_manual_choice(self):
        """Restore the manually selected Gale without mounting it on login."""
        scene = Scene(11, SPAWN, mount_min_level=1)
        bag = self.mount_skin_items_from_tables(selection=[20136, 20138], mount_profile={
            "colors": [22, 7, 1], "mount_id": 14, "charm_value": 10, "color_charm_values": [4, 8, 4],
        })
        config = {587: 0, 801: 1}
        request = integer(1, 14)
        no_mount = 2**64 - 1
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS)

        def acknowledge(client, selected):
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            wardrobe = self.take(client, 10431, repeated=True)
            self.assertEqual(self.take(client, 12336), {1: selected, 2: no_mount})
            if selected:
                self.assertEqual(self.take(client, 12366), {1: 18, 2: 0})
            self.take(client, 12432)
            return wardrobe

        with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "ManualMountChoice", profession=1)
            self.read_scene(client, role, config=config)
            acknowledge(client, 0)
            client.send(12139, request)
            self.flush_commands(client)

            self.assertTrue(game.grant_item("local", role, 20138, 1))
            guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
            client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
            self.take(client, 10408)
            owned = self.take(client, 13062)[1]
            client.send(12139, integer(1, 29))
            self.flush_commands(client)
            client.send(12139, request)
            client.send(1)
            self.assertEqual(self.take(client, 12373), {1: 14, 2: 0})
            self.assertEqual(self.take(client, 2), {})

        with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.assertEqual(self.take(client, 12035), config)
            self.take(client, 10954)
            player = self.take(client, 12507)
            self.assertNotIn(7, player)
            self.assertEqual((player[58], player[59]), (91, 100000007))
            self.assertIn((1, owned), acknowledge(client, 14))
            client.send(12826, request)
            self.assertEqual(self.take(client, 12299), {1: role, 2: 14, 3: 91, 4: 100000007})

    def test_owned_gale_riding_updates_a_peer_and_survives_restart(self):
        scene = Scene(11, SPAWN, mount_min_level=3)
        destination = Scene(12, (218, 353, 265))
        bag = self.mount_skin_items_from_tables(mount_profile={
            "colors": [22, 7, 1], "mount_id": 14, "charm_value": 10, "color_charm_values": [4, 8, 4],
        })
        options = dict(bag=bag, starting_stats=EARLY_CONQUEST_STARTING_STATS, extra_scenes=(destination,),
                       progression=EARLY_CONQUEST_PROGRESSION,
                       game_factory=partial(GlobalGameServer, scene_players=True))
        config = {587: 0, 801: 1}
        no_mount = 2**64 - 1
        request = integer(1, 14)

        def acknowledge(client, current=no_mount, auto=0):
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            self.take(client, 10431)
            self.assertEqual(self.take(client, 12336), {1: auto, 2: current})
            if auto:
                self.assertEqual(self.take(client, 12366), {1: 14, 2: 0})
            self.take(client, 12432)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as owner:
                self.take(owner, 10003)
                role = self.create(owner, "GaleRider", profession=9)
                self.read_scene(owner, role, config=config)
                acknowledge(owner)
                owner.send(12826, request)
                self.flush_commands(owner)

                self.assertTrue(game.grant_experience("local", role, 143))
                self.assertEqual(self.take(owner, 12432)[9], 102)
                self.assertEqual(self.take(owner, 10716), {1: role, 20: 2})
                self.assertEqual(self.take(owner, 11468), {1: 143})
                self.assertTrue(game.grant_item("local", role, 20136, 1))
                guid = dict(scalar_fields(self.take(owner, 10408)[3]))[2]
                owner.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                self.take(owner, 12299)
                self.assertEqual(self.take(owner, 12336), {1: 14, 2: no_mount})
                for message in (13062, 12366, 10408):
                    self.take(owner, message)
                owner.send(12826, request)
                self.flush_commands(owner)
                with closing(web.connect()) as database:
                    saved = database.execute("""
                        SELECT auto_mount_id, riding FROM global_mount_skins WHERE character_id = ?
                    """, (role,)).fetchone()
                    self.assertEqual(tuple(saved), (14, 0))
                self.assertTrue(game.grant_experience("local", role, 5))
                self.assertEqual(self.take(owner, 12432)[9], 2)
                self.assertEqual(self.take(owner, 10716), {1: role, 20: 3})
                self.assertEqual(self.take(owner, 11468), {1: 5})
                owner.send(11064, request)
                self.assertEqual(self.take(owner, 12299), {1: role, 2: no_mount})
                owner.send(12826, integer(1, 29))
                self.flush_commands(owner)

                _, observer_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, observer_ticket) as observer:
                    self.take(observer, 10003)
                    other = self.create(observer, "NearbyMountViewer", profession=4)
                    self.read_scene(observer, other, config=config)
                    acknowledge(observer)
                    self.assertEqual(self.take(observer, 12507)[4], role)
                    self.assertEqual(self.take(owner, 12507)[4], other)
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_role_stats SET level = 3 WHERE character_id = ?", (other,))
                    observer.send(12826, request)
                    self.flush_commands(observer)

                    riding = {1: role, 2: 14, 3: 91, 4: 100000022}
                    for message, expected in ((12826, riding), (11064, {1: role, 2: no_mount}), (12826, riding)):
                        owner.send(message, request)
                        self.assertEqual(self.take(owner, 12299), expected)
                        self.assertEqual(self.take(observer, 12299), expected)
                    owner.send(12826, request)
                    self.flush_commands(owner)

        with self.serve(scene, **options) as (web, game):
            for mounted in (True, False):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as owner:
                    self.take(owner, 10003)
                    owner.send(11271, integer(1, role))
                    self.take(owner, 12354)
                    self.assertEqual(self.take(owner, 12035), config)
                    self.take(owner, 10954)
                    player = self.take(owner, 12507)
                    self.assertEqual((player[4], player.get(7), player[58], player[59]),
                                     (role, 14 if mounted else None, 91, 100000022))
                    self.assertEqual(dict(scalar_fields(player[1]))[11], 3)
                    acknowledge(owner, current=14 if mounted else no_mount, auto=14)
                    if mounted:
                        owner.send(11064, request)
                        self.assertEqual(self.take(owner, 12299), {1: role, 2: no_mount})
                    else:
                        owner.send(12826, request)
                        self.assertEqual(self.take(owner, 12299), riding)
                        self.assertTrue(game.transfer_role("local", role, destination.class_id))
                        self.assertEqual(self.take(owner, 10954)[1], destination.class_id)
                        self.assertNotIn(7, self.take(owner, 12507))
                        acknowledge(owner, auto=14)
                        owner.send(12826, request)
                        self.flush_commands(owner)

    def test_mount_skin_use_rolls_back_ownership_when_backpack_write_fails(self):
        bag = self.mount_skin_items_from_tables(mount_profile={
            "colors": [22, 7, 1], "mount_id": 14, "charm_value": 10, "color_charm_values": [4, 8, 4],
        })
        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "MountRollback", profession=4)
                self.read_scene(client, role, config={587: 0, 801: 1})
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 10431)
                self.assertEqual(self.take(client, 12336), {1: 0, 2: 2**64 - 1})
                self.assertTrue(game.grant_item("local", role, 20136, 1))
                guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                with closing(web.connect()) as database, database:
                    database.execute(f"""
                        CREATE TRIGGER reject_mount_item BEFORE DELETE ON global_bag WHEN OLD.guid = {guid}
                        BEGIN SELECT RAISE(FAIL, 'test backpack write failure'); END
                    """)
                client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                self.assertIsNone(client.receive())
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_mount_skins").fetchone()[0], 0)
                self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid=?", (guid,))
                                 .fetchone()[0], 1)

    def test_ap_potions_use_source_effects_and_persist_without_exceeding_the_level_cap(self):
        from global_item_data import backpack_from_tables

        tables = {
            "CommonItem": (
                "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
                "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\n"
                "705\t999\t1\t1\t999\t-1\t0\t-1\t-1\n"
                "706\t999\t1\t1\t999\t-1\t0\t-1\t-1\n"
                "6200\t9999\t1\t1\t999\t-1\t0\t-1\t-1\n"
                "7100\t9999\t0\t17\t999\t-1\t0\t-1\t-1\n"
            ),
            "UsableItem": (
                "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
                "705\t283\t0\t1\t50\t0\t-1\n"
                "706\t283\t0\t1\t100\t0\t-1\n"
            ),
        }
        for table, rows in tables.items():
            (self.directory / f"{table}_JD.txt").write_text(rows, encoding="utf-8-sig")
        selection = {"slots": 4, "items": {str(item): {"bound": item != 7100} for item in (705, 706, 6200, 7100)}}
        bag = backpack_from_tables(self.directory, selection)
        scene = Scene(93, (118, 273, 303))
        profile = {
            "starting_vigor": 0, "min_role_level": 17, "gather_level": 1, "cooking_level": 1,
            "source": {"scene_class": 93, "pos_id": 7, "index": 0, "position": [118, 273, 303],
                       "radius": 3, "item_id": 7100, "quantity": 10, "vigor": 10, "skill_level": 1},
            "recipe": {"item_id": 6200, "quantity": 50, "material_id": 7100,
                       "material_quantity": 5, "vigor": 5, "skill_level": 1},
        }
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS)
        requests = {}
        with serve(craft=profile) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "APCollector")
                self.read_scene(client, role, class_id=93)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                client.send(10276, integer(1, 1))
                for message in (11606, 12432, 12331, 12143, 12432):
                    self.take(client, message)
                for item, quantity in ((705, 4), (706, 2)):
                    self.assertTrue(game.grant_item("local", role, item, quantity))
                    stack = dict(scalar_fields(self.take(client, 10408)[3]))
                    requests[item] = integer(1, 0) + integer(2, stack[2])
                    client.send(10894, requests[item] + integer(3, 1))
                    self.flush_commands(client)

        profile["ap_caps"] = {"17": 260}
        for starting, counts in ((0, (4, 2)), (250, (1, 1))):
            with serve(craft=profile) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.read_scene(client, role, level=17, class_id=93)
                    client.send(10276, integer(1, 1))
                    self.take(client, 11606)
                    self.assertEqual([dict(scalar_fields(self.take(client, 10408)[3]))[4] for _ in counts], list(counts))
                    self.assertEqual(self.take(client, 12432), {1: role, 50: starting})
                    for message in (12331, 12143, 12432):
                        self.take(client, message)
                    if starting == 0:
                        for item, count, remaining, value in ((705, 2, 2, 100), (706, 1, 1, 200), (705, 1, 1, 250)):
                            client.send(10894, requests[item] + integer(3, count))
                            self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], remaining)
                            self.assertEqual(self.take(client, 12432), {1: role, 50: value})
                            self.flush_commands(client)
                            if value == 200:
                                client.send(10894, requests[705] + integer(3, 2))
                                self.flush_commands(client)
                    client.send(10894, requests[706] + integer(3, 1))
                    self.flush_commands(client)
                    with closing(web.connect()) as database:
                        self.assertEqual(database.execute("SELECT vigor FROM global_craft_roles WHERE role_id=?",
                                                          (role,)).fetchone()[0], 250)
                        self.assertEqual(database.execute("SELECT count(*) FROM global_bag_cooldowns").fetchone()[0], 0)

    def test_contribution_consumables_fund_life_skill_ranks(self):
        from dataclasses import replace

        from global_craft import COOKING, HERB_GATHERING, PRODUCT_DRUG, craft_ranks
        from global_item_data import backpack_from_tables

        tables = {
            "CommonItem": (
                "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
                "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\tIsCanBatchUse\n"
                "707\t9999\t1\t17\t999\t-1\t0\t-1\t-1\t1\n"
                "858\t999\t1\t20\t999\t-1\t0\t-1\t-1\t1\n"
                "6200\t9999\t1\t1\t999\t-1\t0\t-1\t-1\t0\n"
                "7100\t9999\t0\t17\t999\t-1\t0\t-1\t-1\t0\n"
            ),
            "UsableItem": (
                "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
                "707\t232\t0\t1\t1\t1\t-1\n"
                "858\t232\t0\t1\t10\t10\t-1\n"
            ),
        }
        for table, rows in tables.items():
            (self.directory / f"{table}_JD.txt").write_text(rows, encoding="utf-8-sig")
        selection = {"slots": 4, "items": {str(item): {"bound": item != 7100} for item in (707, 858, 6200, 7100)}}
        bag = backpack_from_tables(self.directory, selection)
        scene = Scene(93, (118, 273, 303))
        profile = {
            "starting_vigor": 20, "min_role_level": 17, "gather_level": 0, "cooking_level": 0,
            "source": {"scene_class": 93, "pos_id": 7, "index": 0, "position": [118, 273, 303],
                       "radius": 3, "item_id": 7100, "quantity": 10, "vigor": 10, "skill_level": 1},
            "recipe": {"item_id": 6200, "quantity": 50, "material_id": 7100,
                       "material_quantity": 5, "vigor": 5, "skill_level": 1},
            "rank_up": {"starting_contribution": 0, "rows": {
                "2001": {"player_level": 17, "contribution": 1, "silver": 1000},
            }},
        }
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS, craft=profile)
        requests = {}
        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "Contribution")
                self.read_scene(client, role, class_id=93)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=17 WHERE character_id=?", (role,))
                    database.execute("INSERT INTO global_wallet VALUES (?,0,2000)", (role,))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 32: 0, 50: 20})
                for message in (12331, 12143, 12432, 12432):
                    self.take(client, message)
                for item, quantity in ((707, 3), (858, 1)):
                    self.assertTrue(game.grant_item("local", role, item, quantity))
                    guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                    requests[item] = integer(1, 0) + integer(2, guid)

                client.send(12358, integer(1, 2))
                client.send(10894, requests[858] + integer(3, 1))
                client.send(10894, requests[707] + integer(3, 4))
                self.flush_commands(client)
                client.send(10894, requests[707] + integer(3, 2))
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 1)
                self.assertEqual(self.take(client, 12432), {1: role, 32: 2})
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    updated_profile = replace(game.craft, gather_level=2, cooking_level=3, potion_level=4)
                    self.assertEqual(craft_ranks(database, role, updated_profile),
                                     ({HERB_GATHERING: 2, COOKING: 3, PRODUCT_DRUG: 4}, 2))
                client.send(12358, integer(1, 2))
                self.assertEqual(self.take(client, 12432), {1: role, 10: 1000})
                self.assertEqual(self.take(client, 10724), {1: 2, 2: 1, 3: 1})
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=20 WHERE character_id=?", (role,))
                    database.execute("ALTER TABLE global_craft_ranks DROP COLUMN product_drug")

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=20, class_id=93)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                for item in (707, 858):
                    stack = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual((stack[1], stack[4]), (item, 1))
                self.assertEqual(self.take(client, 12432), {1: role, 32: 1, 50: 20})
                self.assertEqual(self.take(client, 12331), {2: 1, 4: 0, 8: 0, 9: 0})
                self.take(client, 12143)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 1000})
                self.take(client, 12432)

                client.send(10894, requests[858] + integer(3, 1))
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 0)
                self.assertEqual(self.take(client, 12432), {1: role, 32: 11})
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    saved_rank = database.execute("SELECT gathering,contribution FROM global_craft_ranks WHERE role_id=?",
                                                  (role,)).fetchone()
                    saved_items = database.execute("SELECT item_id,quantity FROM global_bag WHERE character_id=?",
                                                   (role,)).fetchall()
                    self.assertEqual(tuple(saved_rank), (1, 11))
                    updated_profile = replace(game.craft, potion_level=4)
                    self.assertEqual(craft_ranks(database, role, updated_profile),
                                     ({HERB_GATHERING: 1, COOKING: 0, PRODUCT_DRUG: 4}, 11))
                    self.assertEqual(list(map(tuple, saved_items)), [(707, 1)])
                    self.assertEqual(database.execute("SELECT count(*) FROM global_bag_cooldowns").fetchone()[0], 0)

    def test_table_backpack_restores_mana_and_keeps_health_cooldown_independent(self):
        from global_item_data import backpack_from_tables

        tables = {
            "CommonItem": (
                "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
                "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\n"
                "71001\t5\t1\t1\t9\t-1\t0\t-1\t-1\n"
                "71002\t5\t1\t1\t9\t-1\t0\t-1\t-1\n"
                "71003\t5\t1\t2\t9\t-1\t0\t-1\t-1\n"
            ),
            "UsableItem": (
                "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
                "71001\t202\t0\t1\t1\t17\t7\n"
                "71002\t202\t0\t1\t2\t27\t8\n"
                "71003\t202\t0\t1\t2\t39\t8\n"
            ),
            "CoolDownTimeInfo": "Id\tCDTime\n7\t15400\n8\t22000\n",
        }
        for table, rows in tables.items():
            (self.directory / f"{table}_JD.txt").write_text(rows, encoding="utf-8-sig")
        quantities = {71001: 2, 71002: 3, 71003: 1}
        selection = {"slots": 3, "items": {str(item): {"bound": True} for item in quantities}}
        bag = backpack_from_tables(self.directory, selection)

        def state(web, role):
            with closing(web.connect()) as database:
                stats = database.execute("SELECT hp, mp FROM global_role_stats WHERE character_id = ?", (role,))
                stacks = database.execute("""
                    SELECT slot, item_id, guid, bound, quantity FROM global_bag WHERE character_id = ? ORDER BY slot
                """, (role,))
                cooldowns = database.execute("""
                    SELECT cooldown_id, expires_at FROM global_bag_cooldowns WHERE character_id = ? ORDER BY cooldown_id
                """, (role,))
                return tuple(stats.fetchone()), list(map(tuple, stacks)), list(map(tuple, cooldowns))

        with self.serve(bag=bag, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TableMana")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 12432)
                requests = {}
                for item, quantity in quantities.items():
                    self.assertTrue(game.grant_item("local", role, item, quantity))
                    guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                    requests[item] = integer(1, 0) + integer(2, guid) + integer(3, 1)

                before = state(web, role)
                client.send(10894, requests[71002])
                self.flush_commands(client)
                self.assertEqual(state(web, role), before)
                with closing(web.connect()) as database:
                    database.execute("UPDATE global_role_stats SET mp = 0 WHERE character_id = ?", (role,))
                before = state(web, role)
                client.send(10894, requests[71003])
                self.flush_commands(client)
                self.assertEqual(state(web, role), before)

                client.send(10894, requests[71002])
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 2)
                fields = self.take(client, 12432)
                self.assertEqual((fields[2], fields[3]), (49, 27))
                self.assertEqual(self.take(client, 10241), {1: 8, 2: 22000})
                before = state(web, role)
                client.send(10894, requests[71002])
                self.flush_commands(client)
                self.assertEqual(state(web, role), before)

                with closing(web.connect()) as database:
                    database.execute("UPDATE global_role_stats SET hp = 12 WHERE character_id = ?", (role,))
                client.send(10894, requests[71001])
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 1)
                fields = self.take(client, 12432)
                self.assertEqual((fields[2], fields[3]), (29, 27))
                self.assertEqual(self.take(client, 10241), {1: 7, 2: 15400})
                with closing(web.connect()) as database:
                    database.execute("UPDATE global_role_stats SET mp = 55 WHERE character_id = ?", (role,))
                    database.execute("UPDATE global_bag_cooldowns SET expires_at = 0 WHERE cooldown_id = 8")
                client.send(10894, requests[71002])
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 1)
                fields = self.take(client, 12432)
                self.assertEqual((fields[2], fields[3]), (29, 61))
                self.assertEqual(self.take(client, 10241), {1: 8, 2: 22000})
                saved = state(web, role)

        with self.serve(bag=bag, starting_stats=LAB_STARTING_STATS) as (web, game):
            self.assertEqual(state(web, role), saved)
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                for slot, item, guid, bound, quantity in saved[1]:
                    message = self.take(client, 10408)
                    self.assertEqual(message[2], slot)
                    self.assertEqual(dict(scalar_fields(message[3])), {1: item, 2: guid, 3: bound, 4: quantity})
                for limit, cooldown_id in ((15400, 7), (22000, 8)):
                    cooldown = self.take(client, 10241)
                    self.assertEqual(cooldown[1], cooldown_id)
                    self.assertTrue(0 < cooldown[2] <= limit)
                fields = self.take(client, 12432)
                self.assertEqual((fields[2], fields[3]), saved[0])

                with closing(web.connect()) as database:
                    database.execute("UPDATE global_role_stats SET mp = 20 WHERE character_id = ?", (role,))
                    database.execute("UPDATE global_bag_cooldowns SET expires_at = 0 WHERE cooldown_id = 8")
                    database.execute("""
                        CREATE TRIGGER reject_mana BEFORE UPDATE OF mp ON global_role_stats
                        BEGIN SELECT RAISE(FAIL, 'test mana write failure'); END
                    """)
                before = state(web, role)
                client.send(10894, requests[71002])
                self.assertIsNone(client.receive())
            self.assertEqual(state(web, role), before)

    def equipment_catalog(self):
        from global_item_data import backpack_from_tables

        (self.directory / "CommonItem_JD.txt").write_text(
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\t"
            "IsSeasonLimit\tProfessionRequire\tSexReq\tClassID\tSubClassID\tBindType\tUniqueEquip\n"
            "71001\t1\t0\t1\t999\t-1\t0\t1\t-1\t1\t1\t1\t0\n"
            "71002\t1\t0\t1\t999\t-1\t0\t2\t-1\t1\t1\t1\t0\n"
            "71003\t1\t0\t1\t999\t-1\t0\t-1\t-1\t1\t1\t0\t0\n",
            encoding="utf-8",
        )
        (self.directory / "UsableItem_JD.txt").write_text(
            "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n",
            encoding="utf-8",
        )
        selection = {"slots": 2, "items": {
            "71001": {"bound": True}, "71002": {"bound": True}, "71003": {"bound": False},
        }}
        return backpack_from_tables(self.directory, selection)

    def test_authored_physical_attack_tracks_the_private_equipped_weapon(self):
        """Restore the same weapon and exact derived range on reconnect."""
        from global_item_data import backpack_from_tables

        self.equipment_catalog()
        selection = {"slots": 2, "physical_attack_base": [24, 31], "items": {
            "71001": {"bound": True, "physical_attack_bonus": [3, 5]},
            "71003": {"bound": False, "physical_attack_bonus": [7, 11]},
        }}
        bag = backpack_from_tables(self.directory, selection)
        serve = partial(self.serve, bag=bag, starting_stats=LAB_STARTING_STATS)

        def attack(web, token):
            """Read the selected role's server-authored HTTP range."""
            status, state = request(web.server_port, "GET", path, token)
            self.assertEqual(status, 200)
            return state.get("physical_attack")

        base = {"base": [24, 31], "effective": [24, 31], "weapon_guid": None}
        with serve() as (web, game):
            role = game.create_role("local", "Training Range", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            path = f"/characters/{role}/client-properties"
            for item in (71001, 71003):
                self.assertTrue(game.grant_item("local", role, item, 1))
            foreign, _ = self.ticket(web, OTHER_KEY)
            self.assertEqual(request(web.server_port, "GET", path, foreign)[0], 404)
            with self.gem_socket_client(web, game, role) as (token, client, slots):
                first, second = [stack[2] for stack in slots.values()]
                self.assertEqual(attack(web, token), base)
                client.send(11816, integer(1, first))
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(attack(web, token), base | {"effective": [27, 36], "weapon_guid": first})
                client.send(11816, integer(1, second))
                self.take(client, 10716)
                self.take(client, 10408)
                self.take(client, 10408)
                second_range = base | {"effective": [31, 42], "weapon_guid": second}
                self.assertEqual(attack(web, token), second_range)

        with serve() as (web, game), self.gem_socket_client(web, game, role) as (token, client, slots):
            self.assertEqual(slots[1, 0][2], second)
            self.assertEqual(attack(web, token), second_range)
            client.send(10657, integer(1, second))
            self.take(client, 10408)
            self.take(client, 10408)
            self.assertEqual(attack(web, token), base)

        for invalid in ([2, 1], [True, 4], [-1, 2], [0, 2**31 - 1], [4]):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "physical attack"):
                    backpack_from_tables(self.directory, selection | {"physical_attack_base": invalid})
                items = selection["items"] | {"71003": {"bound": False, "physical_attack_bonus": invalid}}
                with self.assertRaisesRegex(ValueError, "physical attack"):
                    backpack_from_tables(self.directory, selection | {"items": items})

    def test_exact_weapon_attack_updates_the_role_on_equip_unequip_and_restart(self):
        """Publish the exact attack only when the profile has a single value."""
        from global_item_data import backpack_from_tables

        self.equipment_catalog()
        bag = backpack_from_tables(self.directory, {"slots": 2, "physical_attack_base": [23, 23], "items": {
            "71001": {"bound": True, "physical_attack_bonus": [6, 6]},
            "71003": {"bound": False, "physical_attack_bonus": [9, 9]},
        }})
        serve = partial(self.serve, bag=bag, starting_stats=LAB_STARTING_STATS)
        with serve() as (web, game):
            role = game.create_role("local", "Training Point", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for item in (71001, 71003):
                self.assertTrue(game.grant_item("local", role, item, 1))
            with self.gem_socket_client(web, game, role, expected_live={39: 23}) as (_, client, slots):
                first, second = [stack[2] for stack in slots.values()]
                client.send(11816, integer(1, first))
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(self.take(client, 12432)[39], 29)
                client.send(11816, integer(1, second))
                self.take(client, 10716)
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(self.take(client, 12432)[39], 32)

        with serve() as (web, game):
            with self.gem_socket_client(web, game, role, expected_live={39: 32}) as (token, client, slots):
                self.assertEqual(slots[1, 0][2], second)
                client.send(10657, integer(1, second))
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(self.take(client, 12432)[39], 23)
                status, state = request(web.server_port, "GET", f"/characters/{role}/client-properties", token)
                self.assertEqual(status, 200)
                self.assertEqual(state["messages"]["12432"]["fields"]["39"]["value"], 23)
                self.assertEqual(state["physical_attack"], {"base": [23, 23], "effective": [23, 23],
                                                            "weapon_guid": None})

        mixed = backpack_from_tables(self.directory, {"slots": 2, "physical_attack_base": [23, 23], "items": {
            "71001": {"bound": True, "physical_attack_bonus": [6, 7]},
            "71003": {"bound": False, "physical_attack_bonus": [9, 9]},
        }})
        with self.serve(bag=mixed, starting_stats=LAB_STARTING_STATS) as (web, game):
            with self.gem_socket_client(web, game, role, expected_live={39: None}) as (token, _, _):
                status, state = request(web.server_port, "GET", f"/characters/{role}/client-properties", token)
                self.assertEqual(status, 200)
                self.assertEqual(state["messages"]["12432"]["fields"]["39"]["status"], "unset")

    def test_authored_weapon_strength_follows_equip_and_unequip_without_changing_base_stats(self):
        """Report the configured equipped weapon bonus in both private stat views."""
        from global_item_data import backpack_from_tables

        self.equipment_catalog()
        bag = backpack_from_tables(self.directory, {"slots": 2, "items": {
            "71001": {"bound": True, "strength_bonus": 3}, "71003": {"bound": False},
        }})

        def strength_view(client, web, token):
            client.send(12356)
            view = dict(scalar_fields(self.take(client, 10333)[1]))
            status, diagnostic = request(web.server_port, "GET", f"/characters/{role}/client-properties", token)
            self.assertEqual(status, 200)
            self.assertEqual(diagnostic["messages"]["10333"]["fields"]["13"]["value"], view[13])
            return view

        def acknowledge(client):
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            stacks = [dict(scalar_fields(self.take(client, 10408)[3])) for _ in range(2)]
            self.take(client, 12432)
            return {stack[1]: stack[2] for stack in stacks}

        serve = partial(self.serve, bag=bag, starting_stats=LAB_STARTING_STATS)
        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TrainingWeapon")
                self.read_scene(client, role)
                for item in (71001, 71003):
                    self.assertTrue(game.grant_item("local", role, item, 1))
                guids = acknowledge(client)
                baseline = strength_view(client, web, token)
                self.assertEqual(baseline[13], 7)
                client.send(11816, integer(1, guids[71001]))
                self.take(client, 10408)
                self.take(client, 10408)
                with_bonus = baseline | {13: 10}
                self.assertEqual(strength_view(client, web, token), with_bonus)
                self.assertEqual(game.role("local", role)["strength"], 7)
                self.assertEqual(request(web.server_port, "GET", f"/characters/{role}/client-properties", other)[0], 404)

        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                self.assertEqual(acknowledge(client), guids)
                self.assertEqual(strength_view(client, web, token), with_bonus)
                client.send(10657, integer(1, guids[71001]))
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(strength_view(client, web, token), baseline)
                client.send(11816, integer(1, guids[71003]))
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(strength_view(client, web, token), baseline)
                self.assertEqual(game.role("local", role)["strength"], 7)

    def test_authored_set_strength_tracks_worn_pieces_and_reconnects(self):
        """Apply the set strength only while at least two matching pieces are worn."""
        from global_item_data import backpack_from_tables

        self.equipment_catalog()
        with (self.directory / "CommonItem_JD.txt").open("a", encoding="utf-8") as table:
            table.write("71004\t1\t0\t1\t999\t-1\t0\t-1\t-1\t1\t1\t0\t0\n")
        bag = backpack_from_tables(self.directory, {"slots": 3, "items": {
            "71001": {"bound": True, "strength_bonus": 3},
            "71003": {"bound": False, "equipment_slot": 1},
            "71004": {"bound": False},
        }, "equipment_set": {"item_ids": [71001, 71003], "pieces": 2, "strength_bonus": 5}})

        def strength_view(client, web, token):
            """Read and compare both private projections for the selected role."""
            client.send(12356)
            view = dict(scalar_fields(self.take(client, 10333)[1]))
            status, diagnostic = request(web.server_port, "GET", f"/characters/{role}/client-properties", token)
            self.assertEqual(status, 200)
            self.assertEqual(diagnostic["messages"]["10333"]["fields"]["13"]["value"], view[13])
            return view

        def acknowledge(client):
            """Load the initial snapshots of the three item instances."""
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            stacks = [dict(scalar_fields(self.take(client, 10408)[3])) for _ in range(3)]
            self.take(client, 12432)
            return {stack[1]: stack[2] for stack in stacks}

        def change(client, opcode, item_id, *, swap=False):
            """Move an instance and wait for both updated slots."""
            client.send(opcode, integer(1, guids[item_id]))
            if swap:
                self.take(client, 10716)
            self.take(client, 10408)
            self.take(client, 10408)

        serve = partial(self.serve, bag=bag, starting_stats=LAB_STARTING_STATS)
        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TrainingSet")
                self.read_scene(client, role)
                for item in (71001, 71003, 71004):
                    self.assertTrue(game.grant_item("local", role, item, 1))
                guids = acknowledge(client)
                baseline = strength_view(client, web, token)
                self.assertEqual(baseline[13], 7)
                change(client, 11816, 71001)
                self.assertEqual(strength_view(client, web, token), baseline | {13: 10})
                change(client, 11816, 71003)
                self.assertEqual(strength_view(client, web, token), baseline | {13: 15})
                self.assertEqual(game.role("local", role)["strength"], 7)

        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                self.assertEqual(acknowledge(client), guids)
                self.assertEqual(strength_view(client, web, token), baseline | {13: 15})
                with closing(web.connect()) as database:
                    equipment = database.execute(
                        "SELECT slot, item_id, guid FROM global_equipment WHERE character_id = ? ORDER BY slot",
                        (role,),
                    ).fetchall()
                    self.assertEqual([tuple(row) for row in equipment], [
                        (0, 71001, guids[71001]), (1, 71003, guids[71003]),
                    ])
                change(client, 11816, 71004, swap=True)
                self.assertEqual(strength_view(client, web, token), baseline)
                change(client, 11816, 71001, swap=True)
                self.assertEqual(strength_view(client, web, token), baseline | {13: 15})
                change(client, 10657, 71003)
                self.assertEqual(strength_view(client, web, token), baseline | {13: 10})
                self.assertEqual(game.role("local", role)["strength"], 7)

    def test_authored_set_strength_ignores_a_piece_in_its_old_slot(self):
        """Keep a saved piece in its previous slot out of the new set count."""
        from global_item_data import backpack_from_tables

        old_bag = self.equipment_catalog()
        new_bag = backpack_from_tables(self.directory, {"slots": 2, "items": {
            "71001": {"bound": True}, "71003": {"bound": False, "equipment_slot": 1},
        }, "equipment_set": {"item_ids": [71001, 71003], "pieces": 2, "strength_bonus": 5}})
        with self.serve(bag=old_bag, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "Slot Migrant")
                self.read_scene(client, role)
                for _ in range(2):
                    self.assertTrue(game.grant_item("local", role, 71003, 1))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                guids = [dict(scalar_fields(self.take(client, 10408)[3]))[2] for _ in range(2)]
                self.take(client, 12432)
                client.send(11816, integer(1, guids[0]))
                self.take(client, 10408)
                self.take(client, 10408)

        with self.serve(bag=new_bag, starting_stats=LAB_STARTING_STATS) as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 10408)
                self.take(client, 10408)
                self.take(client, 12432)
                client.send(11816, integer(1, guids[1]))
                self.take(client, 10408)
                self.take(client, 10408)
                path = f"/characters/{role}/client-properties"
                status, diagnostic = request(web.server_port, "GET", path, token)
                self.assertEqual(status, 200)
                self.assertEqual(diagnostic["messages"]["10333"]["fields"]["13"]["value"], 7)
                self.assertEqual(game.role("local", role)["strength"], 7)

    def gem_socket_profile(self, **overrides):
        """Build a backpack and equipment profile from invented item records.

        Args:
            **overrides: Field overrides for the single socket rule.
        Returns:
            The optional socket and two synthetic weapon definitions.
        """
        from global_item_data import backpack_from_tables

        (self.directory / "CommonItem_JD.txt").write_text(
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\t"
            "IsSeasonLimit\tProfessionRequire\tSexReq\tClassID\tSubClassID\tBindType\tUniqueEquip\n"
            "830201\t1\t0\t1\t9\t-1\t0\t-1\t-1\t1\t1\t1\t0\n"
            "830202\t2\t0\t1\t9\t-1\t0\t-1\t-1\t2\t1\t1\t0\n"
            "830203\t1\t0\t1\t9\t-1\t0\t-1\t-1\t1\t1\t0\t0\n",
            encoding="utf-8",
        )
        (self.directory / "UsableItem_JD.txt").write_text(
            "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n",
            encoding="utf-8",
        )
        return backpack_from_tables(self.directory, {"slots": 8, "items": {
            "830201": {"bound": True, "strength_bonus": 2},
            "830202": {"bound": True},
            "830203": {"bound": False, "strength_bonus": 3},
        }, "gem_socket": {"item_id": 830201, "gem_id": 830202, "strength_bonus": 5} | overrides})

    def test_authored_gem_socket_rejects_invalid_profile_options(self):
        """Refuse a socket without a compatible bound item and positive bonus."""
        for overrides in ({"item_id": 830203}, {"gem_id": 830201}, {"gem_id": 830203},
                          {"gem_id": 999999}, {"strength_bonus": True}, {"slot_count": 2}):
            with self.subTest(overrides=overrides):
                with self.assertRaisesRegex(ValueError, "Gem socket|gem socket"):
                    self.gem_socket_profile(**overrides)

    @contextmanager
    def gem_socket_client(self, web, game, role, *, expected_live=None):
        """Enter the scene with a new session and read the complete inventory.

        Args:
            web: Local HTTP server that issues the session and game ticket.
            game: Local game server.
            role: Authenticated character to select.
            expected_live: Optional field values in the initial attribute update.

        Yields:
            The bearer token, connected client, and bag-and-equipment snapshots.
        """
        token, ticket = self.ticket(web, TEST_KEY)
        status, inventory = request(web.server_port, "GET", f"/characters/{role}/inventory", token)
        self.assertEqual(status, 200)
        with self.connect(game, ticket) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role)
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            slots = {}
            while True:
                message, body = client.receive()
                if message == 1:
                    client.send(2)
                    continue
                if message == 12432:
                    if expected_live is not None:
                        fields = dict(scalar_fields(body))
                        self.assertEqual({tag: fields.get(tag) for tag in expected_live}, expected_live)
                    break
                self.assertEqual(message, 10408)
                fields = dict(scalar_fields(body))
                slots[fields[1], fields[2]] = dict(scalar_fields(fields[3]))
            self.assertEqual([stack[2] for (pack, _), stack in slots.items() if pack == 0],
                             [stack["guid"] for stack in inventory["items"]])
            yield token, client, slots

    def gem_socket_strength(self, web, role, token, client):
        """Read the same private strength from the existing HTTP and game views.

        Args:
            web: Local HTTP server.
            role: Character selected by the connected client.
            token: Bearer token for the character owner.
            client: Connected private game client.
        Returns:
            The private view's strength value.
        """
        client.send(12356)
        strength = dict(scalar_fields(self.take(client, 10333)[1]))[13]
        status, diagnostic = request(web.server_port, "GET", f"/characters/{role}/client-properties", token)
        self.assertEqual(status, 200)
        self.assertEqual(diagnostic["messages"]["10333"]["fields"]["13"]["value"], strength)
        return strength

    def test_authored_gem_socket_spends_once_and_tracks_the_worn_item_guid(self):
        """Scope installation and private stats to the eligible equipment instance."""
        item_id, gem_id, ordinary_id = 830201, 830202, 830203
        serve = partial(self.serve, bag=self.gem_socket_profile(), starting_stats=LAB_STARTING_STATS)
        with serve() as (web, game):
            role = game.create_role("local", "Test Gemsmith", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for item, amount in ((item_id, 2), (gem_id, 3), (ordinary_id, 1)):
                self.assertTrue(game.grant_item("local", role, item, amount))
            other, _ = self.ticket(web, OTHER_KEY)
            with self.gem_socket_client(web, game, role) as (token, client, slots):
                first, second = [stack[2] for stack in slots.values() if stack[1] == item_id]
                gem_stack, spare_gem = [stack[2] for stack in slots.values() if stack[1] == gem_id]
                ordinary, = [stack[2] for stack in slots.values() if stack[1] == ordinary_id]
                path = f"/characters/{role}/gem-socket/{first}"
                send = partial(request, web.server_port)
                empty = {"guid": first, "item_id": item_id, "gem_item_id": None}
                occupied = empty | {"gem_item_id": gem_id}
                order = {"gem_guid": gem_stack}
                self.assertEqual(send("GET", path, token), (200, empty))
                self.assertEqual(send("GET", path, other), (404, {"error": "character_not_found"}))
                self.assertEqual(send("POST", path, token, order),
                                 (409, {"error": "gem_socket_equipment_required"}))
                self.assertEqual(send("POST", path, token, order | {"slot": 2}),
                                 (400, {"error": "invalid_gem_socket_request"}))
                inventory_path = f"/characters/{role}/inventory"
                before_equip = send("GET", inventory_path, token)[1]
                self.assertEqual(self.gem_socket_strength(web, role, token, client), 7)

                client.send(11816, integer(1, first))
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(self.gem_socket_strength(web, role, token, client), 9)
                self.assertEqual(send("POST", f"/characters/{role}/gem-socket/{ordinary}", token, order),
                                 (404, {"error": "gem_socket_item_unavailable"}))
                self.assertEqual(send("POST", path, token, {"gem_guid": ordinary}),
                                 (409, {"error": "gem_socket_gem_unavailable"}))
                self.assertEqual(send("POST", path, other, order), (404, {"error": "character_not_found"}))
                with closing(web.connect()) as database:
                    database.execute("UPDATE global_bag SET bound = 0 WHERE guid = ?", (spare_gem,))
                    self.assertEqual(send("POST", path, token, {"gem_guid": spare_gem}),
                                     (409, {"error": "gem_socket_gem_unavailable"}))
                    database.execute("UPDATE global_bag SET bound = 1 WHERE guid = ?", (spare_gem,))

                self.assertEqual(send("POST", path, token, order), (200, occupied))
                bag_update = self.take(client, 10408)
                self.assertEqual((bag_update[1], dict(scalar_fields(bag_update[3]))),
                                 (0, {1: gem_id, 2: gem_stack, 3: 1, 4: 1}))
                self.assertEqual(send("POST", path, token, order), (200, occupied))
                self.assertEqual(send("POST", path, token, {"gem_guid": spare_gem}),
                                 (409, {"error": "gem_socket_occupied"}))
                expected = before_equip | {"items": [
                    stack | {"quantity": 1} if stack["guid"] == gem_stack else stack
                    for stack in before_equip["items"] if stack["guid"] != first
                ]}
                self.assertEqual(send("GET", inventory_path, token), (200, expected))
                self.assertEqual(self.gem_socket_strength(web, role, token, client), 14)
                self.assertEqual(game.role("local", role)["strength"], 7)

        with serve() as (web, game):
            with self.gem_socket_client(web, game, role) as (token, client, slots):
                self.assertEqual(slots[1, 0][2], first)
                send = partial(request, web.server_port)
                self.assertEqual(send("POST", path, token, order), (200, occupied))
                self.assertEqual(send("GET", inventory_path, token), (200, expected))
                self.assertEqual(self.gem_socket_strength(web, role, token, client), 14)
                for replacement, strength in ((second, 9), (ordinary, 10), (first, 14)):
                    client.send(11816, integer(1, replacement))
                    self.take(client, 10716)
                    self.take(client, 10408)
                    self.take(client, 10408)
                    self.assertEqual(self.gem_socket_strength(web, role, token, client), strength)
                client.send(10657, integer(1, first))
                self.take(client, 10408)
                self.take(client, 10408)
                self.assertEqual(send("GET", path, token), (200, occupied))
                self.assertEqual(self.gem_socket_strength(web, role, token, client), 7)

    def test_authored_gem_socket_follows_the_current_profile_equipment_slot(self):
        """Keep socket identity across a slot change and block a premature installation."""
        from dataclasses import replace

        item_id, gem_id = 830201, 830202
        old_bag = self.gem_socket_profile()
        current_rule = replace(old_bag.equipment[item_id], slot=2, strength_bonus=0)
        new_bag = replace(old_bag, equipment=old_bag.equipment | {item_id: current_rule})
        fixtures = []
        with self.serve(bag=old_bag, starting_stats=LAB_STARTING_STATS) as (web, game):
            for name in ("Socket Relocation", "Socket Waiting"):
                role = game.create_role("local", name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                self.assertTrue(game.grant_item("local", role, item_id, 1))
                self.assertTrue(game.grant_item("local", role, gem_id, 1))
                with self.gem_socket_client(web, game, role) as (token, client, slots):
                    guids = {stack[1]: stack[2] for stack in slots.values()}
                    item_guid, gem_guid = guids[item_id], guids[gem_id]
                    client.send(11816, integer(1, item_guid))
                    self.take(client, 10408)
                    self.take(client, 10408)
                    path = f"/characters/{role}/gem-socket/{item_guid}"
                    order = {"gem_guid": gem_guid}
                    fixtures.append((role, item_guid, path, order))
                    if len(fixtures) == 1:
                        self.assertEqual(request(web.server_port, "POST", path, token, order)[0], 200)
                        self.take(client, 10408)
                        self.assertEqual(self.gem_socket_strength(web, role, token, client), 14)

        with self.serve(bag=new_bag, starting_stats=LAB_STARTING_STATS) as (web, game):
            role, item_guid, path, order = fixtures[0]
            installed = {"guid": item_guid, "item_id": item_id, "gem_item_id": gem_id}
            with self.gem_socket_client(web, game, role) as (token, client, _):
                self.assertEqual(request(web.server_port, "GET", path, token), (200, installed))
                self.assertEqual(request(web.server_port, "POST", path, token, order), (200, installed))
                with self.subTest("old slot has no gem bonus"):
                    self.assertEqual(self.gem_socket_strength(web, role, token, client), 7)
                for action in (10657, 11816):
                    client.send(action, integer(1, item_guid))
                    self.take(client, 10408)
                    self.take(client, 10408)
                self.assertEqual(self.gem_socket_strength(web, role, token, client), 12)
                self.assertEqual(request(web.server_port, "GET", path, token), (200, installed))

            role, item_guid, path, order = fixtures[1]
            token, _ = self.ticket(web, TEST_KEY)
            inventory_path = f"/characters/{role}/inventory"
            inventory = request(web.server_port, "GET", inventory_path, token)
            with self.subTest("old slot cannot consume a new gem"):
                self.assertEqual(request(web.server_port, "POST", path, token, order),
                                 (409, {"error": "gem_socket_equipment_required"}))
                self.assertEqual(request(web.server_port, "GET", inventory_path, token), inventory)
                self.assertEqual(request(web.server_port, "GET", path, token),
                                 (200, {"guid": item_guid, "item_id": item_id, "gem_item_id": None}))
            with self.gem_socket_client(web, game, role) as (token, client, _):
                for action in (10657, 11816):
                    client.send(action, integer(1, item_guid))
                    self.take(client, 10408)
                    self.take(client, 10408)
                self.assertEqual(request(web.server_port, "POST", path, token, order),
                                 (200, {"guid": item_guid, "item_id": item_id, "gem_item_id": gem_id}))
                self.take(client, 10408)
                self.assertEqual(self.gem_socket_strength(web, role, token, client), 12)

    def test_authored_gem_socket_rolls_back_either_missing_write_before_new_login(self):
        """Keep the original inventory and stats after either write is suppressed."""
        item_id, gem_id = 830201, 830202
        with self.serve(bag=self.gem_socket_profile(), starting_stats=LAB_STARTING_STATS) as (web, game):
            role = game.create_role("local", "Test Stonewright", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, item_id, 1))
            self.assertTrue(game.grant_item("local", role, gem_id, 1))
            with self.gem_socket_client(web, game, role) as (token, client, slots):
                guid, gem_guid = [stack[2] for stack in slots.values()]
                client.send(11816, integer(1, guid))
                self.take(client, 10408)
                self.take(client, 10408)
            send = partial(request, web.server_port)
            path = f"/characters/{role}/gem-socket/{guid}"
            inventory_path = f"/characters/{role}/inventory"
            empty = {"guid": guid, "item_id": item_id, "gem_item_id": None}
            before = send("GET", inventory_path, token)
            self.assertEqual(send("GET", path, token), (200, empty))

            for suppressed in ("INSERT ON lab_item_gem_sockets", "DELETE ON global_bag"):
                with self.subTest(suppressed=suppressed):
                    with closing(web.connect()) as database:
                        database.execute(f"""
                            CREATE TRIGGER skip_gem_socket_write BEFORE {suppressed}
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    try:
                        self.assertEqual(send("POST", path, token, {"gem_guid": gem_guid}),
                                         (503, {"error": "storage_unavailable"}))
                    finally:
                        with closing(web.connect()) as database:
                            database.execute("DROP TRIGGER skip_gem_socket_write")
                    with self.gem_socket_client(web, game, role) as (token, client, slots):
                        self.assertEqual(send("GET", inventory_path, token), before)
                        self.assertEqual(send("GET", path, token), (200, empty))
                        self.assertEqual(slots[1, 0][2], guid)
                        self.assertEqual(self.gem_socket_strength(web, role, token, client), 9)

            order = {"gem_guid": gem_guid}
            occupied = empty | {"gem_item_id": gem_id}
            self.assertEqual(send("POST", path, token, order), (200, occupied))
            self.assertEqual(send("POST", path, token, order), (200, occupied))
            self.assertEqual(send("GET", inventory_path, token)[1]["items"], [])

    def test_weapon_visual_follows_equipment_and_reconnects(self):
        (self.directory / "EquipAttr_JD.txt").write_text(
            "Id\tVisualId\n71001\t1801\n71003\t2402\n", encoding="utf-8"
        )
        bag = self.equipment_catalog()
        no_weapon = 2**64 - 2

        def slot(client):
            fields = self.take(client, 10408)
            return (fields[1], fields[2]), dict(scalar_fields(fields[3]))

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "WeaponVisual")
                self.read_scene(client, role, weapon_visual=no_weapon)
                for item in (71001, 71003):
                    self.assertTrue(game.grant_item("local", role, item, 1))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                _, first = slot(client)
                _, second = slot(client)
                client.send(11816, integer(1, first[2]))
                self.assertEqual(slot(client)[0], (0, 0))
                self.assertEqual(slot(client), ((1, 0), first))
                self.assertEqual(self.take(client, 10716), {1: role, 9: 1801})

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003)[13], 1801)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, weapon_visual=1801)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(slot(client), ((0, 1), second))
                self.assertEqual(slot(client), ((1, 0), first))

                client.send(10657, integer(1, first[2]))
                self.assertEqual(slot(client)[0], (1, 0))
                self.assertEqual(slot(client), ((0, 0), first))
                self.assertEqual(self.take(client, 10716), {1: role, 9: no_weapon})

                client.send(11816, integer(1, second[2]))
                self.assertEqual(slot(client)[0], (0, 1))
                self.assertEqual(slot(client), ((1, 0), second))
                self.assertEqual(self.take(client, 10716), {1: role, 9: 2402})
                client.send(10657, integer(1, second[2]))
                self.assertEqual(slot(client)[0], (1, 0))
                self.assertEqual(slot(client), ((0, 1), second))
                self.assertEqual(self.take(client, 10716), {1: role, 9: no_weapon})

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003)[13], no_weapon)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, weapon_visual=no_weapon)

    def test_local_refinement_follows_the_instance_and_spends_material_once(self):
        """Upgrade one authored item and retain its level through equip, restart and unequip."""
        from dataclasses import replace

        from global_inventory import EquipmentRule, parse_bag

        item, material = 76121, 76122
        bag = parse_bag({
            "slots": 6,
            "items": {str(item): {"max_stack": 1, "bound": True},
                      str(material): {"max_stack": 1, "bound": True}},
            "refinement": {"item_id": item, "material_id": material, "material_quantity": 2, "min_level": 2},
        })
        bag = replace(bag, equipment={item: EquipmentRule(0, 1, 10, 1)})
        serve = partial(self.serve, bag=bag, starting_stats=LAB_STARTING_STATS)

        with serve() as (web, game):
            role = game.create_role("local", "Test Artisan", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            token, ticket = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            self.assertTrue(game.grant_item("local", role, item, 2))
            self.assertTrue(game.grant_item("local", role, material, 1))
            inventory_path = f"/characters/{role}/inventory"
            original = request(web.server_port, "GET", inventory_path, token)[1]
            first, second = [stack["guid"] for stack in original["items"] if stack["item_id"] == item]
            path = f"/characters/{role}/refinement/{first}"
            other_item_path = f"/characters/{role}/refinement/{second}"
            before = {"guid": first, "item_id": item, "level": 0}
            after = before | {"level": 1}
            self.assertEqual(request(web.server_port, "GET", path, other),
                             (404, {"error": "character_not_found"}))
            self.assertEqual(request(web.server_port, "GET", path, token), (200, before))
            self.assertEqual(request(web.server_port, "POST", path, token, {}),
                             (409, {"error": "refinement_level_required"}))
            with closing(web.connect()) as database:
                database.execute("UPDATE global_role_stats SET level = 2 WHERE character_id = ?", (role,))
            self.assertEqual(request(web.server_port, "POST", path, token, {}),
                             (409, {"error": "refinement_material_required"}))
            self.assertEqual(request(web.server_port, "GET", inventory_path, token), (200, original))
            self.assertTrue(game.grant_item("local", role, material, 1))
            ready = request(web.server_port, "GET", inventory_path, token)[1]
            remaining = ready | {"items": [stack for stack in ready["items"] if stack["item_id"] == item]}

            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, level=2)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                for stack in ready["items"]:
                    incoming = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual(incoming[2], stack["guid"])
                    self.assertNotIn(14, incoming)
                self.take(client, 12432)

                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER skip_refinement BEFORE INSERT ON lab_item_refinements
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                try:
                    self.assertEqual(request(web.server_port, "POST", path, token, {}),
                                     (503, {"error": "storage_unavailable"}))
                    self.flush_commands(client)
                    self.assertEqual(request(web.server_port, "GET", path, token), (200, before))
                    self.assertEqual(request(web.server_port, "GET", inventory_path, token), (200, ready))
                finally:
                    with closing(web.connect()) as database:
                        database.execute("DROP TRIGGER skip_refinement")

                self.assertEqual(request(web.server_port, "POST", path, token, {}), (200, after))
                updates = [self.take(client, 10408) for _ in range(3)]
                self.assertEqual({(update[1], update[2]): dict(scalar_fields(update[3])).get(14)
                                  for update in updates}, {(0, 0): 1, (0, 2): None, (0, 3): None})
                self.assertEqual(request(web.server_port, "POST", path, token, {}), (200, after))
                self.flush_commands(client)
                self.assertEqual(request(web.server_port, "GET", inventory_path, token), (200, remaining))
                self.assertEqual(request(web.server_port, "GET", other_item_path, token),
                                 (200, {"guid": second, "item_id": item, "level": 0}))
                client.send(11816, integer(1, first))
                self.take(client, 10408)
                worn = self.take(client, 10408)
                self.assertEqual((worn[1], dict(scalar_fields(worn[3]))),
                                 (1, {1: item, 2: first, 3: 1, 4: 1, 14: 1}))
                self.flush_commands(client)
                self.assertEqual(request(web.server_port, "GET", path, token), (200, after))

        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            self.assertEqual(request(web.server_port, "GET", path, token), (200, after))
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, level=2)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                unrefined = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual(unrefined, {1: item, 2: second, 3: 1, 4: 1})
                worn = self.take(client, 10408)
                self.assertEqual((worn[1], dict(scalar_fields(worn[3]))),
                                 (1, {1: item, 2: first, 3: 1, 4: 1, 14: 1}))
                self.take(client, 12432)
                client.send(10657, integer(1, first))
                self.take(client, 10408)
                returned = self.take(client, 10408)
                self.assertEqual((returned[1], dict(scalar_fields(returned[3]))),
                                 (0, {1: item, 2: first, 3: 1, 4: 1, 14: 1}))
                self.flush_commands(client)
                self.assertEqual(request(web.server_port, "GET", path, token), (200, after))

                bag_after_restart = request(web.server_port, "GET", inventory_path, token)[1]
                self.assertEqual({stack["guid"] for stack in bag_after_restart["items"]}, {first, second})
                client.send(11816, integer(1, second))
                self.take(client, 10408)
                worn = self.take(client, 10408)
                self.assertEqual((worn[1], dict(scalar_fields(worn[3]))), (1, unrefined))
                self.assertTrue(game.grant_item("local", role, material, 2))
                for _ in range(2):
                    self.take(client, 10408)
                self.assertEqual(request(web.server_port, "POST", other_item_path, token, {}),
                                 (200, {"guid": second, "item_id": item, "level": 1}))
                for _ in range(2):
                    consumed = self.take(client, 10408)
                    self.assertEqual((consumed[1], dict(scalar_fields(consumed[3]))[2]), (0, 0))
                worn = self.take(client, 10408)
                self.assertEqual((worn[1], dict(scalar_fields(worn[3]))), (1, unrefined | {14: 1}))
                self.flush_commands(client)

    def test_first_native_refinement_consumes_the_selected_material_once(self):
        """Retry a rolled-back native upgrade after reconnect and spend only the selected stack."""
        from dataclasses import replace

        from global_inventory import EquipmentRule, parse_bag

        weapon, material, yasen = 96514, 2000, 11558
        bag = parse_bag({
            "slots": 4,
            "items": {str(item): {"max_stack": 1, "bound": True} for item in (weapon, material)},
            "refinement": {"item_id": weapon, "material_id": material, "material_quantity": 1, "min_level": 7,
                           "npc_data_id": 5825, "npc_radius": 2},
        })
        bag = replace(bag, equipment={weapon: EquipmentRule(0, 1, 999, 4)})
        scene = Scene(11, (10, 0, 0), npcs=(SceneNpc(yasen, 5825, (0, 0, 0), 7, 0),))
        serve = partial(self.serve, scene, bag=bag, starting_stats=EARLY_CONQUEST_STARTING_STATS)

        def slot(client):
            update = self.take(client, 10408)
            return update[1], update[2], dict(scalar_fields(update[3]))

        def enter(client, count):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, level=7)
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            self.take(client, 11606)
            stacks = [slot(client) for _ in range(count)]
            self.take(client, 12432)
            return stacks

        with serve() as (web, game):
            role = game.create_role("local", "RefineProbe", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 7 WHERE character_id = ?", (role,))
            self.assertTrue(game.grant_item("local", role, weapon, 1))
            self.assertTrue(game.grant_item("local", role, material, 2))
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                bag_weapon, first_stone, second_stone = enter(client, 3)
                weapon_guid, selected_guid = bag_weapon[2][2], second_stone[2][2]
                client.send(11816, integer(1, weapon_guid))
                self.assertEqual(slot(client)[0:2], (0, 0))
                self.assertEqual(slot(client), (1, 0, bag_weapon[2]))

                params = {1: 1, 2: weapon_guid, 3: selected_guid, 6: 0, 7: yasen}
                body = b"".join(integer(tag, value) for tag, value in params.items())
                client.send(10180, body)
                self.flush_commands(client)
                client.send(13032, position((1, 0, 0)))
                self.flush_commands(client)
                for invalid in ({1: 0}, {3: weapon_guid}, {7: yasen + 1}, {6: 1}):
                    wire = b"".join(integer(tag, value) for tag, value in (params | invalid).items())
                    client.send(10180, wire)
                    self.flush_commands(client)

                path = f"/characters/{role}/refinement/{weapon_guid}"
                before = {"guid": weapon_guid, "item_id": weapon, "level": 0}
                self.assertEqual(request(web.server_port, "GET", path, token), (200, before))
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER skip_refinement BEFORE INSERT ON lab_item_refinements
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(10180, body)
                self.assertIsNone(client.receive_before_disconnect())

            self.assertEqual(request(web.server_port, "GET", path, token), (200, before))
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_refinement")
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(enter(client, 3), [first_stone, second_stone, (1, 0, bag_weapon[2])])
                client.send(10180, body)
                self.assertEqual(self.take_body(client, 10171), bytes.fromhex("08 01 10 01"))
                self.assertEqual(slot(client), (*second_stone[:2], {1: 2**64 - 1, 2: 0, 3: 0, 4: 0}))
                upgraded = (1, 0, bag_weapon[2] | {14: 1})
                self.assertEqual(slot(client), upgraded)
                client.send(10180, body)
                self.flush_commands(client)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(enter(client, 2), [first_stone, upgraded])
                client.send(10180, body)
                self.flush_commands(client)
            with closing(web.connect()) as database:
                marks = database.execute("SELECT guid FROM lab_item_refinements").fetchall()
                self.assertEqual([tuple(row) for row in marks], [(weapon_guid,)])

    def test_authored_refinement_ladder_preserves_rank_and_material_on_refusal(self):
        """Reach both authored ranks and keep the same item through refusal and restart."""
        from dataclasses import replace

        from global_inventory import EquipmentRule, parse_bag

        weapon, material, npc = 76131, 76132, 11701
        profile = {
            "slots": 4,
            "items": {str(weapon): {"max_stack": 1, "bound": True},
                      str(material): {"max_stack": 5, "bound": True}},
            "refinement": {"item_id": weapon, "material_id": material, "material_quantity": 1, "min_level": 1,
                           "npc_data_id": 8201, "npc_radius": 2,
                           "ladder": [{"material_quantity": 2, "min_level": 2}]},
        }
        try:
            bag = parse_bag(profile)
        except ValueError as error:
            self.fail(f"The authored ladder should load: {error}")
        bag = replace(bag, equipment={weapon: EquipmentRule(0, 1, 10, 1)})
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(npc, 8201, (0, 0, 0), 7, 0),))
        serve = partial(self.serve, scene, bag=bag, starting_stats=LAB_STARTING_STATS)

        def slot(client):
            update = self.take(client, 10408)
            return update[1], update[2], dict(scalar_fields(update[3]))

        def enter(client):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, level=2)
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            self.take(client, 11606)

        with serve() as (web, game):
            role = game.create_role("local", "Ladder Probe", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            token, ticket = self.ticket(web, TEST_KEY)
            self.assertTrue(game.grant_item("local", role, weapon, 1))
            self.assertTrue(game.grant_item("local", role, material, 2))
            inventory = f"/characters/{role}/inventory"
            original = request(web.server_port, "GET", inventory, token)[1]
            weapon_guid, material_guid = (stack["guid"] for stack in original["items"])
            path = f"/characters/{role}/refinement/{weapon_guid}"
            first = {"guid": weapon_guid, "item_id": weapon, "level": 1}
            second = first | {"level": 2}
            self.assertEqual(request(web.server_port, "POST", path, token, {}), (200, first))
            first_rank_bag = original | {"items": [original["items"][0], original["items"][1] | {"quantity": 1}]}
            self.assertEqual(request(web.server_port, "POST", path, token, {}),
                             (409, {"error": "refinement_level_required"}))
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 2 WHERE character_id = ?", (role,))
            self.assertEqual(request(web.server_port, "POST", path, token, {}),
                             (409, {"error": "refinement_material_required"}))
            self.assertEqual(request(web.server_port, "GET", path, token), (200, first))
            self.assertEqual(request(web.server_port, "GET", inventory, token), (200, first_rank_bag))

            self.assertTrue(game.grant_item("local", role, material, 3))
            ready = request(web.server_port, "GET", inventory, token)[1]
            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_next_refinement BEFORE UPDATE ON lab_item_refinements
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(request(web.server_port, "POST", path, token, {}),
                             (503, {"error": "storage_unavailable"}))
            self.assertEqual(request(web.server_port, "GET", path, token), (200, first))
            self.assertEqual(request(web.server_port, "GET", inventory, token), (200, ready))
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_next_refinement")

            with self.connect(game, ticket) as client:
                enter(client)
                ranked_item = {1: weapon, 2: weapon_guid, 3: 1, 4: 1, 14: 1}
                self.assertEqual(slot(client), (0, 0, ranked_item))
                self.assertEqual(slot(client), (0, 1, {1: material, 2: material_guid, 3: 1, 4: 4}))
                self.take(client, 12432)
                client.send(11816, integer(1, weapon_guid))
                self.assertEqual(slot(client)[:2], (0, 0))
                self.assertEqual(slot(client), (1, 0, ranked_item))
                body = integer(1, 1) + integer(2, weapon_guid) + integer(3, material_guid) + integer(7, npc)
                client.send(10180, body)
                self.assertEqual(self.take(client, 10171), {1: 1, 2: 2})
                leftover = {1: material, 2: material_guid, 3: 1, 4: 2}
                self.assertEqual(slot(client), (0, 1, leftover))
                upgraded = (1, 0, ranked_item | {14: 2})
                self.assertEqual(slot(client), upgraded)
                client.send(10180, body)
                self.flush_commands(client)
                self.assertEqual(request(web.server_port, "POST", path, token, {}), (200, second))
                self.assertEqual(request(web.server_port, "GET", path, token), (200, second))
                self.assertEqual(request(web.server_port, "GET", inventory, token),
                                 (200, original | {"items": [original["items"][1]]}))

        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            self.assertEqual(request(web.server_port, "GET", path, token), (200, second))
            with self.connect(game, ticket) as client:
                enter(client)
                self.assertEqual(slot(client), (0, 1, leftover))
                self.assertEqual(slot(client), upgraded)
                self.take(client, 12432)
                client.send(10657, integer(1, weapon_guid))
                self.assertEqual(slot(client)[:2], (1, 0))
                self.assertEqual(slot(client), (0, 0, ranked_item | {14: 2}))
                self.flush_commands(client)

    def test_authored_auto_refinement_stops_on_materials_and_replays_its_receipt(self):
        """Persist only reached ranks and their material cost in one order."""
        item, material = 76171, 76172
        rule = {"item_id": item, "material_id": material, "material_quantity": 1, "min_level": 1,
                "ladder": [{"material_quantity": 2, "min_level": 1}, {"material_quantity": 1, "min_level": 1}]}
        bag = {"slots": 4, "items": {str(item): {"max_stack": 1, "bound": True},
                                   str(material): {"max_stack": 10, "bound": True}},
               "refinement": rule}
        order = {"target_level": 3, "request_id": "auto-order"}
        with self.serve(bag=bag) as (web, game):
            role = game.create_role("local", "Rank Workshop", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, item, 1))
            self.assertTrue(game.grant_item("local", role, material, 2))
            token, _ = self.ticket(web, TEST_KEY)
            inventory = f"/characters/{role}/inventory"
            original = request(web.server_port, "GET", inventory, token)[1]
            guid = original["items"][0]["guid"]
            path = f"/characters/{role}/refinement/{guid}"
            self.assertEqual(request(web.server_port, "POST", path, token, order),
                             (404, {"error": "refinement_auto_unavailable"}))

        enabled = bag | {"refinement": rule | {"allow_auto": True}}
        base = {"guid": guid, "item_id": item}
        with self.serve(bag=enabled) as (web, _):
            token, _ = self.ticket(web, TEST_KEY)
            send = partial(request, web.server_port, token=token)
            for value in (True, 0, "2", 4):
                with self.subTest(target=value):
                    self.assertEqual(send("POST", path, body=order | {"target_level": value}),
                                     (400, {"error": "invalid_refinement_target_level"}))
            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_auto_receipt BEFORE INSERT ON global_bag_split_receipts
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(send("POST", path, body=order), (503, {"error": "storage_unavailable"}))
            self.assertEqual(send("GET", path), (200, base | {"level": 0}))
            self.assertEqual(send("GET", inventory), (200, original))
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_auto_receipt")

            partial_receipt = base | {"target_level": 3, "level": 1, "stop_reason": "refinement_material_required"}
            self.assertEqual(send("POST", path, body=order), (200, partial_receipt))
            after = original | {"items": [original["items"][0], original["items"][1] | {"quantity": 1}]}
            self.assertEqual(send("GET", inventory), (200, after))

        with self.serve(bag=enabled) as (web, game):
            token, _ = self.ticket(web, TEST_KEY)
            send = partial(request, web.server_port, token=token)
            self.assertTrue(game.grant_item("local", role, material, 3))
            ready = send("GET", inventory)
            self.assertEqual(send("POST", path, body=order), (200, partial_receipt))
            self.assertEqual(send("GET", inventory), ready)
            self.assertEqual(send("POST", path, body=order | {"target_level": 2}),
                             (409, {"error": "request_id_reused"}))
            finish = order | {"request_id": "auto-finish"}
            complete = base | {"target_level": 3, "level": 3, "stop_reason": "target_reached"}
            self.assertEqual(send("POST", path, body=finish), (200, complete))
            self.assertEqual(send("GET", inventory), (200, after))

        with self.serve(bag=bag) as (web, _):
            token, _ = self.ticket(web, TEST_KEY)
            send = partial(request, web.server_port, token=token)
            self.assertEqual(send("POST", path, body=finish), (200, complete))
            self.assertEqual(send("GET", path), (200, base | {"level": 3}))
            self.assertEqual(send("GET", inventory), (200, after))

    def test_refinement_ladder_migrates_an_existing_rank_one_marker(self):
        """Treat a GUID from the old database schema as rank one on the new ladder."""
        from global_inventory import parse_bag

        weapon, material = 76141, 76142
        profile = {"slots": 2, "items": {str(item): {"max_stack": 1, "bound": True} for item in (weapon, material)}}
        with self.serve(bag=profile, starting_stats=LAB_STARTING_STATS) as (web, game):
            role = game.create_role("local", "Legacy Probe", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, weapon, 1))
            self.assertTrue(game.grant_item("local", role, material, 1))
            with closing(web.connect()) as database, database:
                guid, = database.execute("SELECT guid FROM global_bag WHERE item_id = ?", (weapon,)).fetchone()
                database.execute("CREATE TABLE lab_item_refinements (guid INTEGER PRIMARY KEY CHECK (guid > 0))")
                database.execute("INSERT INTO lab_item_refinements (guid) VALUES (?)", (guid,))

        refinement = {"item_id": weapon, "material_id": material, "material_quantity": 2, "min_level": 1,
                      "ladder": [{"material_quantity": 1, "min_level": 1}]}
        try:
            bag = parse_bag(profile | {"refinement": refinement})
        except ValueError as error:
            self.fail(f"The authored ladder should load: {error}")
        with self.serve(bag=bag) as (web, _):
            token, _ = self.ticket(web, TEST_KEY)
            path = f"/characters/{role}/refinement/{guid}"
            saved = {"guid": guid, "item_id": weapon, "level": 1}
            self.assertEqual(request(web.server_port, "GET", path, token), (200, saved))
            self.assertEqual(request(web.server_port, "POST", path, token, {}), (200, saved | {"level": 2}))

    def test_refinement_transfer_replays_the_receipt_after_restart_and_later_moves(self):
        """Move a migrated rank and prevent a stale request from moving a new rank."""
        item, material = 76151, 76152
        bag = {"slots": 7, "items": {str(kind): {"max_stack": 1, "bound": True} for kind in (item, material)}}
        fields, appearance = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131]
        with self.serve(bag=bag) as (web, game):
            role = game.create_role("local", "Transfer Artisan", fields, appearance)["id"]
            self.assertTrue(game.grant_item("local", role, item, 3))
            self.assertTrue(game.grant_item("local", role, material, 3))
            with closing(web.connect()) as database, database:
                first, second, third = [row[0] for row in database.execute(
                    "SELECT guid FROM global_bag WHERE character_id = ? AND item_id = ? ORDER BY slot", (role, item)
                )]
                database.execute("CREATE TABLE lab_item_refinements (guid INTEGER PRIMARY KEY CHECK (guid > 0))")
                database.execute("INSERT INTO lab_item_refinements (guid) VALUES (?)", (first,))

        bag["refinement"] = {"item_id": item, "material_id": material, "material_quantity": 1, "min_level": 1,
                             "ladder": [{"material_quantity": 1, "min_level": 1}], "allow_transfer": True}
        base = f"/characters/{role}/refinement"
        inventory = f"/characters/{role}/inventory"
        first_move = {"destination_guid": second, "request_id": "move-rank"}
        receipt = {"source_guid": first, "destination_guid": second, "item_id": item, "level": 2}
        with self.serve(bag=bag) as (web, _):
            token, _ = self.ticket(web, TEST_KEY)
            web_request = partial(request, web.server_port, token=token)
            self.assertEqual(web_request("GET", f"{base}/{first}"), (200, {"guid": first, "item_id": item, "level": 1}))
            self.assertEqual(web_request("POST", f"{base}/{first}", body={}),
                             (200, {"guid": first, "item_id": item, "level": 2}))
            _, snapshot = web_request("GET", inventory)
            stack = next(entry for entry in snapshot["items"] if entry["item_id"] == material)
            bag_move = {"action": "move", "guid": stack["guid"], "destination_slot": 6, "request_id": "move-rank"}
            items_before = web_request("POST", inventory, body=bag_move)
            self.assertEqual(items_before[0], 200, items_before)
            self.assertEqual(web_request("POST", f"{base}/{first}", body=first_move), (200, receipt))
            self.assertEqual(web_request("GET", inventory), items_before)
            self.assertEqual(web_request("GET", f"{base}/{first}"), (200, {"guid": first, "item_id": item, "level": 0}))
            self.assertEqual(web_request("GET", f"{base}/{second}"), (200, {"guid": second, "item_id": item, "level": 2}))

        with self.serve(bag=bag) as (web, _):
            token, _ = self.ticket(web, TEST_KEY)
            web_request = partial(request, web.server_port, token=token)
            self.assertEqual(web_request("POST", inventory, body=bag_move), items_before)
            self.assertEqual(web_request("POST", f"{base}/{first}", body=first_move), (200, receipt))
            self.assertEqual(web_request("POST", f"{base}/{first}", body=first_move | {"destination_guid": third}),
                             (409, {"error": "request_id_reused"}))
            self.assertEqual(web_request("POST", f"{base}/{second}", body={"destination_guid": third, "request_id": "move-again"}),
                             (200, {"source_guid": second, "destination_guid": third, "item_id": item, "level": 2}))
            self.assertEqual(web_request("POST", f"{base}/{first}", body={}),
                             (200, {"guid": first, "item_id": item, "level": 1}))
            self.assertEqual(web_request("POST", f"{base}/{first}", body=first_move), (200, receipt))
            for guid, level in ((first, 1), (second, 0), (third, 2)):
                with self.subTest(guid=guid):
                    self.assertEqual(web_request("GET", f"{base}/{guid}"),
                                     (200, {"guid": guid, "item_id": item, "level": level}))

    def test_refinement_transfer_requires_explicit_profile_opt_in(self):
        """Leave the existing upgrade available while transfer is disabled."""
        item, material = 76161, 76162
        bag = {"slots": 3, "items": {str(kind): {"max_stack": 1, "bound": True} for kind in (item, material)},
               "refinement": {"item_id": item, "material_id": material, "material_quantity": 1, "min_level": 1}}
        with self.serve(bag=bag) as (web, game):
            role = game.create_role("local", "Transfer Disabled", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, item, 2))
            self.assertTrue(game.grant_item("local", role, material, 1))
            token, _ = self.ticket(web, TEST_KEY)
            web_request = partial(request, web.server_port, token=token)
            items = web_request("GET", f"/characters/{role}/inventory")[1]["items"]
            first, second = [entry["guid"] for entry in items if entry["item_id"] == item]
            path = f"/characters/{role}/refinement/{first}"
            self.assertEqual(web_request("POST", path, body={}), (200, {"guid": first, "item_id": item, "level": 1}))
            self.assertEqual(web_request("POST", path, body={"destination_guid": second, "request_id": "disabled"}),
                             (404, {"error": "refinement_transfer_unavailable"}))
            self.assertEqual(web_request("GET", path), (200, {"guid": first, "item_id": item, "level": 1}))

    def test_refinement_transfer_rejects_ineligible_or_occupied_items(self):
        """Keep all ranks when ownership, pack, eligibility or occupancy checks fail."""
        item, material = 76171, 76172
        bag = {"slots": 8, "items": {str(kind): {"max_stack": 1, "bound": True} for kind in (item, material)},
               "refinement": {"item_id": item, "material_id": material, "material_quantity": 1, "min_level": 1,
                              "allow_transfer": True}}
        fields, appearance = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131]
        with self.serve(bag=bag) as (web, game):
            role = game.create_role("local", "Transfer Owner", fields, appearance)["id"]
            other_role = game.create_role("local", "Other Artisan", fields, appearance)["id"]
            self.assertTrue(game.grant_item("local", role, item, 5))
            self.assertTrue(game.grant_item("local", role, material, 3))
            self.assertTrue(game.grant_item("local", other_role, item, 1))
            token, _ = self.ticket(web, TEST_KEY)
            stranger, _ = self.ticket(web, OTHER_KEY)
            web_request = partial(request, web.server_port, token=token)
            inventory = f"/characters/{role}/inventory"
            items = web_request("GET", inventory)[1]["items"]
            source, occupied, empty, equipped_source, equipped_target = [
                entry["guid"] for entry in items if entry["item_id"] == item
            ]
            foreign = web_request("GET", f"/characters/{other_role}/inventory")[1]["items"][0]["guid"]
            base = f"/characters/{role}/refinement"
            for guid in (source, occupied, equipped_source):
                self.assertEqual(web_request("POST", f"{base}/{guid}", body={}),
                                 (200, {"guid": guid, "item_id": item, "level": 1}))
            self.assertTrue(game.grant_item("local", role, material, 1))
            wrong_kind = next(entry["guid"] for entry in web_request("GET", inventory)[1]["items"]
                              if entry["item_id"] == material)
            with closing(web.connect()) as database, database:
                database.execute("BEGIN")
                for slot, guid in enumerate((equipped_source, equipped_target)):
                    database.execute("""
                        INSERT INTO global_equipment (guid, character_id, slot, item_id, bound, quantity)
                        SELECT guid, character_id, ?, item_id, bound, quantity FROM global_bag WHERE guid = ?
                    """, (slot, guid))
                    database.execute("DELETE FROM global_bag WHERE guid = ?", (guid,))
            items_before = web_request("GET", inventory)
            plan = {"destination_guid": empty, "request_id": "denied"}
            self.assertEqual(request(web.server_port, "POST", f"{base}/{source}", stranger, plan),
                             (404, {"error": "character_not_found"}))
            cases = (
                (source, source, 400, "invalid_refinement_request"),
                (source, occupied, 409, "refinement_destination_ranked"),
                (empty, source, 409, "refinement_source_unranked"),
                (source, wrong_kind, 404, "refinement_item_unavailable"),
                (source, foreign, 404, "refinement_item_unavailable"),
                (foreign, empty, 404, "refinement_item_unavailable"),
                (equipped_source, empty, 404, "refinement_item_unavailable"),
                (source, equipped_target, 404, "refinement_item_unavailable"),
            )
            for origin, target, status, error in cases:
                with self.subTest(origin=origin, target=target):
                    self.assertEqual(web_request("POST", f"{base}/{origin}", body=plan | {"destination_guid": target}),
                                     (status, {"error": error}))
            for changes in ({"destination_guid": True}, {"destination_guid": 2**63}, {"request_id": "bad:id"},
                            {"request_id": False}, {"extra": 1}):
                with self.subTest(changes=changes):
                    self.assertEqual(web_request("POST", f"{base}/{source}", body=plan | changes),
                                     (400, {"error": "invalid_refinement_request"}))
            for guid, rank in ((source, 1), (occupied, 1), (empty, 0), (equipped_source, 1), (equipped_target, 0)):
                self.assertEqual(web_request("GET", f"{base}/{guid}"), (200, {"guid": guid, "item_id": item, "level": rank}))
            self.assertEqual(web_request("GET", inventory), items_before)

    def test_refinement_transfer_rolls_back_a_skipped_rank_or_receipt_write(self):
        """Leave both items intact even if SQLite silently skips either write."""
        item, material = 76181, 76182
        bag = {"slots": 4, "items": {str(kind): {"max_stack": 1, "bound": True} for kind in (item, material)},
               "refinement": {"item_id": item, "material_id": material, "material_quantity": 1, "min_level": 1,
                              "allow_transfer": True}}
        with self.serve(bag=bag) as (web, game):
            role = game.create_role("local", "Transfer Retry", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, item, 2))
            self.assertTrue(game.grant_item("local", role, material, 1))
            token, _ = self.ticket(web, TEST_KEY)
            web_request = partial(request, web.server_port, token=token)
            inventory = f"/characters/{role}/inventory"
            items = web_request("GET", inventory)[1]["items"]
            first, second = [entry["guid"] for entry in items if entry["item_id"] == item]
            base = f"/characters/{role}/refinement"
            source, destination = f"{base}/{first}", f"{base}/{second}"
            upgraded = {"guid": first, "item_id": item, "level": 1}
            self.assertEqual(web_request("POST", source, body={}), (200, upgraded))
            items_before = web_request("GET", inventory)
            transfer = {"destination_guid": second, "request_id": "retry"}
            for write in ("UPDATE OF guid ON lab_item_refinements", "INSERT ON global_bag_split_receipts"):
                with self.subTest(write=write), closing(web.connect()) as database:
                    database.execute(f"CREATE TRIGGER skip_transfer BEFORE {write} BEGIN SELECT RAISE(IGNORE); END")
                    try:
                        self.assertEqual(web_request("POST", source, body=transfer),
                                         (503, {"error": "storage_unavailable"}))
                        self.assertEqual(web_request("GET", source), (200, upgraded))
                        self.assertEqual(web_request("GET", destination), (200, {"guid": second, "item_id": item, "level": 0}))
                        self.assertEqual(web_request("GET", inventory), items_before)
                    finally:
                        database.execute("DROP TRIGGER skip_transfer")
            receipt = {"source_guid": first, "destination_guid": second, "item_id": item, "level": 1}
            self.assertEqual(web_request("POST", source, body=transfer), (200, receipt))
            self.assertEqual(web_request("POST", source, body=transfer), (200, receipt))

    def test_equipment_transfer_survives_lost_reply_and_reconnect(self):
        bag = self.equipment_catalog()

        def slot(client):
            fields = self.take(client, 10408)
            return fields[1], fields[2], dict(scalar_fields(fields[3]))

        empty = {1: 2**64 - 1, 2: 0, 3: 0, 4: 0}
        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TableWeapon")
                self.read_scene(client, role)
                for item in (71001, 71002):
                    self.assertTrue(game.grant_item("local", role, item, 1))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                _, _, weapon = slot(client)
                _, _, wrong_profession = slot(client)
                request = integer(1, weapon[2])
                for payload in (integer(1, wrong_profession[2]), request + integer(2, 1),
                                request + integer(1, weapon[2])):
                    with self.subTest(payload=payload.hex()):
                        client.send(11816, payload)
                        self.flush_commands(client)
                with (patch("global_game.record") as events,
                      patch("global_game.GameHandler.publish_bag_slots", side_effect=BrokenPipeError)):
                    client.send(11816, request + integer(2, 0))
                    self.assertIsNone(client.receive())
                events.assert_any_call("game_equipment_changed", role_id=role, guid=weapon[2],
                                       operation="equip", slot=0)

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(slot(client), (0, 1, wrong_profession))
                self.assertEqual(slot(client), (1, 0, weapon))
                client.send(11816, request)
                self.flush_commands(client)
                self.assertTrue(game.grant_item("local", role, 71003, 1))
                pack, index, added = slot(client)
                self.assertEqual((pack, index, added[1], added[3]), (0, 0, 71003, 0))
                self.assertNotEqual(added[2], weapon[2])
                client.send(10657, request)
                self.flush_commands(client)
                for replacement, previous in ((added, weapon), (weapon, added)):
                    client.send(11816, integer(1, replacement[2]))
                    self.assertEqual(self.take(client, 10716), {1: role, 9: 2**64 - 2})
                    self.assertEqual(slot(client), (1, 0, replacement))
                    self.assertEqual(slot(client), (0, 0, previous))
                with closing(web.connect()) as database, database:
                    database.execute("DELETE FROM global_bag WHERE guid = ?", (wrong_profession[2],))
                    worn = database.execute("SELECT guid FROM global_equipment WHERE character_id = ?", (role,))
                    self.assertEqual([row[0] for row in worn], [weapon[2]])
                client.send(10657, request)
                self.assertEqual(slot(client), (1, 0, empty))
                self.assertEqual(slot(client), (0, 1, weapon))
                client.send(10657, request)
                self.flush_commands(client)
                client.send(11816, integer(1, added[2]))
                self.assertEqual(slot(client), (0, 0, empty))
                self.assertEqual(slot(client), (1, 0, added))
                client.send(10657, integer(1, added[2]))
                self.assertEqual(slot(client), (1, 0, empty))
                self.assertEqual(slot(client), (0, 0, added))

            with closing(web.connect()) as database:
                worn = database.execute("SELECT guid FROM global_equipment WHERE character_id = ?", (role,))
                self.assertEqual(list(worn), [])
                stacks = database.execute(
                    "SELECT guid, bound, quantity FROM global_bag WHERE character_id = ? ORDER BY slot", (role,)
                )
                self.assertEqual(list(map(tuple, stacks)),
                                 [(added[2], added[3], 1), (weapon[2], weapon[3], 1)])

    def test_occupied_weapon_slot_swaps_atomically_and_survives_a_lost_reply(self):
        from global_item_data import backpack_from_tables

        (self.directory / "CommonItem_JD.txt").write_text(
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\t"
            "IsSeasonLimit\tProfessionRequire\tSexReq\tClassID\tSubClassID\tBindType\tUniqueEquip\n"
            "111000\t1\t0\t1\t999\t-1\t0\t9\t-1\t1\t1\t1\t0\n"
            "96568\t1\t0\t1\t999\t-1\t0\t9\t-1\t1\t1\t1\t0\n",
            encoding="utf-8",
        )
        (self.directory / "UsableItem_JD.txt").write_text(
            "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n", encoding="utf-8"
        )
        (self.directory / "EquipAttr_JD.txt").write_text("Id\tVisualId\n111000\t201\n96568\t203\n", encoding="utf-8")
        bag = backpack_from_tables(self.directory, {"slots": 1, "items": {
            "111000": {"bound": True}, "96568": {"bound": True},
        }})

        def slot(client):
            fields = self.take(client, 10408)
            return (fields[1], fields[2]), dict(scalar_fields(fields[3]))

        def select(client, visual):
            self.assertEqual(self.take(client, 10003)[13], visual)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, weapon_visual=visual)
            client.send(10276, integer(1, 1))
            self.take(client, 11606)

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "RiverJourneySwap", profession=9)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertTrue(game.grant_item("local", role, 111000, 1))
                _, bronze_sword = slot(client)
                client.send(11816, integer(1, bronze_sword[2]))
                self.assertEqual(slot(client)[0], (0, 0))
                self.assertEqual(slot(client), ((1, 0), bronze_sword))
                self.assertEqual(self.take(client, 10716), {1: role, 9: 201})
                self.assertTrue(game.grant_item("local", role, 96568, 1))
                _, river_journey = slot(client)
                equip = integer(1, river_journey[2]) + integer(2, 0)
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER reject_swap BEFORE INSERT ON global_equipment WHEN NEW.item_id = 96568
                        BEGIN SELECT RAISE(FAIL, 'test replaced equipment write failure'); END
                    """)
                client.send(11816, equip)
                self.assertIsNone(client.receive())

            with closing(web.connect()) as database, database:
                self.assertEqual(tuple(database.execute("SELECT slot, guid FROM global_bag").fetchone()),
                                 (0, river_journey[2]))
                self.assertEqual(tuple(database.execute("SELECT slot, guid FROM global_equipment").fetchone()),
                                 (0, bronze_sword[2]))
                database.execute("DROP TRIGGER reject_swap")
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                select(client, 201)
                self.assertEqual(slot(client), ((0, 0), river_journey))
                self.assertEqual(slot(client), ((1, 0), bronze_sword))
                with patch("global_game.GameHandler.publish_bag_slots", side_effect=BrokenPipeError):
                    client.send(11816, equip)
                    self.assertEqual(self.take(client, 10716), {1: role, 9: 203})
                    self.assertEqual(slot(client), ((1, 0), river_journey))
                    self.assertIsNone(client.receive())

        with self.serve(bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                select(client, 203)
                self.assertEqual(slot(client), ((0, 0), bronze_sword))
                self.assertEqual(slot(client), ((1, 0), river_journey))
                client.send(11816, equip)
                self.flush_commands(client)

            with closing(web.connect()) as database:
                self.assertEqual([tuple(row) for row in database.execute(
                    "SELECT slot, item_id, guid, bound, quantity FROM global_bag"
                )], [(0, 111000, bronze_sword[2], 1, 1)])
                self.assertEqual([tuple(row) for row in database.execute(
                    "SELECT slot, item_id, guid, bound, quantity FROM global_equipment"
                )], [(0, 96568, river_journey[2], 1, 1)])

    def test_equipment_transfer_rolls_back_on_destination_failure(self):
        (self.directory / "EquipAttr_JD.txt").write_text("Id\tVisualId\n71001\t1801\n", encoding="utf-8")
        no_weapon = 2**64 - 2
        with self.serve(bag=self.equipment_catalog(), starting_stats=LAB_STARTING_STATS) as (web, game):
            _, old_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, old_ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "EquipRollback")
                self.read_scene(client, role, weapon_visual=no_weapon)
                self.assertTrue(game.grant_item("local", role, 71001, 1))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                item = dict(scalar_fields(self.take(client, 10408)[3]))
                self.take(client, 12432)
                equip = integer(1, item[2])
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER reject_equipment BEFORE INSERT ON global_equipment
                        BEGIN SELECT RAISE(FAIL, 'test equipment write failure'); END
                    """)
                client.send(11816, equip)
                self.assertIsNone(client.receive())

            saved_item = (0, item[1], item[2], item[3], 1)
            with closing(web.connect()) as database, database:
                stacks = database.execute(
                    "SELECT slot, item_id, guid, bound, quantity FROM global_bag WHERE character_id = ?", (role,)
                )
                self.assertEqual(list(map(tuple, stacks)), [saved_item])
                worn = database.execute("SELECT guid FROM global_equipment WHERE character_id = ?", (role,))
                self.assertEqual(list(worn), [])
                database.execute("DROP TRIGGER reject_equipment")

            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, old_ticket) as client:
                self.assertEqual(self.take(client, 10003), {1: 1})
                self.assertIsNone(client.receive())
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003)[13], no_weapon)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, weapon_visual=no_weapon)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                before = self.take(client, 10408)
                self.assertEqual((before[1], before[2], dict(scalar_fields(before[3]))), (0, 0, item))
                attributes = self.take(client, 12432)

                client.send(11816, equip)
                empty = self.take(client, 10408)
                self.assertEqual((empty[1], empty[2], dict(scalar_fields(empty[3]))[1]), (0, 0, 2**64 - 1))
                worn = self.take(client, 10408)
                self.assertEqual((worn[1], worn[2], dict(scalar_fields(worn[3]))), (1, 0, item))
                self.assertEqual(self.take(client, 10716), {1: role, 9: 1801})
                client.send(11816, equip)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432), attributes)

            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 0)
                worn = database.execute(
                    "SELECT slot, item_id, guid, bound, quantity FROM global_equipment WHERE character_id = ?", (role,)
                )
                self.assertEqual(list(map(tuple, worn)), [saved_item])

    def test_bag_consumable_restores_hp_and_persists_cooldown(self):
        stats = {"1:0": dict(LAB_STARTING_STATS["1:0"], max_hp=1500)}
        with self.serve(bag=HEALING_BAG, starting_stats=stats) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "HealingOwner")
                self.read_scene(client, role)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET hp = 200 WHERE character_id = ?", (role,))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432)[2], 200)
                self.assertTrue(game.grant_item("local", role, 6000, 3))
                granted = self.take(client, 10408)
                guid = dict(scalar_fields(granted[3]))[2]
                use = integer(1, 0) + integer(2, guid) + integer(3, 1)

                for rejected in (use + integer(4, 1), use + integer(2, guid),
                                 integer(1, 1) + integer(2, guid) + integer(3, 1),
                                 integer(1, 0) + integer(2, guid) + integer(3, 2)):
                    client.send(10894, rejected)
                    self.flush_commands(client)
                self.assertEqual(game.role("local", role)["hp"], 200)

                client.send(10894, use)
                client.send(1)
                updated = self.take(client, 10408)
                self.assertEqual((updated[1], updated[2], updated[4]), (0, 0, 0))
                self.assertEqual(dict(scalar_fields(updated[3])), {1: 6000, 2: guid, 3: 1, 4: 2})
                self.assertEqual(self.take(client, 12432)[2], 1200)
                self.assertEqual(self.take(client, 10241), {1: 7, 2: 90000})
                self.assertEqual(self.take(client, 2), {})
                client.send(10894, use)
                self.flush_commands(client)
                self.assertEqual(game.role("local", role)["hp"], 1200)

        with self.serve(bag=HEALING_BAG, starting_stats=stats) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 10408), updated)
                cooldown = self.take(client, 10241)
                self.assertEqual(cooldown[1], 7)
                self.assertTrue(0 < cooldown[2] <= 90000)
                self.assertEqual(self.take(client, 12432)[2], 1200)
                client.send(10894, use)
                self.flush_commands(client)

                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_bag_cooldowns SET expires_at = 0")
                    database.execute("UPDATE global_bag SET quantity = 1 WHERE guid = ?", (guid,))
                client.send(10894, use)
                cleared = self.take(client, 10408)
                self.assertEqual((cleared[1], cleared[2], cleared[4]), (0, 0, 0))
                self.assertEqual(dict(scalar_fields(cleared[3])), {1: 2**64 - 1, 2: 0, 3: 0, 4: 0})
                self.assertEqual(self.take(client, 12432)[2], 1500)
                self.assertEqual(self.take(client, 10241), {1: 7, 2: 90000})
                self.flush_commands(client)

    def test_bag_consumable_rolls_back_if_hp_write_fails(self):
        stats = {"1:0": dict(LAB_STARTING_STATS["1:0"], max_hp=1500)}
        with self.serve(bag=HEALING_BAG, starting_stats=stats) as (web, game):
            _, old_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, old_ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "HealingOwner")
                self.read_scene(client, role)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET hp = 200 WHERE character_id = ?", (role,))
                    database.execute("""
                        CREATE TRIGGER reject_healing BEFORE UPDATE OF hp ON global_role_stats
                        BEGIN SELECT RAISE(FAIL, 'test healing write failure'); END
                    """)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432)[2], 200)
                self.assertTrue(game.grant_item("local", role, 6000, 3))
                guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                use = integer(1, 0) + integer(2, guid) + integer(3, 1)
                client.send(10894, use)
                self.assertIsNone(client.receive())

            self.assertEqual(game.role("local", role)["hp"], 200)
            with closing(web.connect()) as database, database:
                self.assertEqual(tuple(database.execute("SELECT guid, quantity FROM global_bag").fetchone()), (guid, 3))
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_bag_cooldowns").fetchone()[0], 0)
                database.execute("DROP TRIGGER reject_healing")

            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, old_ticket) as client:
                self.assertEqual(self.take(client, 10003), {1: 1})
                self.assertIsNone(client.receive())
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {1: 6000, 2: guid, 3: 1, 4: 3})
                self.assertEqual(self.take(client, 12432)[2], 200)

                client.send(10894, use)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {1: 6000, 2: guid, 3: 1, 4: 2})
                self.assertEqual(self.take(client, 12432)[2], 1200)
                self.assertEqual(self.take(client, 10241), {1: 7, 2: 90000})
                client.send(10894, use)
                self.flush_commands(client)

            self.assertEqual(game.role("local", role)["hp"], 1200)
            with closing(web.connect()) as database:
                self.assertEqual(tuple(database.execute("SELECT guid, quantity FROM global_bag").fetchone()), (guid, 2))
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_bag_cooldowns").fetchone()[0], 1)

    def test_owned_inventory_move_receipt_does_not_restore_a_consumed_item(self):
        item_id, destination = 78031, 1
        bag = {"slots": 2, "items": {str(item_id): {
            "max_stack": 5, "bound": True, "restore_hp": 20, "cooldown_id": 7, "cooldown_ms": 90_000,
        }}}
        stats = {"1:0": dict(LAB_STARTING_STATS["1:0"], hp=10)}
        serve = partial(self.serve, bag=bag, starting_stats=stats)

        with serve() as (web, game):
            owner, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "Moving Remedy")
                self.read_scene(client, role)
            self.assertTrue(game.grant_item("local", role, item_id, 3))
            path = f"/characters/{role}/inventory"
            status, before = request(web.server_port, "GET", path, owner)
            self.assertEqual(status, 200)
            stack, = before["items"]
            guid = stack["guid"]
            move = {"action": "move", "request_id": "move-remedy", "guid": guid, "destination_slot": destination}
            moved = before | {"items": [stack | {"slot": destination}]}
            self.assertEqual(request(web.server_port, "POST", path, owner, move), (200, moved))

        with serve() as (web, game):
            owner, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                loaded = self.take(client, 10408)
                self.assertEqual((loaded[2], dict(scalar_fields(loaded[3]))),
                                 (destination, {1: item_id, 2: guid, 3: 1, 4: 3}))
                self.assertEqual(self.take(client, 12432)[2], 10)
                client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                changed = self.take(client, 10408)
                self.assertEqual((changed[2], dict(scalar_fields(changed[3]))),
                                 (destination, {1: item_id, 2: guid, 3: 1, 4: 2}))
                self.assertEqual(self.take(client, 12432)[2], 30)
                self.assertEqual(self.take(client, 10241)[1], 7)
                self.assertEqual(request(web.server_port, "POST", path, owner, move), (200, moved))
                self.flush_commands(client)
            consumed = before | {"items": [stack | {"slot": destination, "quantity": 2}]}
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, consumed))

        with serve() as (web, game):
            owner, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 10408), changed)
                self.assertEqual(self.take(client, 10241)[1], 7)
                self.assertEqual(self.take(client, 12432)[2], 30)
            self.assertEqual(request(web.server_port, "GET", path, owner), (200, consumed))

    def test_bag_consumable_restores_committed_use_when_reply_is_lost(self):
        def lose_update(connection, message, body):
            if message == 10408:
                connection.shutdown(socket.SHUT_RDWR)
                raise ConnectionAbortedError("Lost committed backpack update")
            send_frame(connection, message, body)

        stats = {"1:0": dict(LAB_STARTING_STATS["1:0"], max_hp=1500)}
        with patch("global_game.record") as events:
            with self.serve(bag=HEALING_BAG, starting_stats=stats) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, "LostHealingReply")
                    self.read_scene(client, role)
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_role_stats SET hp = 200 WHERE character_id = ?", (role,))
                    client.send(10276, integer(1, 1))
                    self.take(client, 11606)
                    self.assertEqual(self.take(client, 12432)[2], 200)
                    self.assertTrue(game.grant_item("local", role, 6000, 3))
                    guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                    use = integer(1, 0) + integer(2, guid) + integer(3, 1)
                    with patch("global_game.send_frame", side_effect=lose_update):
                        client.send(10894, use)
                        self.assertIsNone(client.receive())

            with self.serve(bag=HEALING_BAG, starting_stats=stats) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                    self.read_scene(client, role)
                    client.send(10276, integer(1, 1))
                    self.take(client, 11606)
                    stack = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual(stack, {1: 6000, 2: guid, 3: 1, 4: 2})
                    cooldown = self.take(client, 10241)
                    self.assertEqual(cooldown[1], 7)
                    self.assertTrue(0 < cooldown[2] <= 90000)
                    self.assertEqual(self.take(client, 12432)[2], 1200)
                    client.send(10894, use)
                    self.flush_commands(client)

                with closing(web.connect()) as database:
                    self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid = ?",
                                                      (guid,)).fetchone()[0], 2)
                self.assertEqual(game.role("local", role)["hp"], 1200)

        uses = [event.kwargs for event in events.call_args_list if event.args == ("game_item_used",)]
        self.assertEqual(uses, [{"role_id": role, "guid": guid, "hp": 1200, "slots": [0]}])

    def test_create_walk_and_reconnect_after_server_restart(self):
        destination = (207.0, 323.5, 202.0)
        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003), {1: 0, 38: 1})
                role = self.create(client, "LabRole")
                self.assertAlmostEqual(self.read_scene(client, role)[0], SPAWN[0], places=4)
                client.send(10276, integer(1, 1))
                client.send(10879, text(1, "Disabled") + integer(2, 1))
                client.send(13032, position(destination) + integer(4, 1))
                client.send(1, integer(1, 7))
                self.assertEqual(self.take(client, 2), {})
                game.next_heartbeat = 0
                self.assertGreater(self.take(client, 1)[1], 1_000_000_000)
                client.send(2)
            with closing(web.connect()) as database:
                self.assertEqual(tuple(database.execute(
                    "SELECT x, y, z FROM global_roles WHERE character_id = ?", (role,),
                ).fetchone()), destination)

        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                roles = self.take(client, 10003)
                self.assertEqual((roles[6], roles[7], roles[11]), (role, b"LabRole", 17))
                self.assertEqual(roles[38], 1)
                self.assertEqual(list(scalar_fields(roles[21])), [(1, 42), (1, 131)])
                self.assertEqual(roles[22], b"")
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354)[1], 0)
                self.assertEqual(self.read_scene(client, role), destination)

    def test_walk_on_checked_ground_and_recover_an_old_invalid_position(self):
        start = (0.25, 6.0, 0.25)
        valid = (0.25, 6.0, 0.75)
        above_ground = (0.25, 8.5, 0.75)
        underground = (0.25, 2.25, 0.75)
        empty = (0.75, 4.0, 0.25)
        outside = (0.25, 4.0, 1.0)
        (self.directory / "test.poles").write_bytes(
            struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 0.0, 2, 2)
            + struct.pack("<IBBHHHH", 0, 2, 0, 250, 150, 600, 598)
            + struct.pack("<IBBHHHHHH", 0, 2, 1, 300, 210, 600, 598, 220, 180)
            + struct.pack("<IBB", 0, 0, 0) * 2
        )
        profile = self.directory / "scene.json"
        profile.write_text(json.dumps({"class_id": 11, "spawn": start, "ground_poles": "test.poles"}),
                           encoding="utf-8")
        scene = load_scene(profile)
        with self.serve(scene) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "CheckedGround")
                self.assertEqual(self.read_scene(client, role), start)
                cases = (
                    (valid, valid), (above_ground, above_ground), (underground, above_ground),
                    (empty, above_ground), (outside, above_ground),
                )
                for destination, expected in cases:
                    with self.subTest(destination=destination):
                        client.send(13032, position(destination))
                        client.send(1)
                        self.take(client, 2)
                        attributes = game.role("local", role)
                        self.assertEqual(tuple(attributes[axis] for axis in "xyz"), expected)
            game.save_position("local", role, underground)

        with self.serve(scene) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role), start)
                attributes = game.role("local", role)
                self.assertEqual(tuple(attributes[axis] for axis in "xyz"), start)

    def test_keeps_the_verified_layer_across_movement_and_restart(self):
        start = (0.25, 6.0, 0.25)
        same_layer = (0.75, 6.25, 0.25)
        lower_layer = (0.75, 2.0, 0.25)
        across_gap = (1.75, 6.25, 0.25)
        two_surfaces = struct.pack("<IBBHHHH", 0, 2, 0, 200, 190, 625, 620)
        (self.directory / "test.poles").write_bytes(
            struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 0.0, 4, 1)
            + struct.pack("<IBBHHHH", 0, 2, 0, 200, 190, 600, 590)
            + two_surfaces + struct.pack("<IBB", 0, 0, 0) + two_surfaces
        )
        profile = self.directory / "scene.json"
        settings = {
            "class_id": 11, "spawn": start, "ground_poles": "test.poles", "require_ground_contact": True,
        }
        for control_y in (0.0, 12.0):
            with self.subTest(control_y=control_y):
                control = (start[0], control_y, start[2])
                profile.write_text(json.dumps(settings | {"spawn": control}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "spawn on a base surface"):
                    load_scene(profile)
        profile.write_text(json.dumps(settings), encoding="utf-8")
        scene = load_scene(profile)
        with self.serve(scene) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "VerifiedLayer")
                self.assertEqual(self.read_scene(client, role), start)
                client.send(10276, integer(1, 1))
                client.send(13032, position(same_layer))
                self.flush_commands(client)
                for destination in (lower_layer, across_gap, (0.75, 9.0, 0.25)):
                    with self.subTest(destination=destination):
                        client.send(13032, position(destination))
                        client.send(1)
                        self.assertEqual(self.take(client, 10049), {1: role, 2: 75, 3: 625, 4: 25})
                        self.take(client, 2)
                        self.assertEqual(tuple(game.role("local", role)[axis] for axis in "xyz"), same_layer)
                client.send(13032, position(start))
                self.flush_commands(client)
                self.assertEqual(tuple(game.role("local", role)[axis] for axis in "xyz"), start)
                client.send(13032, position(same_layer))
                self.flush_commands(client)

        with self.serve(scene) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role), same_layer)
            game.save_position("local", role, lower_layer)
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role), start)

    def test_restored_legacy_position_requires_a_single_unconditional_ground_surface(self):
        spawn = (0.25, 6.0, 0.25)
        saved = (0.75, 6.125, 0.25)
        class_id = 592
        one_surface = struct.pack("<IBBHH", 0, 1, 0, 600, 590)
        two_surfaces = struct.pack("<IBBHHHH", 0, 2, 0, 200, 190, 600, 590)
        conditional_surface = struct.pack("<IBBHHHH", 0, 1, 1, 600, 590, 650, 645)
        (self.directory / "test.poles").write_bytes(
            struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 0.0, 4, 1)
            + one_surface * 2 + two_surfaces + conditional_surface
        )
        profile = self.directory / "scene.json"
        settings = {"class_id": class_id, "spawn": spawn, "ground_poles": "test.poles"}
        profile.write_text(json.dumps(settings), encoding="utf-8")
        with self.serve(load_scene(profile)) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LegacyTerrain")
                self.read_scene(client, role, class_id=class_id)
                client.send(10276, integer(1, 1))
                client.send(13032, position(saved))
                self.flush_commands(client)
            row = game.role("local", role)
            self.assertEqual(tuple(row[key] for key in ("x", "y", "z", "scene_class", "ground_profile")),
                             (*saved, class_id, None))

        profile.write_text(json.dumps(settings | {"require_ground_contact": True}), encoding="utf-8")
        scene = load_scene(profile)
        original = self.database
        cases = (
            ("verified", None, saved),
            ("ambiguous", (1.25, 6.0, 0.25, class_id, None), spawn),
            ("conditional", (1.75, 6.0, 0.25, class_id, None), spawn),
            ("invalid_height", (0.75, 6.75, 0.25, class_id, None), spawn),
            ("wrong_scene", (*saved, 593, None), spawn),
            ("unknown_scene", (*saved, None, None), spawn),
            ("unknown_profile", (*saved, class_id, "0" * 64), spawn),
        )
        for label, saved_row, expected in cases:
            with self.subTest(case=label):
                self.database = self.directory / f"{label}.sqlite3"
                with (closing(sqlite3.connect(original.as_uri() + "?mode=ro", uri=True)) as source,
                      closing(sqlite3.connect(self.database)) as restored, restored):
                    source.backup(restored)
                    if saved_row is not None:
                        restored.execute("""
                            UPDATE global_roles SET x = ?, y = ?, z = ?, scene_class = ?, ground_profile = ?
                            WHERE character_id = ?
                        """, (*saved_row, role))
                with self.serve(scene) as (web, game):
                    for _ in range(2 if saved_row is None else 1):
                        _, ticket = self.ticket(web, TEST_KEY)
                        with self.connect(game, ticket) as client:
                            self.take(client, 10003)
                            client.send(11271, integer(1, role))
                            self.take(client, 12354)
                            self.assertEqual(self.read_scene(client, role, class_id=class_id), expected)
                        row = game.role("local", role)
                        self.assertEqual(tuple(row[key] for key in ("x", "y", "z", "scene_class", "ground_profile")),
                                         (*expected, class_id, scene.ground_profile))

    def test_applies_the_copy_environment_after_enter_and_clears_it_on_exit(self):
        source = Scene(11, (206.5, 323.5, 201.0))
        water = Scene(3553, (53.0, 291.5, 349.5), exit_to=11, environment_id=232)
        with self.serve(source, extra_scenes=(water,)) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "WaterEnvironment")
                self.assertEqual(self.read_scene(client, role), source.spawn)
                client.send(10276, integer(1, 1))
                self.flush_commands(client)

                self.assertTrue(game.transfer_role("local", role, water.class_id))
                self.assertEqual(self.read_scene(client, role, class_id=water.class_id, include_config=False),
                                 water.spawn)
                client.send(10276, integer(1, 0))
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12908), {1: 232})
                client.send(10276, integer(1, 1))
                self.flush_commands(client)

                client.send(10449)
                self.assertEqual(self.take(client, 10167), {})
                self.assertEqual(self.read_scene(client, role, include_config=False), source.spawn)
                client.send(10276, integer(1, 1))
                self.flush_commands(client)

    def test_map_lab_loads_a_profile_and_transfers_the_owned_role(self):
        """Retry a diagnostic transfer on the same connection after a database failure."""
        from run_global_map_lab import MapLabServer

        target = self.directory / "43.json"
        target.write_text(json.dumps({"class_id": 43, "spawn": [39, 300, 30], "exit_to": 11}),
                          encoding="utf-8")
        control = self.directory / "transfer.json"
        factory = partial(MapLabServer, profiles=self.directory, request_path=control)
        source = Scene(11, (206.5, 323.5, 201.0))
        with self.serve(source, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "MapLab")
                self.assertEqual(self.read_scene(client, role), source.spawn)
                client.send(10276, integer(1, 1))
                self.flush_commands(client)
                pending = control.with_suffix(".pending")
                request = json.dumps({"account_id": "local", "role_id": role, "scene_class": 43})
                rejected = Event()

                def record_error(event, **_fields):
                    if event == "map_test_error":
                        rejected.set()

                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER skip_transfer BEFORE UPDATE OF scene_class ON global_roles
                        WHEN NEW.scene_class = 43
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                with patch("run_global_map_lab.record", side_effect=record_error):
                    pending.write_text(request, encoding="utf-8")
                    pending.replace(control)
                    self.assertTrue(rejected.wait(3))
                self.flush_commands(client)
                self.assertEqual(game.role("local", role)["scene_class"], 11)
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER skip_transfer")

                pending.write_text(request, encoding="utf-8")
                pending.replace(control)
                self.assertEqual(self.read_scene(client, role, class_id=43, include_config=False), (39, 300, 30))
                self.assertFalse(control.exists())
                client.send(10276, integer(1, 1))
                client.send(10449)
                self.assertEqual(self.read_scene(client, role, include_config=False), source.spawn)

    def test_map_lab_places_points_on_the_ready_scene_surface(self):
        from inspect_poles import PoleGrid
        from run_global_map_lab import MapLabServer

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        layered = struct.pack("<IBBHHHH", 0, 2, 0, 250, 200, 425, 400)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1)
                          + cell + cell + layered)
        scene = Scene(11, (0.25, 2.5, 0.25), instance=2, ground=ground, require_ground_contact=True)
        control = self.directory / "transfer.json"
        factory = partial(MapLabServer, profiles=self.directory, request_path=control)
        point = [0.75, 2.75, 0.25]
        landed = (0.75, 2.5, 0.25)
        with self.serve(scene, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "MapPoint")
                self.assertEqual(self.read_scene(client, role), scene.spawn)
                self.assertIsNone(game.reposition_role("local", role, 11, point))
                client.send(10276, integer(1, 1))
                self.flush_commands(client)
                for account, target, entry in (
                    ("second", 11, point), ("local", 12, point),
                    ("local", 11, [1.25, 3.25, 0.25]), ("local", 11, [0.75, 4.0, 0.25]),
                ):
                    with self.subTest(account=account, target=target, entry=entry):
                        self.assertIsNone(game.reposition_role(account, role, target, entry))
                        self.assertEqual(tuple(game.role("local", role)[axis] for axis in "xyz"), scene.spawn)

                pending = control.with_suffix(".pending")
                pending.write_text(json.dumps({"account_id": "local", "role_id": role,
                                               "scene_class": 11, "position": point}), encoding="utf-8")
                pending.replace(control)
                self.assertEqual(self.take(client, 12856), dict(scalar_fields(integer(1, role) + position(landed, 2))))
                self.flush_commands(client)
                row = game.role("local", role)
                self.assertEqual((row["scene_class"], *(row[axis] for axis in "xyz")), (11, *landed))
                self.assertEqual(row["ground_profile"], scene.ground_profile)

    def test_leaves_the_instance_and_reconnects_to_the_destination(self):
        source = Scene(12, (218.25, 353.0, 265.5), exit_to=11)
        destination = Scene(11, (206.5, 323.5, 201.0))
        walked = (207.0, 323.5, 201.5)
        with self.serve(source, extra_scenes=(destination,)) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LeavesInstance")
                self.assertEqual(self.read_scene(client, role, class_id=12), source.spawn)
                client.send(10449)
                client.send(10276, integer(1, 0))
                client.send(10449)
                client.send(1)
                self.take(client, 2)
                client.send(10276, integer(1, 1))
                client.send(10449, integer(1, 11))
                client.send(1)
                self.take(client, 2)
                client.send(10449)
                self.assertEqual(self.read_scene(client, role, include_config=False), destination.spawn)
                client.send(13032, position(source.spawn))
                client.send(10449)
                client.send(1)
                self.take(client, 2)
                row = game.role("local", role)
                self.assertEqual((row["scene_class"], *(row[axis] for axis in "xyz")),
                                 (11, *destination.spawn))
                client.send(10276, integer(1, 1))
                client.send(13032, position(walked))
                client.send(1)
                self.take(client, 2)

        with self.serve(source, extra_scenes=(destination,)) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role), walked)

    def test_authored_flight_round_trips_takeoff_position_landing_and_closed_scene(self):
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
        aircraft = 867401
        start, takeoff_position = (0.25, 2.5, 0.25), (0.25, 4.5, 0.25)
        air, floor = (0.75, 5, 0.25), (0.75, 2.5, 0.25)
        scene = Scene(74211, start, ground=ground, require_ground_contact=True,
                      practice_flight={"aircraft_id": aircraft, "profession": 1})
        closed = Scene(74212, start, ground=ground, require_ground_contact=True)
        serve = partial(self.serve, scene, extra_scenes=(closed,), starting_stats=LAB_STARTING_STATS)
        takeoff = position(start) + integer(4, aircraft)

        def mode(client, role, flying, xyz):
            payload = self.take(client, 10721)
            self.assertEqual((payload[1], payload[2], payload[6]), (role, flying, aircraft))
            self.assertEqual(tuple(struct.unpack("<f", payload[tag])[0] for tag in (3, 4, 5)), xyz)

        def saved(web, role):
            with closing(web.connect()) as database:
                coordinates = database.execute("SELECT x, y, z FROM global_roles WHERE character_id=?", (role,))
                flight = database.execute("SELECT aircraft_id FROM global_practice_flights WHERE character_id=?",
                                          (role,))
                return tuple(coordinates.fetchone()), [row[0] for row in flight]

        with serve() as (web, game):
            with self.connect(game, self.ticket(web, OTHER_KEY)[1]) as ineligible:
                self.take(ineligible, 10003)
                other = self.create(ineligible, "UnlicensedFlight", profession=4)
                self.read_scene(ineligible, other, class_id=scene.class_id)
                ineligible.send(10276, integer(1, 1))
                self.flush_commands(ineligible)
                ineligible.send(10285, takeoff)
                self.flush_commands(ineligible)
                self.assertEqual(saved(web, other), (start, []))
            with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "PracticeFlight")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                for bad in (position(start) + integer(4, aircraft + 1), takeoff + integer(5, 1)):
                    client.send(10285, bad)
                    self.flush_commands(client)
                self.assertEqual(saved(web, role), (start, []))
                client.send(10285, takeoff)
                mode(client, role, 1, takeoff_position)
                self.assertFalse(game.transfer_role("local", role, closed.class_id))
                client.send(13032, position(air))
                self.flush_commands(client)
                self.assertEqual(saved(web, role), (air, [aircraft]))
                client.send(10944, position(air) + integer(4, aircraft))
                self.flush_commands(client)
                self.assertEqual(saved(web, role), (air, [aircraft]))

        with serve() as (web, game):
            with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=scene.class_id), air)
                client.send(10276, integer(1, 1))
                mode(client, role, 1, air)
                self.take(client, 12432)
                client.send(10944, position(floor) + integer(4, aircraft))
                mode(client, role, 0, floor)
                self.assertEqual(saved(web, role), (floor, []))
                self.assertTrue(game.transfer_role("local", role, closed.class_id))
                self.read_scene(client, role, class_id=closed.class_id, include_config=False)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                client.send(10285, takeoff)
                self.flush_commands(client)
                client.send(13032, position(air))
                self.take(client, 10049)
                self.assertEqual(saved(web, role), (start, []))
                self.assertTrue(game.transfer_role("local", role, scene.class_id))
                self.read_scene(client, role, class_id=scene.class_id, include_config=False)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER reject_lift BEFORE UPDATE OF y ON global_roles
                        WHEN NEW.y = 4.5 BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(10285, takeoff)
                self.assertIsNone(client.receive_before_disconnect())
                self.assertEqual(saved(web, role), (start, []))

    def test_authored_flight_can_restart_after_profile_changes(self):
        for disable_profile in (True, False):
            with self.subTest(disable_profile=disable_profile):
                self.check_authored_flight_after_profile_change(disable_profile=disable_profile)

    def check_authored_flight_after_profile_change(self, *, disable_profile):
        from dataclasses import replace

        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        step = 0.5 if disable_profile else 2
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, step, step, step, 10.0, 1, 1) + cell)
        start = (0.25, 2.5, 0.25)
        lifted = (0.25, 4.5, 0.25)
        aircraft = 867401
        class_id = 74211 if disable_profile else 74212
        plain = Scene(class_id, start, ground=ground, require_ground_contact=True)
        flight = replace(plain, practice_flight={"aircraft_id": aircraft, "profession": 1})
        replacement = replace(plain, practice_flight={"aircraft_id": aircraft + 1, "profession": 1})

        with self.serve(flight, starting_stats=LAB_STARTING_STATS) as (web, game):
            with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "ResumedFlight" if disable_profile else "NewAircraft")
                self.read_scene(client, role, class_id=plain.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                client.send(10285, position(start) + integer(4, aircraft))
                self.assertEqual(self.take(client, 10721)[2], 1)

        for scene in (plain, flight) if disable_profile else (replacement,):
            with self.serve(scene, starting_stats=LAB_STARTING_STATS) as (web, game):
                if scene is plain:
                    with closing(web.connect()) as database, database:
                        database.execute("""
                            CREATE TRIGGER reject_flight_cleanup BEFORE DELETE ON global_practice_flights
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    try:
                        saved_role = game.role("local", role)
                        with self.assertRaises(sqlite3.IntegrityError):
                            game.persist_scene_entry("local", saved_role, scene, position=start, clear_flight=True)
                        self.assertEqual(game.role("local", role)["y"], lifted[1])
                    finally:
                        with closing(web.connect()) as database, database:
                            database.execute("DROP TRIGGER reject_flight_cleanup")
                with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.assertEqual(self.read_scene(client, role, class_id=scene.class_id),
                                     start if disable_profile else lifted)
                    client.send(10276, integer(1, 1))
                    self.take(client, 12432)
                    if scene is replacement:
                        client.send(13032, position(start))
                        self.flush_commands(client)
                    if scene.practice_flight is not None:
                        expected_aircraft = scene.practice_flight.aircraft_id
                        client.send(10285, position(start) + integer(4, expected_aircraft))
                        mode = self.take(client, 10721)
                        self.assertEqual((mode[2], mode[6]), (1, expected_aircraft))

    def test_server_transfers_only_a_ready_owned_role_to_configured_maps(self):
        destination = Scene(12, (218.25, 353.0, 265.5), instance=2)
        walked = (219.0, 353.0, 265.0)
        with self.serve(extra_scenes=(destination,)) as (web, game):
            _, first_ticket = self.ticket(web, TEST_KEY)
            _, second_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, first_ticket) as first, self.connect(game, second_ticket) as second:
                self.take(first, 10003)
                self.take(second, 10003)
                role = self.create(first, "MapTraveler")
                other_role = self.create(second, "StaysOnMap")
                self.read_scene(first, role)
                self.read_scene(second, other_role)
                self.assertFalse(game.transfer_role("local", role, 12))

                for client in (first, second):
                    client.send(10276, integer(1, 1))
                    client.send(1)
                    self.take(client, 2)
                for account, target in (("second", 12), ("local", 999), ("local", 11)):
                    self.assertFalse(game.transfer_role(account, role, target))
                self.assertTrue(game.transfer_role("local", role, 12))
                self.assertEqual(self.read_scene(first, role, class_id=12, include_config=False), destination.spawn)
                self.assertFalse(game.transfer_role("local", role, 11))
                first.send(13032, position(walked))
                first.send(1)
                self.take(first, 2)
                self.assertEqual(tuple(game.role("local", role)[axis] for axis in "xyz"), destination.spawn)
                self.assertEqual(game.role("second", other_role)["scene_class"], 11)

                first.send(10276, integer(1, 1))
                first.send(13032, position(walked))
                first.send(1)
                self.take(first, 2)
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=12), walked)

    def test_scene_sends_configured_npc_only_after_first_ack(self):
        profile = self.directory / "with-npc.json"
        npc = {"server_id": 2000001, "data_id": 53, "position": [207, 323.5, 202],
               "level": 9, "force": 1}
        profile.write_text(json.dumps({"class_id": 11, "spawn": SPAWN, "npcs": [npc]}), encoding="utf-8")
        with self.serve(load_scene(profile)) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "SeesGuide")
                self.read_scene(client, role)
                client.send(10276, integer(1, 0))
                client.send(1)
                self.take(client, 2)

                client.send(10276, integer(1, 1))
                packet = self.take(client, 10870)
                body = dict(scalar_fields(packet[1]))
                self.assertEqual(body, {1: 2000001, 2: 53, 3: struct.pack("<f", 207),
                                        4: struct.pack("<f", 323.5), 5: struct.pack("<f", 202),
                                        6: 1, 11: 9})
                client.send(10276, integer(1, 1))
                client.send(1)
                self.take(client, 2)

        profile.write_text(json.dumps({"class_id": 11, "spawn": SPAWN, "npcs": [npc, npc]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate NPC ID"):
            load_scene(profile)

    def test_tickets_and_role_ownership_are_isolated(self):
        """Reject foreign roles, reused tickets, and a name held by another account."""
        with self.serve() as (web, game):
            _, first_ticket = self.ticket(web, TEST_KEY)
            _, second_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, first_ticket) as first, self.connect(game, second_ticket) as second:
                self.take(first, 10003)
                self.take(second, 10003)
                first.send(10004, protocol_body(10004, "appearance"))
                created = self.take_body(first, 10005)
                self.assertEqual(created, protocol_body(10005, "created"))
                first_role = dict(scalar_fields(created))[5]
                self.read_scene(first, first_role)
                second.send(11271, integer(1, first_role))
                self.assertNotEqual(self.take(second, 12354)[1], 0)
                second.send(10004, text(1, "FirstRole") + integer(2, 0) + integer(3, 1))
                self.assertEqual(self.take_body(second, 10005), protocol_body(10005, "duplicate_name"))
                self.flush_commands(second)
                second_role = self.create(second, "SecondRole")
                self.read_scene(second, second_role)
                self.assertNotEqual(first_role, second_role)
            with self.connect(game, first_ticket) as replay:
                self.assertNotEqual(self.take(replay, 10003)[1], 0)

    def test_new_web_session_revokes_the_previous_ticket(self):
        with self.serve() as (web, game):
            _, old_ticket = self.ticket(web, TEST_KEY)
            _, new_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, old_ticket) as revoked:
                self.assertEqual(self.take(revoked, 10003), {1: 1})
            with self.connect(game, new_ticket) as allowed:
                self.assertEqual(self.take(allowed, 10003), {1: 0, 38: 1})

    def test_creation_defaults_resolve_to_the_profession_model(self):
        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(10004, text(1, "DefaultOutfit") + integer(2, 0) + integer(3, 4)
                            + integer(4, 1) + integer(5, 1) + integer(6, 1))
                created = self.take(client, 10005)
                self.assertEqual((created[6], created[7], created[8]), (77, 71, 2**64 - 1))
                self.take(client, 12035)
                self.take(client, 10954)
                player = self.take(client, 12507)
                self.assertEqual((player[29], player[13], player[11], player[12]), (77, 71, 2**64 - 1, 2**64 - 2))
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                roles = self.take(client, 10003)
                self.assertEqual((roles[11], roles[12], roles[14], roles[13]), (77, 71, 2**64 - 1, 2**64 - 2))

    def test_role_creation_rolls_back_if_its_game_record_is_not_saved(self):
        """Do not reserve the name when the game role cannot be written.

        A new login after restart can create the same name and enter its scene.
        """
        name = "RetryRole"
        with self.serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003), {1: 0, 38: 1})
                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER skip_game_role BEFORE INSERT ON global_roles
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(10004, text(1, name) + integer(2, 0) + integer(3, 1))
                self.assertIsNone(client.receive_before_disconnect())
                self.assertEqual(request(web.server_port, "GET", "/characters", token), (200, {"characters": []}))
                with closing(web.connect()) as database:
                    database.execute("DROP TRIGGER skip_game_role")

        with self.serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003), {1: 0, 38: 1})
                self.assertEqual(request(web.server_port, "GET", "/characters", token), (200, {"characters": []}))
                role = self.create(client, name)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.flush_commands(client)
                self.assertEqual(request(web.server_port, "GET", "/characters", token),
                                 (200, {"characters": [{"id": role, "name": name}]}))

    def test_client_properties_matches_the_role_packets(self):
        with self.serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "PropertiesRole")
                self.read_scene(client, role)
                path = f"/characters/{role}/client-properties"
                self.assertEqual(request(web.server_port, "GET", path)[0], 401)
                self.assertEqual(request(web.server_port, "GET", path, other),
                                 request(web.server_port, "GET", "/characters/2147483647/client-properties", other))
                self.assertEqual(request(web.server_port, "GET", path, other)[0], 404)

                status, preview = request(web.server_port, "GET", path, token)
                self.assertEqual(status, 200)
                self.assertEqual(preview["character"], {"id": role, "name": "PropertiesRole"})
                view = preview["messages"]["10333"]
                self.assertEqual(len(view["fields"]), 198)
                self.assertEqual(len(view["envelope_fields"]), 5)
                self.assertEqual(len(preview["messages"]["12432"]["fields"]), 196)
                self.assertEqual(view["fields"]["3"]["value"], 1)
                self.assertEqual(view["fields"]["6"]["status"], "unset")
                self.assertEqual(view["fields"]["112"]["status"], "unset")
                self.assertFalse(preview["messages"]["12432"]["will_send"])

                with closing(web.connect()) as database:
                    database.execute("""
                        INSERT INTO global_role_stats (
                            character_id, level, hp, max_hp, mp, max_mp, experience,
                            strength, dexterity, vitality, magic, luck
                        ) VALUES (?, 2, 31, 49, 60, 61, 17, 7, 0, 8, 6, 0)
                    """, (role,))
                status, preview = request(web.server_port, "GET", path, token)
                self.assertEqual(status, 200)
                client.send(12356)
                view = dict(scalar_fields(self.take(client, 10333)[1]))
                client.send(10276, integer(1, 1))
                sync = self.take(client, 12432)
                for message, actual in (("10333", view), ("12432", sync)):
                    with self.subTest(message=message):
                        advertised = preview["messages"][message]
                        self.assertTrue(advertised["will_send"])
                        self.assertEqual(
                            {int(tag): field["value"] for tag, field in advertised["fields"].items()
                             if field["status"] == "sent"}, actual,
                        )
                        self.assertTrue(any(field["status"] == "unimplemented"
                                            for field in advertised["fields"].values()))
                self.assertEqual(preview["messages"]["10333"]["fields"]["104"]["value"], 0)
                self.assertEqual(preview["messages"]["12432"]["fields"]["55"]["value"], 0)
                self.assertEqual(preview["messages"]["12432"]["fields"]["8"]["status"], "unset")

    def test_client_properties_matches_conquest_progression_and_restart(self):
        """Keep the advertised Stats and HUD values in sync with committed level changes."""
        serve = partial(self.serve, progression=EARLY_CONQUEST_PROGRESSION,
                        starting_stats=EARLY_CONQUEST_STARTING_STATS)

        def assert_snapshot(web, token, client, role, sync, expected):
            """Check that the HTTP, Stats, and HUD views describe the same saved role.

            Args:
                web: Local server exposing the character properties endpoint.
                token: Session token for the character owner.
                client: Connected TCP client for the selected character.
                role: Character ID in both protocols.
                sync: Decoded HUD attributes sent by the server.
                expected: Level, current and maximum HP and MP, and remaining experience.
            """
            client.send(12356)
            view = dict(scalar_fields(self.take(client, 10333)[1]))
            self.assertEqual(tuple(view[tag] for tag in (3, 6, 7, 8, 9, 12)), expected)
            self.assertEqual(tuple(sync[tag] for tag in (2, 5, 3, 6, 9)), expected[1:])
            self.assertEqual(tuple(view[tag] for tag in (35, 37, 112)), (79, 79, 59))
            self.assertEqual((sync[8], sync[79]), (59, 79))

            status, preview = request(web.server_port, "GET", f"/characters/{role}/client-properties", token)
            self.assertEqual(status, 200)
            for message, values in (("10333", view), ("12432", sync)):
                with self.subTest(message=message):
                    fields = preview["messages"][message]["fields"]
                    self.assertEqual({int(tag): field["value"] for tag, field in fields.items()
                                      if field["status"] == "sent"}, values)

        for profession, name, hp in ((4, "ConquestBlademaster", 369), (9, "ConquestBladeSoul", 384)):
            with self.subTest(profession=profession):
                self.database = self.directory / f"client-properties-{profession}.sqlite3"
                expected = (2, hp, hp, 355, 355, 2)
                with serve() as (web, game):
                    token, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, name, profession=profession)
                        self.read_scene(client, role)
                        client.send(10276, integer(1, 1))
                        assert_snapshot(web, token, client, role, self.take(client, 12432), (1, 328, 342, 328, 328, 0))
                        self.assertTrue(game.grant_experience("local", role, 43))
                        sync = self.take(client, 12432)
                        self.assertEqual(self.take(client, 10716), {1: role, 20: 2})
                        self.assertEqual(self.take(client, 11468), {1: 43})
                        assert_snapshot(web, token, client, role, sync, expected)

                with serve() as (web, game):
                    token, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                        self.read_scene(client, role, level=2)
                        client.send(10276, integer(1, 1))
                        assert_snapshot(web, token, client, role, self.take(client, 12432), expected)

    def test_role_switch_restores_each_owned_role_snapshot(self):
        """Keep position, appearance, and mission state distinct when switching roles."""
        scene = Scene(41, (0.0, 0.0, 0.0))
        mission_id = LAB_QUEST["mission_id"]
        mission = integer(1, mission_id)
        appearances = ((17, 23, 31, 42, 131), (18, 24, 32, 43, 132))
        positions = ((1.0, 0.0, 0.25), (0.0, 0.0, 1.5))
        roles = []

        def create(client, name, appearance):
            client.send(
                10004,
                text(1, name) + integer(2, 0) + integer(3, 1)
                + b"".join(integer(field, value) for field, value in zip((4, 5, 6, 7, 7), appearance)),
            )
            result = self.take(client, 10005)
            self.assertEqual(result[1], 0)
            return result[5]

        def snapshot(client, role, appearance, location, experience):
            self.assertEqual(self.take(client, 12035), {587: 0})
            assignment = self.take(client, 10954)
            self.assertEqual((assignment[1], assignment[5]), (scene.class_id, role))
            self.assertEqual(tuple(struct.unpack("<f", assignment[tag])[0] for tag in (6, 7, 8)), location)
            player = self.take(client, 12507, repeated=True)
            fields = dict(player)
            self.assertEqual((fields[4], fields[29], fields[13], fields[11]), (role, *appearance[:3]))
            self.assertEqual([value for tag, value in player if tag == 44], list(appearance[3:]))
            client.send(10276, integer(1, 1))
            attributes = self.take(client, 12432)
            self.assertEqual((attributes[1], attributes[9]), (role, experience))
            return self.take(client, 11306, repeated=True)

        def select(client, index):
            role = roles[index]
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            return snapshot(client, role, appearances[index], positions[index], 7 if index == 0 else 0)

        def return_to_roles(client):
            """Expect the role selection acknowledgement and keep the same session."""
            client.send(11386, integer(1, 2))
            client.send(1)
            self.assertEqual(self.take(client, 12737), {1: 2})
            self.assertEqual(self.take(client, 2), {})

        options = dict(quest=LAB_QUEST, starting_stats=LAB_STARTING_STATS)
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11386, integer(1, 2))
                self.flush_commands(client)
                roles.append(create(client, "SnapshotOne", appearances[0]))
                snapshot(client, roles[0], appearances[0], scene.spawn, 0)
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482)[2], 1)
                client.send(13032, position((3.0, 0.0, 0.0)))
                self.assertEqual(self.take(client, 11827)[3], 2)
                client.send(13032, position(scene.spawn))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 7)
                self.assertEqual(self.take(client, 11468), {1: 7})
                client.send(13032, position(positions[0]))
                self.flush_commands(client)

                roles.append(create(client, "SnapshotTwo", appearances[1]))
                snapshot(client, roles[1], appearances[1], scene.spawn, 0)
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482)[2], 1)
                client.send(13032, position(positions[1]))
                self.flush_commands(client)
                completed = select(client, 0)
                pending = select(client, 1)
                self.assertFalse(any(tag == 1 for tag, _ in completed))
                self.assertTrue(any(value for tag, value in completed if tag == 2))
                self.assertEqual(pending[0][0], 1)
                self.assert_mission_entry(pending[0][1], mission_id, 1)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                login = self.take(client, 10003, repeated=True)
                self.assertEqual([value for tag, value in login if tag == 6], roles)
                login_appearances = [
                    tuple(value for _, value in scalar_fields(body)) for tag, body in login if tag == 21
                ]
                self.assertEqual(login_appearances, [item[3:] for item in appearances])
                self.assertEqual(select(client, 1), pending)
                self.assertEqual(select(client, 0), completed)

                for payload in (b"", integer(1, 0), integer(1, 1), integer(1, 3),
                                integer(1, 2) + integer(1, 2), text(1, "2")):
                    client.send(11386, payload)
                    self.flush_commands(client)
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[1], roles[0])

                return_to_roles(client)
                client.send(11386, integer(1, 2))
                client.send(10276, integer(1, 1))
                client.send(12356)
                self.flush_commands(client)
                self.assertEqual(select(client, 1), pending)
                return_to_roles(client)
                self.assertEqual(select(client, 0), completed)

    def test_return_to_roles_removes_scene_and_world_presence(self):
        """Stop publishing the old role when it returns to the character list."""
        factory = partial(GlobalGameServer, scene_players=True)
        config = {223: 1, 587: 0, 592: 0, 733: 0}
        world = integer(2, 1)
        with self.serve(world_chat_cooldown=0, game_factory=factory) as (web, game):
            with (self.connect(game, self.ticket(web, TEST_KEY)[1]) as player,
                  self.connect(game, self.ticket(web, OTHER_KEY)[1]) as observer):
                self.take(player, 10003)
                self.take(observer, 10003)
                role = self.create(player, "ReturningRole")
                peer = self.create(observer, "ObserverRole")
                for client, role_id in ((player, role), (observer, peer)):
                    self.read_scene(client, role_id, config=config)
                    client.send(10276, integer(1, 1))
                self.assertEqual(self.take(player, 12507)[4], peer)
                self.assertEqual(self.take(observer, 12507)[4], role)
                player.send(10879, text(1, "Before return") + world)
                for client in (player, observer):
                    actor = dict(scalar_fields(self.take(client, 12560)[5]))
                    self.assertEqual(actor[1], role)
                observer.send(11926, integer(1, role))
                self.assertEqual(self.take(observer, 11820)[1], role)

                player.send(11386, integer(1, 2))
                player.send(1)
                self.assertEqual(self.take(player, 12737), {1: 2})
                self.assertEqual(self.take(player, 2), {})
                self.assertEqual(self.take(observer, 10528), {1: role})
                self.assertIsNone(game.active_handler(web.account_for_session("local"), role))
                player.send(10879, text(1, "From role selection") + world)
                self.flush_commands(player)
                observer.send(11926, integer(1, role))
                self.flush_commands(observer)
                observer.send(10879, text(1, "While choosing a role") + world)
                self.assertEqual(self.take(observer, 12560)[1], b"While choosing a role")
                self.flush_commands(observer)
                self.flush_commands(player)

    def test_stats_reads_the_selected_roles_saved_attributes(self):
        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(12356)
                role = self.create(client, "StatsRole")
                self.read_scene(client, role)
                client.send(12356)
                view = self.take(client, 10333)
                self.assertEqual(dict(scalar_fields(view[1])), {1: role, 2: 1, 3: 1})
                with closing(web.connect()) as database:
                    database.execute("""
                        INSERT INTO global_role_stats (
                            character_id, level, hp, max_hp, mp, max_mp, experience,
                            strength, dexterity, vitality, magic, luck
                        ) VALUES (?, 2, 31, 49, 60, 61, 17, 7, 9, 8, 6, 0)
                    """, (role,))
                client.send(10276)
                sync = self.take(client, 12432)
                self.assertEqual(sync, {1: role, 2: 31, 3: 60, 5: 49, 6: 61, 9: 17, 55: 0})
                expected = {
                    1: role, 2: 1, 3: 2, 6: 31, 7: 49, 8: 60, 9: 61,
                    12: 17, 13: 7, 14: 9, 15: 8, 16: 6, 104: 0,
                }
                for _ in range(2):
                    client.send(12356)
                    self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1])), expected)
        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003)[9], 2)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=2)
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1])), expected)


    def seed_progression_role(self, web, role, experience):
        with closing(web.connect()) as database:
            database.execute("""
                INSERT INTO global_role_stats (
                    character_id, level, hp, max_hp, mp, max_mp, experience,
                    strength, dexterity, vitality, magic
                ) VALUES (?, 2, 31, 49, 60, 61, ?, 7, 9, 8, 6)
            """, (role, experience))

    def test_local_title_selection_restores_an_owned_title_and_hides_it_on_request(self):
        """Display an older earned title without losing access to earned titles."""
        from global_titles import award_title

        with self.serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            other, _ = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TitleKeeper")
                self.read_scene(client, role)
            with closing(web.connect()) as database, database:
                award_title(database, role, 71001, 2_000)
                award_title(database, role, 71002, 2_001)
            path = f"/characters/{role}/titles"
            self.assertEqual(request(web.server_port, "GET", path, other)[0], 404)
            status, state = request(web.server_port, "GET", path, token)
            self.assertEqual(status, 200, state)
            self.assertEqual(state["active_title"], 71002)
            self.assertEqual(request(web.server_port, "POST", path, token, {"title_id": 71003})[0], 409)
            self.assertEqual(request(web.server_port, "POST", path, token, {"title_id": 71001})[1]["active_title"],
                             71001)

        for expected in (71001, 0):
            with self.serve() as (web, game):
                token, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.take(client, 12035)
                    titles = self.take(client, 11489, repeated=True)
                    self.assertEqual([value for field, value in titles if field == 1], [71001, 71002])
                    self.assertEqual(dict(titles)[7], expected)
                    self.read_scene(client, role, include_config=False, title_id=expected)
                    client.send(10276, integer(1, 1))
                    self.flush_commands(client)
                    status, unchanged = request(web.server_port, "GET", path, token)
                    self.assertEqual(status, 200, unchanged)
                    self.assertEqual(unchanged["active_title"], expected or None)
                    if expected:
                        status, hidden = request(web.server_port, "POST", path, token, {"title_id": None})
                        self.assertEqual(status, 200, hidden)
                        self.assertIsNone(hidden["active_title"])
                        self.assertEqual(hidden["titles"], unchanged["titles"])
                        self.assertEqual(self.take(client, 10574), {1: role, 2: 0})

    def test_native_title_display_requires_ownership_and_restores_the_choice(self):
        """Set or hide an earned title from a confirmed native role."""
        from global_titles import award_title

        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            other, other_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "NativeTitles")
                self.read_scene(client, role)
            with self.connect(game, other_ticket) as client:
                self.take(client, 10003)
                other_role = self.create(client, "ForeignTitle")
                self.read_scene(client, other_role)
            with closing(web.connect()) as database, database:
                award_title(database, role, 114, 2_000)
                award_title(database, role, 150, 2_001)
                award_title(database, other_role, 71003, 2_002)

            token, ticket = self.ticket(web, TEST_KEY)
            path = f"/characters/{role}/titles"
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.take(client, 12035)
                self.assertEqual(self.take(client, 11489)[7], 150)
                self.read_scene(client, role, include_config=False, title_id=150)
                client.send(11173, integer(1, 114))
                self.flush_commands(client)
                self.assertEqual(request(web.server_port, "GET", path, token)[1]["active_title"], 150)
                client.send(10276, integer(1, 1))
                self.flush_commands(client)

                client.send(11173, integer(1, 114))
                client.send(1)
                self.assertEqual(self.take(client, 10574), {1: role, 2: 114})
                self.assertEqual(self.take(client, 2), {})
                selected = request(web.server_port, "GET", path, token)[1]
                self.assertEqual(selected["active_title"], 114)

                for message, payload in ((11173, integer(1, 71003)), (11173, integer(1, 71004)),
                                         (11173, integer(1, 0)), (11173, integer(1, 150) + integer(1, 114)),
                                         (11849, integer(1, 114))):
                    with self.subTest(message=message, payload=payload):
                        client.send(message, payload)
                        self.flush_commands(client)
                        self.assertEqual(request(web.server_port, "GET", path, token)[1], selected)

                client.send(11849)
                self.assertEqual(self.take(client, 10574), {1: role, 2: 0})
                status, hidden = request(web.server_port, "GET", path, token)
                self.assertEqual((status, hidden), (200, selected | {"active_title": None}))
                client.send(11173, integer(1, 150))
                self.assertEqual(self.take(client, 10574), {1: role, 2: 150})
                client.send(11173, integer(1, 114))
                self.assertEqual(self.take(client, 10574), {1: role, 2: 114})
                other_path = f"/characters/{other_role}/titles"
                self.assertEqual(request(web.server_port, "GET", other_path, other)[1]["active_title"], 71003)

        with self.serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.take(client, 12035)
                titles = self.take(client, 11489, repeated=True)
                self.assertEqual([value for field, value in titles if field == 1], [114, 150])
                self.assertEqual(dict(titles)[7], 114)
                self.read_scene(client, role, include_config=False, title_id=114)

    def test_authored_title_luck_follows_the_displayed_reward_across_relogin(self):
        """Use the displayed reward's luck in live updates and Stats after relogin."""
        scene = Scene(41, (0, 0, 0))
        rewards = ((7111, 820101, 17), (7112, 820102, 29))
        quests = [dict(LAB_QUEST, mission_id=mission, title_id=title, experience=0,
                       action={"complete_on_accept": True})
                  for mission, title, _ in rewards]
        bonuses = {str(title): luck for _, title, luck in rewards}
        serve = partial(self.serve, scene, quest=quests, starting_stats=LAB_STARTING_STATS,
                        game_factory=partial(GlobalGameServer, title_luck_bonuses=bonuses))
        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "AsterCartographer")
                self.take(client, 12035)
                self.take(client, 11489)
                self.read_scene(client, role, class_id=scene.class_id, include_config=False)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.take(client, 11306)
                for mission, title, luck in rewards:
                    payload = integer(1, mission)
                    client.send(11257, payload)
                    self.take(client, 10482)
                    self.take(client, 11827)
                    self.take(client, 11827)
                    client.send(12895, payload)
                    self.assertEqual(self.take(client, 12951)[3], title)
                    self.assertEqual(self.take(client, 10574), {1: role, 2: title})
                    self.assertEqual(self.take(client, 12432)[55], luck)
                    self.take(client, 12550)

                path = f"/characters/{role}/titles"
                status, state = request(web.server_port, "POST", path, token, {"title_id": None})
                self.assertEqual((status, state["active_title"]), (200, None))
                self.assertEqual([entry["title_id"] for entry in state["titles"]], [820101, 820102])
                self.assertEqual(self.take(client, 10574), {1: role, 2: 0})
                self.assertEqual(self.take(client, 12432)[55], 0)
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[104], 0)
                client.send(11173, integer(1, 820101))
                self.assertEqual(self.take(client, 10574), {1: role, 2: 820101})
                self.assertEqual(self.take(client, 12432)[55], 17)
                client.send(11173, integer(1, 820101))
                self.flush_commands(client)
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[104], 17)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.take(client, 12035)
                self.assertEqual(self.take(client, 11489)[7], 820101)
                self.read_scene(client, role, class_id=scene.class_id, include_config=False, title_id=820101)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[55], 17)
                self.take(client, 11306)
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[104], 17)
            with closing(web.connect()) as database:
                stored = database.execute("SELECT luck FROM global_role_stats WHERE character_id = ?", (role,))
                self.assertIsNone(stored.fetchone()[0])

    def test_quest_titles_are_granted_once_and_restore_the_current_title(self):
        scene = Scene(41, (0, 0, 0))
        quests = [dict(LAB_QUEST, mission_id=mission, title_id=title, experience=experience,
                       action={"complete_on_accept": True})
                  for mission, title, experience in ((321, 114, 73), (945, 150, 0))]
        options = dict(quest=quests, starting_stats=EARLY_CONQUEST_STARTING_STATS)
        created_at = 1796551793
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ConquestTitles", profession=4)
                self.take(client, 12035)
                self.assertEqual(self.take(client, 11489), {8: 0})
                self.read_scene(client, role, class_id=scene.class_id, include_config=False)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.take(client, 11306)
                for mission, title in ((321, 114), (945, 150)):
                    payload = integer(1, mission)
                    client.send(11257, payload)
                    self.assertEqual(self.take(client, 10482)[2], 1)
                    self.assertEqual(self.take(client, 11827)[3], 1)
                    self.assertEqual(self.take(client, 11827)[3], 2)
                    with patch("global_game.time", return_value=created_at):
                        client.send(12895, payload)
                        self.assertEqual(self.take(client, 12951), {1: 0, 3: title, 4: created_at, 5: 1, 8: 0})
                    self.assertEqual(self.take(client, 10574), {1: role, 2: title})
                    self.assertEqual(self.take(client, 12550), {1: mission, 2: 1})
                    if mission == 321:
                        self.assertEqual(self.take(client, 12432)[9], 73)
                        self.assertEqual(self.take(client, 11468), {1: 73})
                client.send(12895, integer(1, 321))
                self.assertEqual(self.take(client, 12550), {1: 321, 2: 0})
                self.flush_commands(client)

        with self.serve(scene) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.take(client, 12035)
                self.assertEqual(self.take(client, 11489, repeated=True), [
                    (1, 114), (1, 150), (2, created_at), (2, created_at), (7, 150), (8, 0), (9, 0), (9, 0),
                ])
                self.read_scene(client, role, class_id=scene.class_id, include_config=False, title_id=150)

    def test_quest_experience_automatically_levels_a_fresh_blademaster_and_persists(self):
        """Publish the committed level to the owner and a subsequently visible peer."""
        scene = Scene(41, (0, 0, 0))
        quests = [dict(LAB_QUEST, mission_id=105, experience=16, skill_soul=5000),
                  dict(LAB_QUEST, mission_id=254, experience=27)]
        options = dict(quest=quests, progression=EARLY_CONQUEST_PROGRESSION,
                       starting_stats=EARLY_CONQUEST_STARTING_STATS,
                       game_factory=partial(GlobalGameServer, scene_players=True))
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ConquestBlademaster", profession=4)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432), {1: role, 2: 328, 3: 328, 5: 342, 6: 328,
                                                            8: 59, 9: 0, 79: 79})
                self.take(client, 11306)

                for mission in (105, 254):
                    payload = integer(1, mission)
                    client.send(11257, payload)
                    self.assertEqual(self.take(client, 10482)[2], 1)
                    client.send(13032, position((3, 0, 0)))
                    self.assertEqual(self.take(client, 11827), {1: mission, 2: 0, 3: 2})
                    client.send(13032, position(scene.spawn))
                    client.send(12895, payload)
                    if mission == 105:
                        self.assertEqual(self.take(client, 12550), {1: 105, 2: 1})
                        attributes = self.take(client, 12432)
                        self.assertEqual((attributes[9], attributes[15]), (16, 5000))
                        self.assertEqual(self.take(client, 11468), {1: 16})
                        client.send(10381, integer(1, 0))
                        self.flush_commands(client)
                    else:
                        self.assertEqual(self.take(client, 12432), {1: role, 2: 369, 3: 355, 5: 369, 6: 355,
                                                                    8: 59, 9: 2, 15: 5000, 79: 79})
                        self.assertEqual(self.take(client, 10716), {1: role, 20: 2})
                        self.assertEqual(self.take(client, 11468), {1: 27})
                        self.assertEqual(self.take(client, 12550), {1: 254, 2: 1})
                        client.send(12895, payload)
                        self.assertEqual(self.take(client, 12550), {1: 254, 2: 0})

                _, observer_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, observer_ticket) as observer:
                    self.take(observer, 10003)
                    peer = self.create(observer, "ConquestObserver")
                    self.read_scene(observer, peer, class_id=scene.class_id)
                    observer.send(10276, integer(1, 1))
                    self.take(observer, 12432)
                    self.take(observer, 11306)
                    player = self.take(observer, 12507)
                    self.assertEqual(player[4], role)
                    self.assertEqual(dict(scalar_fields(player[1]))[11], 2)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003)[9], 2)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=2, class_id=scene.class_id)
                client.send(12356)
                view = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual(tuple(view[field] for field in (3, 6, 7, 8, 9, 12, 35, 37, 112)),
                                 (2, 369, 369, 355, 355, 2, 79, 79, 59))
                self.assertEqual(view[113], 5000)

    def test_server_experience_advances_only_supported_professions_and_thresholds(self):
        options = dict(progression=EARLY_CONQUEST_PROGRESSION, starting_stats=EARLY_CONQUEST_STARTING_STATS)
        with self.serve(**options) as (_, game):
            blade_soul = game.create_role("local", "ConquestBladeSoul", {2: 0, 3: 9}, [])["id"]
            unprofiled = game.create_role("local", "Unprofiled", {2: 0, 3: 1}, [])["id"]
            for role, awards in (
                (blade_soul, ((28, 1, 28, 328, 342, 328), (64, 2, 51, 384, 384, 355),
                              (7, 2, 58, 384, 384, 355), (7, 2, 65, 384, 384, 355),
                              (43, 3, 3, 427, 427, 383), (200, 3, 203, 427, 427, 383))),
                (unprofiled, ((43, 1, 43, 49, 49, 61),)),
            ):
                for amount, level, experience, hp, maximum, mana in awards:
                    with self.subTest(role=role, level=level, experience=experience):
                        self.assertTrue(game.grant_experience("local", role, amount))
                        row = game.role("local", role)
                        self.assertEqual((row["level"], row["experience"], row["hp"], row["max_hp"]),
                                         (level, experience, hp, maximum))
                        self.assertEqual((row["mp"], row["max_mp"]), (mana, mana))
            self.assertIsNone(game.advance_level("local", blade_soul))

    def test_manual_level_up_spends_experience_and_updates_role(self):
        rules = {"2": {"exp_required": 25, "stat_increases": {"max_hp": 11, "max_mp": 4, "strength": 2}}}
        with self.serve(progression=rules) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "Progression")
                self.read_scene(client, role)
                self.seed_progression_role(web, role, 17)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[9], 17)
                client.send(10381, integer(1, 0))
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[3], 2)
                self.assertFalse(game.grant_experience("second", role, 12))
                with web.account_for_session("local").lock:
                    self.assertTrue(game.grant_experience("local", role, 12))
                self.assertEqual(self.take(client, 12432)[9], 29)
                self.assertEqual(self.take(client, 11468), {1: 12})
                client.send(10381, integer(1, 1))
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[3], 2)
                client.send(10381, integer(1, 0))
                client.send(12356)
                self.assertEqual(self.take(client, 10716), {1: role, 20: 3})
                self.assertEqual(self.take(client, 12432), {1: role, 2: 31, 3: 60, 5: 60, 6: 65, 9: 4})
                view = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual(tuple(view[tag] for tag in (3, 7, 9, 12, 13)), (3, 60, 65, 4, 9))
                client.send(10381, integer(1, 0))
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1])), view)
        with self.serve() as (web, game):
            saved = game.role("local", role)
            self.assertEqual(tuple(saved[key] for key in ("level", "experience", "strength")), (3, 4, 9))
            self.assertFalse(game.grant_experience("local", role, 12))

    def test_committed_level_updates_visible_peer_without_exposing_private_attributes(self):
        """Publish the new level only to the owner and observers in the same instance."""
        scene = Scene(11, SPAWN, instance=1)
        isolated = Scene(11, SPAWN, instance=2)
        rules = {"2": {"exp_required": 25, "stat_increases": {"max_hp": 11, "strength": 2}}}
        third_key = "isolated-third-account-key-for-progression"
        options = dict(progression=rules, accounts=ACCOUNTS | {"third": third_key},
                       game_factory=partial(GlobalGameServer, scene_players=True))

        with self.serve(scene, **options) as (web, game):
            _, owner_ticket = self.ticket(web, TEST_KEY)
            _, observer_ticket = self.ticket(web, OTHER_KEY)
            _, outsider_ticket = self.ticket(web, third_key)
            with (self.connect(game, owner_ticket) as owner, self.connect(game, observer_ticket) as observer,
                  self.connect(game, outsider_ticket) as outsider):
                for client in (owner, observer, outsider):
                    self.take(client, 10003)
                owner_id = self.create(owner, "PromoteOwner")
                observer_id = self.create(observer, "PromotionPeer")
                outsider_id = self.create(outsider, "IsolatedObserver")
                for client, role_id in ((owner, owner_id), (observer, observer_id), (outsider, outsider_id)):
                    self.read_scene(client, role_id)
                self.seed_progression_role(web, owner_id, 24)

                outsider.send(10276, integer(1, 1))
                self.flush_commands(outsider)
                account = web.account_for_session("third")
                with account.lock:
                    handler = game.active_handler(account, outsider_id)
                    handler.enter_scene(game.role(account.id, outsider_id), destination=isolated)
                self.assertEqual(self.take(outsider, 10954)[2], isolated.instance)
                self.assertEqual(self.take(outsider, 12507)[2], isolated.instance)
                outsider.send(10276, integer(1, 1))
                self.flush_commands(outsider)

                owner.send(10276, integer(1, 1))
                self.assertEqual(self.take(owner, 12432)[9], 24)
                observer.send(10276, integer(1, 1))
                self.assertEqual(self.take(owner, 12507)[4], observer_id)
                visible = self.take(observer, 12507)
                self.assertEqual((visible[4], dict(scalar_fields(visible[1]))[11]), (owner_id, 2))

                owner.send(10381, integer(1, 0))
                self.flush_commands(owner)
                self.flush_commands(observer)
                self.flush_commands(outsider)
                unchanged = game.role("local", owner_id)
                self.assertEqual((unchanged["level"], unchanged["experience"], unchanged["strength"]), (2, 24, 7))

                self.assertTrue(game.grant_experience("local", owner_id, 3))
                self.assertEqual(self.take(owner, 12432)[9], 27)
                self.assertEqual(self.take(owner, 11468), {1: 3})
                self.flush_commands(observer)
                self.flush_commands(outsider)

                owner.send(10381, integer(1, 0))
                self.assertEqual(self.take(owner, 10716), {1: owner_id, 20: 3})
                attributes = self.take(owner, 12432)
                self.assertEqual((attributes[5], attributes[9]), (60, 2))
                self.flush_commands(owner)
                observer.send(1)
                self.assertEqual(self.take(observer, 10716), {1: owner_id, 20: 3})
                self.assertEqual(self.take(observer, 2), {})
                self.flush_commands(outsider)

                owner.send(10381, integer(1, 0))
                for client in (owner, observer, outsider):
                    self.flush_commands(client)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as owner:
                self.assertEqual(self.take(owner, 10003)[9], 3)
                owner.send(11271, integer(1, owner_id))
                self.assertEqual(self.take(owner, 12354), {1: 0, 2: owner_id})
                self.read_scene(owner, owner_id, level=3)
                owner.send(12356)
                view = dict(scalar_fields(self.take(owner, 10333)[1]))
                self.assertEqual(tuple(view[field] for field in (3, 7, 12, 13)), (3, 60, 2, 9))

    def test_concurrent_level_up_consumes_experience_once(self):
        rules = {
            "2": {"exp_required": 25, "stat_increases": {"strength": 2}},
            "3": {"exp_required": 25, "stat_increases": {"strength": 9}},
        }
        with self.serve(progression=rules) as (web, game):
            role = game.create_role("local", "Concurrent", {2: 0, 3: 1}, [])["id"]
            self.seed_progression_role(web, role, 25)
            ready = Barrier(2)

            def advance():
                ready.wait(timeout=3)
                return game.advance_level("local", role)

            with ThreadPoolExecutor(max_workers=2) as workers:
                first = workers.submit(advance)
                second = workers.submit(advance)
                self.assertEqual(sum(future.result() is not None for future in (first, second)), 1)
            saved = game.role("local", role)
            self.assertEqual(tuple(saved[key] for key in ("level", "experience", "strength")), (3, 0, 9))

    def test_native_mission_requires_action_and_awards_once(self):
        scene = Scene(41, (0.0, 0.0, 0.0))
        mission = integer(1, LAB_QUEST["mission_id"])
        with self.serve(scene, quest=LAB_QUEST) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LabCourier")
                self.read_scene(client, role, class_id=scene.class_id)
                self.seed_progression_role(web, role, 10)
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[9], 10)
                self.assertEqual(self.take(client, 11306, repeated=True), [(2, 0)] * 256)
                client.send(11257, integer(1, 702))
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(11257, mission)
                accepted = self.take(client, 10482)
                self.assertEqual(accepted[2], 1)
                self.assert_mission_entry(accepted[1], 701, 1)
                client.send(12040, mission + integer(2, 0) + integer(3, 2))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 701, 2: 0})
                client.send(13032, position((3.0, 0.0, 0.0)))
                self.assertEqual(self.take(client, 11827), {1: 701, 2: 0, 3: 2})
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 701, 2: 0})
                client.send(13032, position(scene.spawn))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 701, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 17)
                self.assertEqual(self.take(client, 11468), {1: 7})
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 701, 2: 0})
        with self.serve(scene, quest=LAB_QUEST) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=2, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[9], 17)
                done_flags = [0] * 256
                done_flags[21] = 1 << 29
                self.assertEqual(self.take(client, 11306, repeated=True), [(2, flag) for flag in done_flags])
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})

    def test_auto_probe_clears_skills_and_journals_rejected_attempts_for_one_role(self):
        """Use a synthetic encounter to observe the authored Auto probe journal."""
        target, skill = 8001, 77001
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(target, 2001, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill, "min_level": 1,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": scene.class_id, "server_id": target, "hp": 10}],
            "auto_probe": {"role_id": 1, "empty_skills": True},
        }
        enabled = integer(1, 1) + integer(2, 1)
        stopped = integer(1, 0) + integer(2, 0)
        attack = integer(1, skill) + integer(2, target)
        output = StringIO()
        with redirect_stdout(output), self.serve(scene, combat=combat, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "Probe Role")
                self.assertEqual(role, 1)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(12890, attack)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.assertEqual(self.take_body(client, 11754), b"")
                self.assertEqual(self.take(client, 12914, repeated=True), [(1, 2**64 - 1)] * 28)
                self.take(client, 12432)
                client.send(11214, enabled)
                client.send(12890, attack)
                client.send(12890, b"")
                client.send(11214, stopped)
                self.flush_commands(client)

            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                other = self.create(client, "Other Role")
                self.read_scene(client, other, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.assertEqual(self.take(client, 11754)[1], skill)
                self.assertEqual(self.take(client, 12914)[1], skill)
                self.take(client, 12432)
                client.send(11214, enabled)
                client.send(12890, attack)
                self.take(client, 10639)
                self.assertEqual(self.take(client, 10672), {1: target, 2: 7})

        events = [json.loads(line) for line in output.getvalue().splitlines()]
        probe = [event for event in events if event["event"].startswith("game_auto_probe_")]
        self.assertTrue(all(isinstance(event.pop("time"), str) for event in probe))
        self.assertTrue(all(type(event["active"]) is bool for event in probe if "active" in event))
        self.assertEqual(probe, [
            {"event": "game_auto_probe_attack_attempt", "role_id": role, "target_id": target},
            {"event": "game_auto_probe_state", "role_id": role, "active": True},
            {"event": "game_auto_probe_attack_attempt", "role_id": role, "target_id": target},
            {"event": "game_auto_probe_attack_attempt", "role_id": role, "target_id": None},
            {"event": "game_auto_probe_state", "role_id": role, "active": False},
        ])

    def test_combat_skill_bar_requires_an_available_basic_attack(self):
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(1100, 1200, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": 77001, "min_level": 2,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 41, "server_id": 1100, "hp": 10}],
        }
        for name, profile in (("BarNoProfile", None), ("BarLevelGate", combat)):
            with self.subTest(name=name), self.serve(scene, combat=profile,
                                                     starting_stats=LAB_STARTING_STATS) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role, class_id=41)
                    client.send(10276, integer(1, 1))
                    self.take(client, 10870)
                    self.assertEqual(self.take(client, 12432)[9], 0)
                    self.flush_commands(client)

    def test_normal_skill_bar_only_fills_a_permitted_empty_position_and_restores_it(self):
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(1100, 1200, (1, 0, 0), 1, 2),))
        basic, tiger_maw, drakewhirl = 42001, 41101, 40402
        combat = {
            "attacks": [{"profession": 4, "skill_id": basic, "min_level": 1,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 41, "server_id": 1100, "hp": 10}],
            "skill_bar": [{"profession": 4, "known_skills": [tiger_maw, drakewhirl], "editable_slots": [1, 2]}],
        }
        empty = 2**64 - 1
        serve = partial(self.serve, scene, combat=combat)

        def verify_bar(client, first_slot):
            self.assertEqual(self.take(client, 12914, repeated=True),
                             [(1, basic), (1, first_slot)] + [(1, empty)] * 26)

        def select(client, role):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, class_id=scene.class_id)

        def acknowledge(client, first_slot):
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            fields = self.take(client, 11754, repeated=True)
            self.assertEqual([value for field, value in fields if field == 1], [basic, tiger_maw, drakewhirl])
            self.assertEqual([value for field, value in fields if field == 2], [0, 1, 2])
            for level_field in (7, 11):
                self.assertEqual([value for field, value in fields if field == level_field], [1, 1, 2])
            verify_bar(client, first_slot)

        def assign(client, slot, skill):
            client.send(10579, integer(1, slot) + integer(2, skill))

        with self.serve(scene, combat={key: combat[key] for key in ("attacks", "targets")}) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LabSkillBar", profession=4)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.assertEqual(self.take(client, 11754)[1], basic)
                self.assertEqual(self.take(client, 12914), {1: basic})

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                select(client, role)
                assign(client, 1, tiger_maw)
                self.flush_commands(client)
                acknowledge(client, empty)
                for slot, skill in ((1, 99999), (3, tiger_maw), (0, tiger_maw), (28, tiger_maw)):
                    with self.subTest(slot=slot, skill=skill):
                        assign(client, slot, skill)
                        self.flush_commands(client)
                assign(client, 1, tiger_maw)
                verify_bar(client, tiger_maw)
                for slot, skill in ((1, drakewhirl), (2, tiger_maw)):
                    with self.subTest(slot=slot, skill=skill):
                        assign(client, slot, skill)
                        self.flush_commands(client)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                select(client, role)
                acknowledge(client, tiger_maw)

    def test_opt_in_visible_skill_bar_move_persists_without_replacing_another_skill(self):
        """Move a visible binding once while keeping fixed and occupied slots intact."""
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(1100, 1200, (1, 0, 0), 1, 2),))
        basic, chosen, fixed = 42001, 41101, 40402
        combat = {
            "attacks": [{"profession": 4, "skill_id": basic, "min_level": 1,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 41, "server_id": 1100, "hp": 10}],
            "skill_bar": [{"profession": 4, "known_skills": [chosen, fixed], "editable_slots": [1, 2, 4],
                           "default_slots": {"3": fixed}, "allow_slot_moves": True}],
        }
        empty = 2**64 - 1
        serve = partial(self.serve, scene, combat=combat)

        def verify_bar(client, first, second):
            """Read the whole panel after the requested change."""
            self.assertEqual(self.take(client, 12914, repeated=True),
                             [(1, basic), (1, first), (1, second), (1, fixed)] + [(1, empty)] * 24)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "VisibleSkillMove", profession=4)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11754)
                verify_bar(client, empty, empty)
                client.send(10579, integer(1, 1) + integer(2, chosen))
                verify_bar(client, chosen, empty)
                for position, skill in ((1, fixed), (3, chosen), (4, fixed), (0, chosen)):
                    client.send(10579, integer(1, position) + integer(2, skill))
                    self.flush_commands(client)
                client.send(10579, integer(1, 2) + integer(2, chosen))
                verify_bar(client, empty, chosen)
                client.send(10579, integer(1, 2) + integer(2, chosen))
                self.flush_commands(client)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11754)
                verify_bar(client, empty, chosen)

    def test_skill_bar_reuses_only_hidden_conflicts_after_a_profile_restart(self):
        """Restore the hidden entry if moving it to a visible slot fails."""
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(1100, 1200, (1, 0, 0), 1, 2),))
        basic, tiger_maw, higher_tiger_maw, drakewhirl = 42001, 41101, 41102, 40402
        combat = {
            "attacks": [{"profession": 4, "skill_id": basic, "min_level": 1,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 41, "server_id": 1100, "hp": 10}],
        }
        before = {"profession": 4, "known_skills": [tiger_maw, drakewhirl], "editable_slots": [1, 2]}
        after = {"profession": 4, "known_skills": [higher_tiger_maw, drakewhirl], "editable_slots": [1, 3]}
        role = None

        def verify_bar(client, assigned):
            slots = {0: basic} | assigned
            self.assertEqual(self.take(client, 12914, repeated=True),
                             [(1, slots.get(slot, 2**64 - 1)) for slot in range(28)])

        @contextmanager
        def enter(profile, assigned):
            nonlocal role
            configured = combat if profile is None else combat | {"skill_bar": [profile]}
            with self.serve(scene, combat=configured) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    if role is None:
                        role = self.create(client, "LabProfileChange", profession=4)
                    else:
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                    self.read_scene(client, role, class_id=scene.class_id)
                    client.send(10276, integer(1, 1))
                    self.take(client, 10870)
                    self.take(client, 11754)
                    if profile is None:
                        self.assertEqual(self.take(client, 12914), {1: basic})
                    else:
                        verify_bar(client, assigned)
                    yield web, client

        def assign(client, slot, skill, expected=None):
            client.send(10579, integer(1, slot) + integer(2, skill))
            client.send(1)
            if expected is not None:
                verify_bar(client, expected)
            self.assertEqual(self.take(client, 2), {})

        def stored(web):
            with closing(web.connect()) as database:
                rows = database.execute("SELECT slot,skill_id FROM global_skill_bar WHERE character_id=?", (role,))
                return dict(rows)

        old = {1: tiger_maw, 2: drakewhirl}
        with enter(before, {}) as (web, client):
            assign(client, 1, tiger_maw, {1: tiger_maw})
            assign(client, 2, drakewhirl, old)

        with enter(None, None) as (web, client):
            assign(client, 1, higher_tiger_maw)
            self.assertEqual(stored(web), old)

        with enter(after, {}) as (web, client):
            with closing(web.connect()) as database:
                database.execute("""
                    CREATE TRIGGER skip_skill_bar_assignment BEFORE INSERT ON global_skill_bar
                    WHEN NEW.slot = 3
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            client.send(10579, integer(1, 3) + integer(2, drakewhirl))
            response = client.receive_before_disconnect()
            self.assertEqual((response[0] if response is not None else None, stored(web)), (None, old))

        with closing(sqlite3.connect(self.database)) as database:
            database.execute("DROP TRIGGER skip_skill_bar_assignment")

        new = {1: higher_tiger_maw, 3: drakewhirl}
        with enter(after, {}) as (web, client):
            assign(client, 3, drakewhirl, {3: drakewhirl})
            assign(client, 1, drakewhirl)
            self.assertEqual(stored(web), {1: tiger_maw, 3: drakewhirl})
            assign(client, 1, higher_tiger_maw, new)

        with enter(after, new) as (web, _):
            self.assertEqual(stored(web), new)

    def test_activeness_defeat_rolls_back_if_progress_write_is_skipped(self):
        """Recover the target and mission after a skipped first Activeness write."""
        target, npc_data_id, mission_id = 10001, 1007, 701
        scene = Scene(11, (0, 0, 0), npcs=(
            SceneNpc(2001309, 5657, (0, 0, 0), 10, 1),
            SceneNpc(target, npc_data_id, (0, 0, 1), 28, 3),
        ))
        quest = {"scene_class": 11, "mission_id": mission_id,
                 "npc": {"data_id": 5657, "position": list(scene.spawn), "radius": 2},
                 "action": {"loot": {"npc_data_id": npc_data_id, "count": 1, "per_defeat": 1}}}
        combat = {
            "attacks": [{"profession": 1, "skill_id": 42100, "min_level": 1,
                         "damage": 5, "radius": 4, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 11, "server_id": target, "hp": 5, "experience": 7}],
        }
        activeness = {
            "day_start_hour_utc": 16, "minimum_level": 15,
            "defeat": {"npc_data_id": npc_data_id, "activity_id": 20, "points": 20, "limit": 1},
            "reward": {"award_index": 0, "required_points": 20, "item_id": 802, "quantity": 1},
        }
        bag = {"slots": 1, "items": {"802": {"max_stack": 999, "bound": True}}}
        serve = partial(self.serve, scene, quest=quest, combat=combat, activeness=activeness,
                        bag=bag, starting_stats=LAB_STARTING_STATS)

        def acknowledge(client):
            """Read the scene snapshot with a live target and no accrued points."""
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            actor = dict(scalar_fields(self.take(client, 10870)[1]))
            self.assertEqual((actor[1], actor[12], actor[15]), (target, 5, 5))
            for message in (11754, 12914, 11606):
                self.take(client, message)
            self.assertEqual(self.take(client, 12695)[1], 0)
            self.assertEqual(self.take(client, 12432)[9], 0)
            return self.take(client, 11306)

        def defeat(client):
            """Send one hit and read the reported points, or EOF after a storage failure."""
            client.send(12890, integer(1, 42100) + integer(2, target))
            response = client.receive()
            if response is None:
                return None
            self.assertEqual(response[0], 10639)
            self.assertEqual(self.take(client, 10672), {1: target, 2: 0})
            for message in (10708, 10937, 10716):
                self.take(client, message)
            self.assertEqual(self.take(client, 10528), {1: target})
            self.assertEqual(self.take(client, 11525), {1: mission_id, 2: 0, 3: 0, 4: 1})
            self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 2})
            return self.take(client, 12695)[1]

        def saved(web, role):
            """Read HP, mission stage and count, defeats, experience and cooldown from SQLite."""
            with closing(web.connect()) as database:
                return tuple(database.execute("""
                    SELECT (SELECT hp FROM global_combat_targets WHERE character_id = m.character_id),
                           m.stage, m.loot_count,
                           (SELECT defeats FROM global_activeness WHERE character_id = m.character_id),
                           s.experience,
                           EXISTS (SELECT 1 FROM global_combat_cooldowns WHERE character_id = m.character_id)
                    FROM global_missions m JOIN global_role_stats s USING (character_id)
                    WHERE m.character_id = ? AND m.mission_id = ?
                """, (role, mission_id)).fetchone())

        with patch("global_game.time", return_value=1796572800 - 1), patch("global_game.time_ns", return_value=10**9):
            with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "ActivenessRetry")
                self.read_scene(client, role)
                with closing(web.connect()) as database:
                    database.execute("UPDATE global_role_stats SET level = 15 WHERE character_id = ?", (role,))
                    database.execute("""
                        CREATE TRIGGER skip_activeness_defeat BEFORE INSERT ON global_activeness
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                acknowledge(client)
                client.send(11257, integer(1, mission_id))
                self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)
                self.assertEqual((defeat(client), saved(web, role)), (None, (None, 1, 0, None, 0, 0)))
                with closing(web.connect()) as database:
                    database.execute("DROP TRIGGER skip_activeness_defeat")

            with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, 15)
                self.assert_mission_entry(acknowledge(client)[1], mission_id, 1, count=0)
                self.assertEqual(defeat(client), 20)
                self.assertEqual(self.take(client, 12432)[9], 7)
                self.assertEqual(self.take(client, 11468), {1: 7})
                client.send(12890, integer(1, 42100) + integer(2, target))
                self.flush_commands(client)
                self.assertEqual(saved(web, role), (0, 2, 1, 1, 7, 1))

    def test_activeness_credits_a_configured_defeat_and_claims_a_milestone_once(self):
        activeness = {
            "day_start_hour_utc": 16, "minimum_level": 15,
            "defeat": {"npc_data_id": 1007, "activity_id": 20, "points": 20, "limit": 1},
            "reward": {"award_index": 0, "required_points": 20, "item_id": 802, "quantity": 1},
        }
        bag = {"slots": 1, "items": {"802": {"max_stack": 999, "bound": True}}}
        targets = (10001, 10002, 10003, 10004)
        combat = {
            "attacks": [{"profession": 1, "skill_id": 42100, "min_level": 1,
                         "damage": 5, "radius": 4, "cooldown_ms": 1}],
            "targets": [{"scene_class": 11, "server_id": target, "hp": 5} for target in targets],
        }
        scene = Scene(11, (0, 0, 0), npcs=tuple(SceneNpc(target, 1007, (0, 0, 1), 28, 3) for target in targets))
        serve = partial(self.serve, scene, starting_stats=LAB_STARTING_STATS, bag=bag, combat=combat, activeness=activeness)

        def state(client, count, claimed):
            counts = [0] * 73
            counts[20] = count
            self.assertEqual(self.take(client, 12695, repeated=True), [(1, 20 * count), (2, claimed)]
                             + [(3, value) for value in counts])

        def select(client, role, count, claimed, *, visible_targets, has_bag=False):
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, 15)
            client.send(10276, integer(1, 1))
            for _ in range(visible_targets):
                self.take(client, 10870)
            self.take(client, 11754)
            self.take(client, 12914)
            self.take(client, 11606)
            stack = dict(scalar_fields(self.take(client, 10408)[3])) if has_bag else None
            state(client, count, claimed)
            self.take(client, 12432)
            return stack

        def defeat(client, target):
            client.send(12890, integer(1, 42100) + integer(2, target))
            for message in (10639, 10672, 10708, 10937, 10716, 10528):
                self.take(client, message)

        claim = integer(1, 0)
        with patch("global_game.time", return_value=1796572800 - 1) as clock:
            with serve() as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, "ActivenessHunter")
                    self.read_scene(client, role)
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_role_stats SET level = 15 WHERE character_id = ?", (role,))
                    select(client, role, 0, 0, visible_targets=4)
                    client.send(11174, claim)
                    self.flush_commands(client)
                    defeat(client, targets[0])
                    state(client, 1, 0)
                    client.send(12890, integer(1, 42100) + integer(2, targets[0]))
                    self.flush_commands(client)
                    defeat(client, targets[1])
                    self.flush_commands(client)
                    client.send(10147)
                    state(client, 1, 0)

                    with closing(web.connect()) as database, database:
                        database.execute("""
                            INSERT INTO global_bag (character_id, slot, item_id, bound, quantity)
                            VALUES (?, 0, 802, 1, 999)
                        """, (role,))
                    client.send(11174, claim)
                    self.flush_commands(client)
                    client.send(10147)
                    state(client, 1, 0)
                    with closing(web.connect()) as database, database:
                        database.execute("DELETE FROM global_bag WHERE character_id = ?", (role,))
                    for payload in (b"", integer(1, 1), claim + claim):
                        client.send(11174, payload)
                        self.flush_commands(client)
                    with closing(web.connect()) as database:
                        database.execute("""
                            CREATE TRIGGER ignore_activeness_claim BEFORE UPDATE OF claimed ON global_activeness
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    client.send(11174, claim)
                    rejected = client.receive()
                    with closing(web.connect()) as database:
                        database.execute("DROP TRIGGER ignore_activeness_claim")
                        saved_progress = database.execute("""
                            SELECT defeats, claimed FROM global_activeness WHERE character_id = ?
                        """, (role,)).fetchone()
                        saved_reward = database.execute("""
                            SELECT quantity FROM global_bag WHERE character_id = ? AND item_id = 802
                        """, (role,)).fetchone()
                    self.assertEqual(tuple(saved_progress), (1, 0))
                    self.assertIsNone(rejected)
                    self.assertIsNone(saved_reward)

                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    select(client, role, 1, 0, visible_targets=2)
                    client.send(11174, claim)
                    item = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual(item, {1: 802, 2: item[2], 3: 1, 4: 1})
                    state(client, 1, 1)
                    client.send(11174, claim)
                    self.flush_commands(client)

            with serve() as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    self.assertEqual(select(client, role, 1, 1, visible_targets=2, has_bag=True), item)
                    client.send(11174, claim)
                    self.flush_commands(client)
                    clock.return_value += 1
                    game.next_heartbeat = 0
                    state(client, 0, 0)
                    client.send(11174, claim)
                    self.flush_commands(client)
                    defeat(client, targets[2])
                    state(client, 1, 0)
                    client.send(11174, claim)
                    self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), {**item, 4: 2})
                    state(client, 1, 1)
                    clock.return_value += 86400
                    game.next_heartbeat = 0
                    state(client, 0, 0)
                    next_boundary = clock.return_value + 86400
                    clock.return_value = next_boundary - 1
                    defeat(client, targets[3])
                    state(client, 1, 0)

            clock.return_value = next_boundary
            with serve() as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    self.assertEqual(select(client, role, 0, 0, visible_targets=0, has_bag=True), {**item, 4: 2})
                    client.send(11174, claim)
                    self.flush_commands(client)
                    client.send(10147)
                    state(client, 0, 0)
                with closing(web.connect()) as database:
                    self.assertEqual([tuple(row) for row in database.execute(
                        "SELECT defeats, claimed FROM global_activeness WHERE character_id = ? ORDER BY day", (role,)
                    )], [(1, 1), (1, 1), (1, 0)])
                    self.assertEqual(database.execute(
                        "SELECT quantity FROM global_bag WHERE character_id = ? AND item_id = 802", (role,)
                    ).fetchone()[0], 2)

    def test_additional_activeness_milestone_has_an_independent_claim_id_and_bit(self):
        """Keep the initial reward and claim a second tier on its own request ID."""
        west_patrol, east_patrol = 10001, 10002
        targets = (west_patrol, east_patrol)
        npc_template = 71007
        activeness = {
            "day_start_hour_utc": 16, "minimum_level": 1,
            "defeat": {"npc_data_id": npc_template, "activity_id": 20, "points": 20, "limit": 2},
            "reward": {"award_index": 0, "required_points": 20, "item_id": 802, "quantity": 1},
        }
        second_reward = {"claim_id": 41, "award_index": 1, "required_points": 40, "item_id": 2000, "quantity": 1}
        enhanced = activeness | {"additional_rewards": [second_reward]}
        reindexed = activeness | {"additional_rewards": [second_reward | {"award_index": 7}]}
        bag = {"slots": 2, "items": {str(item): {"max_stack": 999, "bound": True} for item in (802, 2000)}}
        combat = {
            "attacks": [{"profession": 1, "skill_id": 42100, "min_level": 1,
                         "damage": 5, "radius": 4, "cooldown_ms": 1}],
            "targets": [{"scene_class": 11, "server_id": target, "hp": 5} for target in targets],
        }
        scene = Scene(11, (0, 0, 0), npcs=tuple(SceneNpc(target, npc_template, (0, 0, 1), 1, 3) for target in targets))
        serve = partial(self.serve, scene, starting_stats=LAB_STARTING_STATS, bag=bag, combat=combat)

        def state(client, count, mask):
            counters = [0] * 73
            counters[20] = count
            self.assertEqual(self.take(client, 12695, repeated=True), [(1, 20 * count), (2, mask)]
                             + [(3, value) for value in counters])

        def read_stack(client):
            return dict(scalar_fields(self.take(client, 10408)[3]))

        def acknowledge(client, visible_targets, stacks, count, mask):
            client.send(10276, integer(1, 1))
            for _ in range(visible_targets):
                self.take(client, 10870)
            for message in (11754, 12914, 11606):
                self.take(client, message)
            self.assertEqual([read_stack(client) for _ in stacks], stacks)
            state(client, count, mask)
            self.take(client, 12432)

        def defeat(client, target):
            client.send(12890, integer(1, 42100) + integer(2, target))
            for message in (10639, 10672, 10708, 10937, 10716, 10528):
                self.take(client, message)

        def select(client):
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role)

        with patch("global_game.time", return_value=1796572800):
            with serve(activeness=activeness) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, "PatrolRewards")
                    self.read_scene(client, role)
                    acknowledge(client, 2, [], 0, 0)
                    defeat(client, west_patrol)
                    state(client, 1, 0)
                    client.send(11174, integer(1, 0))
                    first = read_stack(client)
                    self.assertEqual(first, {1: 802, 2: first[2], 3: 1, 4: 1})
                    state(client, 1, 1)

            with serve(activeness=enhanced) as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    select(client)
                    acknowledge(client, 1, [first], 1, 1)
                    client.send(11174, integer(1, 41))
                    self.flush_commands(client)
                    defeat(client, east_patrol)
                    state(client, 2, 1)
                    client.send(11174, integer(1, 1))
                    self.flush_commands(client)
                    with closing(web.connect()) as database, database:
                        database.execute("""
                            CREATE TRIGGER ignore_extra_claim BEFORE INSERT ON global_activeness_extra_claims
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    client.send(11174, integer(1, 41))
                    self.assertIsNone(client.receive_before_disconnect())
                    with closing(web.connect()) as database, database:
                        self.assertIsNone(database.execute(
                            "SELECT guid FROM global_bag WHERE character_id = ? AND item_id = 2000", (role,)
                        ).fetchone())
                        database.execute("DROP TRIGGER ignore_extra_claim")

                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    select(client)
                    acknowledge(client, 0, [first], 2, 1)
                    client.send(11174, integer(1, 41))
                    second = read_stack(client)
                    self.assertEqual(second, {1: 2000, 2: second[2], 3: 1, 4: 1})
                    self.assertNotEqual(second[2], first[2])
                    state(client, 2, 3)
                    client.send(11174, integer(1, 41))
                    self.flush_commands(client)

            for profile, mask in ((enhanced, 3), (reindexed, 129)):
                with self.subTest(mask=mask), serve(activeness=profile) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        select(client)
                        acknowledge(client, 0, [first, second], 2, mask)
                        for claim_id in (0, 41):
                            client.send(11174, integer(1, claim_id))
                        self.flush_commands(client)
                        client.send(10147)
                        state(client, 2, mask)
                    with closing(web.connect()) as database:
                        saved = database.execute(
                            "SELECT defeats, claimed FROM global_activeness WHERE character_id = ?", (role,)
                        ).fetchone()
                        self.assertEqual(tuple(saved), (2, 1))

    def test_second_activeness_milestone_rejects_stale_claim_after_day_boundary(self):
        """Require current-day points for a second-tier claim on an open connection."""
        template = 99101
        targets = range(99601, 99605)
        scene = Scene(11, (0, 0, 0), npcs=tuple(SceneNpc(target, template, (0, 0, 1), 1, 3) for target in targets))
        bag = {"slots": 2, "items": {str(item): {"max_stack": 99, "bound": True} for item in (4080, 4081)}}
        combat = {
            "attacks": [{"profession": 1, "skill_id": 42100, "min_level": 1,
                         "damage": 5, "radius": 4, "cooldown_ms": 1}],
            "targets": [{"scene_class": 11, "server_id": target, "hp": 5} for target in targets],
        }
        activeness = {
            "day_start_hour_utc": 16, "minimum_level": 1,
            "defeat": {"npc_data_id": template, "activity_id": 20, "points": 20, "limit": 2},
            "reward": {"award_index": 0, "required_points": 20, "item_id": 4080, "quantity": 1},
            "additional_rewards": [{"claim_id": 41, "award_index": 7, "required_points": 40,
                                    "item_id": 4081, "quantity": 1}],
        }

        def state(client, count, mask):
            """Verify the current day's points, claim flags, and defeat counter.

            Args:
                client: Connected TCP client for the selected role.
                count: Number of qualifying defeats on the current day.
                mask: Bit mask of claimed rewards for the current day.
            """
            counters = [0] * 73
            counters[20] = count
            self.assertEqual(self.take(client, 12695, repeated=True), [(1, 20 * count), (2, mask)]
                             + [(3, value) for value in counters])

        def defeat(client, target, count):
            """Defeat one target and verify its posted progress.

            Args:
                client: Connected TCP client for the selected role.
                target: Configured target ID for this encounter.
                count: Expected defeat total after the attack.
            """
            client.send(12890, integer(1, 42100) + integer(2, target))
            for message in (10639, 10672, 10708, 10937, 10716, 10528):
                self.take(client, message)
            state(client, count, 0)

        claim = integer(1, 41)
        claim_day = 20793
        boundary = claim_day * 86400 + activeness["day_start_hour_utc"] * 3600
        with patch("global_game.time", return_value=boundary - 1) as clock:
            with self.serve(scene, starting_stats=LAB_STARTING_STATS, bag=bag, combat=combat,
                            activeness=activeness) as (web, game):
                game.next_heartbeat = float("inf")
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, "BoundaryPatrol")
                    self.read_scene(client, role)
                    client.send(10276, integer(1, 1))
                    for _ in targets:
                        self.take(client, 10870)
                    for message in (11754, 12914, 11606):
                        self.take(client, message)
                    state(client, 0, 0)
                    self.take(client, 12432)
                    defeat(client, targets[0], 1)
                    defeat(client, targets[1], 2)

                    clock.return_value = boundary
                    client.send(11174, claim)
                    self.flush_commands(client)
                    client.send(10147)
                    state(client, 0, 0)
                    defeat(client, targets[2], 1)
                    defeat(client, targets[3], 2)
                    client.send(11174, claim)
                    stack = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual(stack, {1: 4081, 2: stack[2], 3: 1, 4: 1})
                    self.assertGreater(stack[2], 0)
                    state(client, 2, 128)
                    client.send(11174, claim)
                    self.flush_commands(client)
                with closing(web.connect()) as database:
                    claims = database.execute("""
                        SELECT day, claim_id FROM global_activeness_extra_claims WHERE character_id = ?
                    """, (role,))
                    self.assertEqual([tuple(row) for row in claims], [(claim_day, 41)])

    def test_mission_unlocks_configured_skill_and_spends_one_cooldown_for_its_area_hits(self):
        """Spend MP and cooldown once for an unlocked, multi-target skill."""
        scene = Scene(41, (0, 0, 0), npcs=(
            SceneNpc(8001, 2001, (1, 0, 0), 1, 2),
            SceneNpc(8002, 2002, (2, 0, 0), 1, 2),
            SceneNpc(8003, 2003, (-2, 0, 0), 1, 2),
        ))
        quest = dict(LAB_QUEST, action={"complete_on_accept": True})
        skill = 73001
        combat = {
            "attacks": [{"profession": 1, "skill_id": 77001, "min_level": 1,
                         "damage": 1, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 41, "server_id": obj_id, "hp": hp}
                        for obj_id, hp in ((8001, 10), (8002, 300), (8003, 300))],
            "skill_bar": [{"profession": 1, "known_skills": [skill, 73101], "editable_slots": [1, 2],
                           "default_slots": {"2": skill}, "unlock_mission": quest["mission_id"],
                           "attack_skills": {str(skill): {"damage": 155, "radius": 2.5, "cooldown_ms": 1000,
                                                        "area_radius": 1, "hits": 2, "mana_cost": 35}}}],
        }
        attack = integer(1, skill) + integer(2, 8001)
        later_attack = integer(1, skill) + integer(2, 8003)
        with patch("global_game.time_ns", return_value=1_000_000_000) as clock, self.serve(
            scene, quest=quest, combat=combat, starting_stats=LAB_STARTING_STATS,
        ) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TrialSkill")
                self.read_scene(client, role, class_id=41)
                client.send(10276, integer(1, 1))
                for _ in scene.npcs:
                    self.take(client, 10870)
                self.take(client, 11754)
                self.assertEqual(self.take(client, 12914, repeated=True), [(1, 77001)])
                self.assertEqual(self.take(client, 12432)[3], 61)
                self.take(client, 11306)
                client.send(12890, attack)
                self.flush_commands(client)

                mission = quest["mission_id"]
                client.send(11257, integer(1, mission))
                self.assert_mission_entry(self.take(client, 10482)[1], mission, 1)
                for stage in (1, 2):
                    self.assertEqual(self.take(client, 11827), {1: mission, 2: 0, 3: stage})
                self.assertIn((1, skill), self.take(client, 11754, repeated=True))
                self.assertEqual(self.take(client, 12914, repeated=True)[2], (1, skill))
                client.send(10579, integer(1, 2) + integer(2, 73101))
                client.send(10579, integer(1, 1) + integer(2, skill))
                self.flush_commands(client)
                client.send(10579, integer(1, 1) + integer(2, 73101))
                self.assertEqual(self.take(client, 12914, repeated=True)[1:3], [(1, 73101), (1, skill)])

                client.send(12890, attack)
                self.assertEqual(self.take(client, 10639)[1], skill)
                for target, hp, damage in ((8001, 0, 10), (8002, 145, 155), (8002, 0, 145)):
                    self.assertEqual(self.take(client, 10672), {1: target, 2: hp})
                    self.assertEqual(self.take(client, 10708), {1: target, 2: 7, 3: damage})
                self.assertEqual(self.take(client, 10937), {1: role, 2: 2, 3: skill})
                for target in (8001, 8002):
                    self.assertEqual(self.take(client, 10716), {1: target, 6: 1})
                    self.assertEqual(self.take(client, 10528), {1: target})
                self.assertEqual(self.take(client, 12432)[3], 26)
                client.send(12890, integer(1, 77001) + integer(2, 8003))
                self.flush_commands(client)
                clock.return_value += 2_000_000_000
                client.send(12890, later_attack)
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    saved = dict(database.execute("SELECT server_id, hp FROM global_combat_targets"))
                    mana, = database.execute("SELECT mp FROM global_role_stats WHERE character_id = ?",
                                             (role,)).fetchone()
                    cooldown, = database.execute("SELECT ready_at FROM global_combat_cooldowns WHERE character_id = ?",
                                                 (role,)).fetchone()
                self.assertEqual(saved, {8001: 0, 8002: 0})
                self.assertEqual((mana, cooldown), (26, 2000))

            _, new_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, new_ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=41)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11754)
                self.take(client, 12914)
                self.assertEqual(self.take(client, 12432)[3], 26)

    def test_authored_practice_rank_persists_slot_cost_effect_and_active_cooldown(self):
        skill, target = 876501, 806501
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(target, 206501, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": 876601, "min_level": 1,
                         "damage": 1, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 41, "server_id": target, "hp": 30}],
            "skill_bar": [{
                "profession": 1, "known_skills": [skill], "editable_slots": [1],
                "attack_skills": {str(skill): {"damage": 3, "radius": 2.5,
                                             "cooldown_ms": 1000, "mana_cost": 2}},
                "practice_upgrades": {str(skill): {"silver_cost": 7, "effect": {
                    "damage": 7, "radius": 2.5, "cooldown_ms": 4000, "mana_cost": 4,
                }}},
            }],
        }
        attack = integer(1, skill) + integer(2, target)
        upgrade = integer(1, skill) + integer(2, 0)
        role = None

        def skill_state(client, level, slot_skill):
            skills = self.take(client, 11754, repeated=True)
            self.assertIn((1, skill), skills)
            self.assertEqual([value for field, value in skills if field == 7], [1, level])
            self.assertEqual([value for field, value in skills if field == 11], [1, level])
            self.assertEqual(self.take(client, 12914, repeated=True)[1], (1, slot_skill))

        @contextmanager
        def entered(web, game, *, rank, slot, silver, mana):
            nonlocal role
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                if role is None:
                    role = self.create(client, "PracticeRank")
                else:
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                skill_state(client, rank, slot)
                self.assertEqual(self.take(client, 12432), {1: role, 10: silver})
                self.assertEqual(self.take(client, 12432)[3], mana)
                yield client

        def hit(client, hp, damage, mana):
            client.send(12890, attack)
            self.assertEqual(self.take(client, 10639)[1], skill)
            self.assertEqual(self.take(client, 10672), {1: target, 2: hp})
            self.assertEqual(self.take(client, 10708), {1: target, 2: 7, 3: damage})
            self.take(client, 10937)
            self.assertEqual(self.take(client, 12432)[3], mana)

        with patch("global_game.time_ns", return_value=1_000_000_000) as clock:
            with self.serve(scene, combat=combat, starting_stats=LAB_STARTING_STATS) as (web, game):
                with entered(web, game, rank=1, slot=2**64 - 1, silver=0, mana=61) as client:
                    client.send(10579, integer(1, 1) + integer(2, skill))
                    self.assertEqual(self.take(client, 12914, repeated=True)[1], (1, skill))
                    hit(client, 27, 3, 59)
                    client.send(11967, upgrade)
                    self.flush_commands(client)
                    with closing(web.connect()) as database, database:
                        self.assertEqual(database.execute("SELECT COUNT(*) FROM global_wallet").fetchone()[0], 0)
                        self.assertEqual(database.execute("SELECT COUNT(*) FROM global_practice_skill_ranks")
                                         .fetchone()[0], 0)
                        database.execute("INSERT INTO global_wallet VALUES (?, 0, 13)", (role,))
                        database.execute("""
                            CREATE TRIGGER reject_practice_rank BEFORE INSERT ON global_practice_skill_ranks
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    client.send(11967, upgrade)
                    self.assertIsNone(client.receive_before_disconnect())
                with closing(web.connect()) as database, database:
                    self.assertEqual(database.execute("SELECT balance FROM global_wallet").fetchone()[0], 13)
                    database.execute("DROP TRIGGER reject_practice_rank")
                with entered(web, game, rank=1, slot=skill, silver=13, mana=59) as client:
                    for body in (integer(1, skill) + integer(2, 1), integer(1, skill + 100)):
                        client.send(11967, body)
                        self.flush_commands(client)
                    client.send(11967, upgrade)
                    self.assertEqual(self.take(client, 12432), {1: role, 10: 6})
                    skill_state(client, 2, skill)
                    client.send(11967, upgrade)
                    self.flush_commands(client)
                    client.send(12890, attack)
                    self.flush_commands(client)
            with self.serve(scene, combat=combat, starting_stats=LAB_STARTING_STATS) as (web, game):
                with entered(web, game, rank=2, slot=skill, silver=6, mana=59) as client:
                    client.send(12890, attack)
                    self.flush_commands(client)
                    clock.return_value += 1_000_000_000
                    hit(client, 20, 7, 55)
                    with closing(web.connect()) as database:
                        cooldown = database.execute("SELECT ready_at FROM global_combat_cooldowns").fetchone()[0]
                    self.assertEqual(cooldown, 6000)

    def test_normal_skill_profile_does_not_enable_practice_rank(self):
        skill, target = 876501, 806501
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(target, 206501, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": 876601, "min_level": 1,
                         "damage": 1, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 41, "server_id": target, "hp": 30}],
            "skill_bar": [{"profession": 1, "known_skills": [skill], "editable_slots": [1],
                           "default_slots": {"1": skill}}],
        }
        with self.serve(scene, combat=combat, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "OrdinarySkill")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                skills = self.take(client, 11754, repeated=True)
                self.assertIn((1, skill), skills)
                self.assertEqual([value for field, value in skills if field == 7], [1, 1])
                self.assertEqual(self.take(client, 12914, repeated=True)[1], (1, skill))
                self.assertEqual(self.take(client, 12432)[3], 61)
                client.send(11967, integer(1, skill) + integer(2, 0))
                self.flush_commands(client)
            with closing(web.connect()) as database:
                self.assertIsNone(database.execute("""
                    SELECT name FROM sqlite_master WHERE name IN ('global_practice_skill_ranks', 'global_wallet')
                """).fetchone())

    def test_only_visible_peers_receive_an_accepted_local_skill_animation(self):
        """Share an accepted animation with the witness while keeping combat effects personal."""
        target, skill = 8001, 77001
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(target, 2001, (1, 0, 0), 1, 2),))
        other_instance = Scene(scene.class_id, scene.spawn, instance=2)
        other_key = "isolated-observer-account-for-local-animation"
        accounts = ACCOUNTS | {"isolated": other_key}
        factory = partial(GlobalGameServer, scene_players=True)
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill, "min_level": 1,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": scene.class_id, "server_id": target, "hp": 10}],
        }

        def acknowledge(client, *, has_target=True):
            """Enter the selected room and consume its normal initial snapshots."""
            client.send(10276, integer(1, 1))
            if has_target:
                self.take(client, 10870)
            self.take(client, 11754)
            self.take(client, 12914)
            self.take(client, 12432)

        with patch("global_game.time_ns", return_value=1_000_000_000), self.serve(
            scene, combat=combat, game_factory=factory, accounts=accounts, starting_stats=LAB_STARTING_STATS,
        ) as (web, game):
            _, actor_ticket = self.ticket(web, TEST_KEY)
            _, witness_ticket = self.ticket(web, OTHER_KEY)
            _, other_ticket = self.ticket(web, other_key)
            with (self.connect(game, actor_ticket) as actor, self.connect(game, witness_ticket) as witness,
                  self.connect(game, other_ticket) as isolated):
                self.take(isolated, 10003)
                isolated_role = self.create(isolated, "AnimationIsolated")
                self.read_scene(isolated, isolated_role, class_id=scene.class_id)
                acknowledge(isolated)
                self.flush_commands(isolated)
                account = web.account_for_session("isolated")
                with account.lock:
                    handler = game.active_handler(account, isolated_role)
                    handler.enter_scene(game.role(account.id, isolated_role), destination=other_instance)
                self.assertEqual(self.take(isolated, 10954)[2], other_instance.instance)
                self.assertEqual(self.take(isolated, 12507)[2], other_instance.instance)
                acknowledge(isolated, has_target=False)
                self.flush_commands(isolated)

                self.take(actor, 10003)
                actor_role = self.create(actor, "AnimationCaster")
                self.read_scene(actor, actor_role, class_id=scene.class_id)
                acknowledge(actor)
                self.flush_commands(actor)
                self.take(witness, 10003)
                witness_role = self.create(witness, "AnimationWitness")
                self.read_scene(witness, witness_role, class_id=scene.class_id)
                acknowledge(witness)
                self.assertEqual(self.take(actor, 12507)[4], witness_role)
                self.assertEqual(self.take(witness, 12507)[4], actor_role)

                attack = integer(1, skill) + integer(2, target)
                actor.send(12890, attack)
                result = self.take(actor, 10639)
                self.assertEqual((result[1], result[2], result[3]), (skill, actor_role, target))
                self.assertEqual(self.take(actor, 10672), {1: target, 2: 7})
                self.assertEqual(self.take(actor, 10708), {1: target, 2: 7, 3: 3})
                completed = self.take(actor, 10937)
                self.assertEqual(completed, {1: actor_role, 2: 2, 3: skill})
                self.flush_commands(actor)

                witness.send(1)
                self.assertEqual(self.take(witness, 10639), result)
                self.assertEqual(self.take(witness, 10937), completed)
                self.assertEqual(self.take(witness, 2), {})
                self.flush_commands(isolated)

                actor.send(12890, attack)
                self.flush_commands(actor)
                self.flush_commands(witness)
                self.flush_commands(isolated)
                with closing(web.connect()) as database:
                    recorded = [tuple(row) for row in database.execute(
                        "SELECT character_id, hp FROM global_combat_targets WHERE server_id = ?", (target,),
                    )]
                self.assertEqual(recorded, [(actor_role, 7)])

    def test_authored_shared_target_has_one_life_and_respawn_across_sessions(self):
        """Share health and the respawn boundary without sharing the victory award."""
        scene_id, actor_id, skill_id = 1201, 77021, 77022
        scene = Scene(scene_id, (0, 0, 0), npcs=(SceneNpc(actor_id, 77023, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill_id, "min_level": 1,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": scene_id, "server_id": actor_id, "hp": 5,
                         "experience": 2, "shared_respawn_ms": 60_000}],
        }
        factory = partial(GlobalGameServer, scene_players=True)
        serve = partial(self.serve, scene, combat=combat, game_factory=factory, starting_stats=LAB_STARTING_STATS)
        now = [100.0]
        attack = integer(1, skill_id) + integer(2, actor_id)

        def acknowledge(client, *, health=None):
            client.send(10276, integer(1, 1))
            self.take(client, 11754)
            self.take(client, 12914)
            self.take(client, 12432)
            if health is not None:
                npc = dict(scalar_fields(self.take(client, 10870)[1]))
                self.assertEqual((npc[1], npc[12], npc[15]), (actor_id, health, 5))

        def messages_before_reply(client):
            client.send(1)
            result = []
            while True:
                message, body = client.receive()
                if message == 2:
                    return result
                if message == 1:
                    client.send(2)
                elif message != 10615:
                    result.append((message, dict(scalar_fields(body))))

        def wait_for_updates(client, *required):
            waiting = set(required)
            result = []
            while waiting:
                message, body = client.receive()
                if message == 1:
                    client.send(2)
                elif message != 10615:
                    waiting.discard(message)
                    result.append((message, dict(scalar_fields(body))))
            return result

        with patch("global_game.time_ns", side_effect=lambda: int(now[0] * 1_000_000_000)), serve() as (web, game):
            web.clock = lambda: now[0]
            _, first_ticket = self.ticket(web, TEST_KEY)
            _, second_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, first_ticket) as first, self.connect(game, second_ticket) as second:
                self.take(first, 10003)
                first_role = self.create(first, "MeadowFirst")
                self.read_scene(first, first_role, class_id=scene_id)
                acknowledge(first, health=5)
                self.take(second, 10003)
                second_role = self.create(second, "MeadowSecond")
                self.read_scene(second, second_role, class_id=scene_id)
                acknowledge(second, health=5)
                self.assertEqual(self.take(first, 12507)[4], second_role)
                self.assertEqual(self.take(second, 12507)[4], first_role)

                first.send(12890, attack)
                first_frames = wait_for_updates(first, 10672)
                second_frames = wait_for_updates(second, 10672)
                for frames in (first_frames, second_frames):
                    self.assertIn((10672, {1: actor_id, 2: 2}), frames)

                second.send(12890, attack)
                second_frames = wait_for_updates(second, 10528, 11468)
                first_frames = wait_for_updates(first, 10528) + messages_before_reply(first)
                for frames in (first_frames, second_frames):
                    self.assertIn((10528, {1: actor_id}), frames)
                self.assertEqual([body for message, body in first_frames if message == 11468], [])
                self.assertEqual([body for message, body in second_frames if message == 11468], [{1: 2}])
                self.assertEqual(game.role("local", first_role)["experience"], 0)
                self.assertEqual(game.role("second", second_role)["experience"], 2)

        with patch("global_game.time_ns", side_effect=lambda: int(now[0] * 1_000_000_000)), serve() as (web, game):
            web.clock = lambda: now[0]
            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, second_role))
                self.take(client, 12354)
                self.read_scene(client, second_role, class_id=scene_id)
                acknowledge(client)
                now[0] = 159.999
                game.service_actions()
                client.send(12890, attack)
                premature = [message for message, _ in messages_before_reply(client)]
                self.assertNotIn(10870, premature)
                self.assertNotIn(10639, premature)
                with closing(web.connect()) as database:
                    hp = database.execute("SELECT hp FROM global_shared_combat_spawns").fetchone()[0]
                    self.assertEqual(hp, 0)
                now[0] = 160.0
                game.service_actions()
                npc = dict(scalar_fields(self.take(client, 10870)[1]))
                self.assertEqual((npc[1], npc[12], npc[15]), (actor_id, 5, 5))
                game.service_actions()
                self.assertNotIn(10870, [message for message, _ in messages_before_reply(client)])
                self.assertEqual(game.role("second", second_role)["experience"], 2)
                client.send(12890, attack)
                self.assertIn((10672, {1: actor_id, 2: 2}), wait_for_updates(client, 10672))
                now[0] += 1
                client.send(12890, attack)
                defeated = wait_for_updates(client, 10528, 11468)
                self.assertIn((10528, {1: actor_id}), defeated)
                self.assertEqual([body for message, body in defeated if message == 11468], [{1: 2}])
                self.assertEqual(game.role("second", second_role)["experience"], 4)

    def test_shared_target_snapshot_is_isolated_across_active_scene_transfers(self):
        scene_id, actor_id, skill_id = 1201, 77021, 77022
        scene = Scene(scene_id, (0, 0, 0), instance=1, npcs=(SceneNpc(actor_id, 77023, (1, 0, 0), 1, 2),))
        separate = Scene(scene_id, (0, 0, 0), instance=2, npcs=scene.npcs)
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill_id, "min_level": 1,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": scene_id, "server_id": actor_id, "hp": 5, "shared_respawn_ms": 60_000}],
        }

        def acknowledge(client, hp):
            client.send(10276, integer(1, 1))
            for message in (11754, 12914, 12432):
                self.take(client, message)
            npc = dict(scalar_fields(self.take(client, 10870)[1]))
            self.assertEqual((npc[1], npc[12]), (actor_id, hp))

        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(scene, combat=combat, game_factory=factory, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, first_ticket = self.ticket(web, TEST_KEY)
            _, second_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, first_ticket) as first, self.connect(game, second_ticket) as second:
                self.take(first, 10003)
                first_role = self.create(first, "FirstRoom")
                self.read_scene(first, first_role, class_id=scene_id)
                acknowledge(first, 5)
                first.send(12890, integer(1, skill_id) + integer(2, actor_id))
                for message in (10639, 10708, 10937):
                    self.take(first, message)
                self.assertEqual(self.take(first, 10672), {1: actor_id, 2: 2})

                self.take(second, 10003)
                second_role = self.create(second, "LateRoom")
                self.read_scene(second, second_role, class_id=scene_id)
                acknowledge(second, 2)
                self.assertEqual(self.take(second, 12507)[4], first_role)
                self.assertEqual(self.take(first, 12507)[4], second_role)

                account = web.account_for_session("second")
                for destination, hp in ((separate, 5), (scene, 2)):
                    with account.lock:
                        handler = game.active_handler(account, second_role)
                        handler.enter_scene(game.role(account.id, second_role), destination=destination)
                    if destination is separate:
                        self.assertEqual(self.take(second, 10528), {1: first_role})
                        self.assertEqual(self.take(first, 10528), {1: second_role})
                    self.assertEqual(self.take(second, 10954)[2], destination.instance)
                    self.assertEqual(self.take(second, 12507)[2], destination.instance)
                    acknowledge(second, hp)
                self.assertEqual(self.take(second, 12507)[4], first_role)
                self.assertEqual(self.take(first, 12507)[4], second_role)

    def test_shared_target_yields_its_id_to_a_live_player_in_the_same_room(self):
        """Hide a colliding actor before publishing the joining player object."""
        scene_id, actor_id, skill_id = 1201, 2, 77022
        scene = Scene(scene_id, (0, 0, 0), npcs=(SceneNpc(actor_id, 77023, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill_id, "min_level": 1,
                         "damage": 5, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": scene_id, "server_id": actor_id, "hp": 5, "shared_respawn_ms": 60_000}],
        }

        def enter(client, name):
            self.take(client, 10003)
            role = self.create(client, name)
            self.read_scene(client, role, class_id=scene_id)
            client.send(10276, integer(1, 1))
            self.take(client, 11754)
            self.take(client, 12914)
            self.take(client, 12432)
            return role

        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(scene, combat=combat, game_factory=factory, starting_stats=LAB_STARTING_STATS) as (web, game):
            with self.connect(game, self.ticket(web, TEST_KEY)[1]) as first:
                first_role = enter(first, "MeadowObserver")
                self.assertEqual(dict(scalar_fields(self.take(first, 10870)[1]))[1], actor_id)
                with self.connect(game, self.ticket(web, OTHER_KEY)[1]) as second:
                    self.assertEqual(enter(second, "MeadowVisitor"), actor_id)
                    self.assertEqual(self.take(first, 10528), {1: actor_id})
                    self.assertEqual(self.take(first, 12507)[4], actor_id)
                    self.assertEqual(self.take(second, 12507)[4], first_role)
                    first.send(12890, integer(1, skill_id) + integer(2, actor_id))
                    self.flush_commands(first)
                    self.flush_commands(second)
                    with closing(web.connect()) as database:
                        self.assertEqual(database.execute("SELECT COUNT(*) FROM global_shared_combat_spawns").fetchone()[0], 0)
                self.assertEqual(self.take(first, 10528), {1: actor_id})
                self.assertEqual(dict(scalar_fields(self.take(first, 10870)[1]))[1], actor_id)

    def test_shared_target_stays_alive_if_the_victory_award_cannot_commit(self):
        """Keep the shared target, award and cooldown in one transaction."""
        scene_id, actor_id, skill_id = 1201, 77021, 77022
        scene = Scene(scene_id, (0, 0, 0), npcs=(SceneNpc(actor_id, 77023, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill_id, "min_level": 1,
                         "damage": 5, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": scene_id, "server_id": actor_id, "hp": 5,
                         "experience": 2, "shared_respawn_ms": 60_000}],
        }
        factory = partial(GlobalGameServer, scene_players=True)
        serve = partial(self.serve, scene, combat=combat, game_factory=factory, starting_stats=LAB_STARTING_STATS)
        with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "MeadowWriteFailure")
            self.read_scene(client, role, class_id=scene_id)
            client.send(10276, integer(1, 1))
            self.take(client, 11754)
            self.take(client, 12914)
            self.take(client, 12432)
            self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[12], 5)
            self.flush_commands(client)
            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_shared_award BEFORE UPDATE OF experience ON global_role_stats
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            client.send(12890, integer(1, skill_id) + integer(2, actor_id))
            self.assertIsNone(client.receive_before_disconnect())
            self.assertEqual(game.role("local", role)["experience"], 0)
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_shared_combat_spawns").fetchone()[0], 0)
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_combat_cooldowns").fetchone()[0], 0)

    def test_practice_recovery_rejects_non_standalone_scene_settings(self):
        for settings in ({"instance": 2}, {"exit_to": 42}, {"environment_id": 7}, {"practice_recovery": 1}):
            with self.subTest(settings=settings), self.assertRaisesRegex(Exception, "standalone scene"):
                Scene(74201, (0, 0, 0), **({"practice_recovery": True} | settings))

    def test_opt_in_practice_defeat_and_recovery_persist_and_roll_back_together(self):
        skill, target, keepsake = 876502, 806502, 908602
        checkpoint, defeat_position = (0, 0, 0), (2, 0, 0)
        scene = Scene(74201, checkpoint, practice_recovery=True,
                      npcs=(SceneNpc(target, 206502, (3, 0, 0), 1, 2),))
        destination = Scene(74202, (7, 0, 0))
        combat = {
            "attacks": [{"profession": 1, "skill_id": 876602, "min_level": 1,
                         "damage": 1, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": scene.class_id, "server_id": target, "hp": 20,
                         "practice_counter_damage": 55}],
            "skill_bar": [{"profession": 1, "known_skills": [skill], "editable_slots": [1],
                           "attack_skills": {str(skill): {"damage": 3, "radius": 2.5,
                                                         "cooldown_ms": 1000, "mana_cost": 5}}}],
        }
        bag = {"slots": 2, "items": {str(keepsake): {"max_stack": 10, "bound": False}}}
        serve = partial(self.serve, scene, extra_scenes=(destination,), combat=combat, bag=bag,
                        starting_stats=LAB_STARTING_STATS, world_chat_cooldown=0)
        attack = integer(1, skill) + integer(2, target)
        recover = integer(1, 2)
        role = None

        def acknowledge(client, hp, mp, *, has_item):
            client.send(10276, integer(1, 1))
            for message in (10870, 11754, 12914, 11606):
                self.take(client, message)
            if has_item:
                self.take(client, 10408)
            attributes = self.take(client, 12432)
            self.assertEqual((attributes[2], attributes[3]), (hp, mp))

        @contextmanager
        def enter(web, game, xyz, hp, mp):
            nonlocal role
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                returning = role is not None
                if returning:
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                else:
                    role = self.create(client, "PracticeRecovery")
                config = {223: 1, 587: 0, 592: 0, 733: 0}
                self.assertEqual(self.read_scene(client, role, class_id=scene.class_id, config=config), xyz)
                if hp == 0:
                    client.send(12399, recover)
                    self.flush_commands(client)
                acknowledge(client, hp, mp, has_item=returning)
                yield client

        def saved(web):
            with closing(web.connect()) as database:
                stats = database.execute("""
                    SELECT r.scene_class, r.x, r.y, r.z, s.hp, s.mp, s.experience
                    FROM global_roles r JOIN global_role_stats s USING (character_id)
                    WHERE r.character_id = ?
                """, (role,)).fetchone()
                target_hp = database.execute("SELECT hp FROM global_combat_targets").fetchone()[0]
                ready_at = database.execute("SELECT ready_at FROM global_combat_cooldowns").fetchone()[0]
                items = [tuple(row) for row in database.execute(
                    "SELECT guid, item_id, quantity FROM global_bag WHERE character_id = ?", (role,),
                )]
            return tuple(stats), target_hp, ready_at, items

        with patch("global_game.time_ns", return_value=1_000_000_000) as clock:
            with serve() as (web, game), enter(web, game, checkpoint, 49, 61) as client:
                self.assertTrue(game.grant_item("local", role, keepsake, 2))
                item_fields = dict(scalar_fields(self.take(client, 10408)[3]))
                items = [(item_fields[2], keepsake, 2)]
                client.send(13032, position(defeat_position))
                self.flush_commands(client)
                client.send(12890, attack)
                self.take(client, 10639)
                self.assertEqual(self.take(client, 10672), {1: target, 2: 17})
                self.take(client, 10708)
                self.take(client, 10937)
                attributes = self.take(client, 12432)
                self.assertEqual((attributes[2], attributes[3]), (0, 56))
                defeated = ((scene.class_id, *defeat_position, 0, 56, 0), 17, 2000, items)
                self.assertEqual(saved(web), defeated)

                clock.return_value += 2_000_000_000
                client.send(13032, position((3, 0, 0)))
                self.assertEqual(self.take(client, 10049), {1: role, 2: 200, 3: 0, 4: 0})
                client.send(12890, attack)
                self.flush_commands(client)
                client.send(12356)
                view = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual((view[6], view[8]), (0, 56))
                client.send(10879, text(1, "Still here") + integer(2, 1))
                self.assertEqual(self.take(client, 12560)[1], b"Still here")
                self.assertFalse(game.transfer_role("local", role, destination.class_id))
                self.assertEqual(saved(web), defeated)

            with serve() as (web, game):
                with enter(web, game, defeat_position, 0, 56) as client:
                    for invalid in (integer(1, 5), recover + integer(2, 1)):
                        client.send(12399, invalid)
                        self.flush_commands(client)
                    with closing(web.connect()) as database, database:
                        database.execute("""
                            CREATE TRIGGER reject_recovery_position BEFORE UPDATE OF x ON global_roles
                            WHEN NEW.x = 0 BEGIN SELECT RAISE(IGNORE); END
                        """)
                    client.send(12399, recover)
                    self.assertIsNone(client.receive_before_disconnect())
                self.assertEqual(saved(web), defeated)
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER reject_recovery_position")
                    database.execute("CREATE TABLE practice_checkpoint_writes (x REAL)")
                    database.execute("""
                        CREATE TRIGGER count_checkpoint_writes AFTER UPDATE OF x ON global_roles
                        WHEN NEW.x = 0 BEGIN INSERT INTO practice_checkpoint_writes VALUES (NEW.x); END
                    """)
                with enter(web, game, defeat_position, 0, 56) as client:
                    client.send(12399, recover)
                    self.assertEqual(self.read_scene(client, role, class_id=scene.class_id, include_config=False),
                                     checkpoint)
                    acknowledge(client, 49, 61, has_item=True)
                    self.assertEqual(saved(web), ((scene.class_id, *checkpoint, 49, 61, 0), 17, 2000, items))
                    with closing(web.connect()) as database:
                        self.assertEqual(database.execute("SELECT COUNT(*) FROM practice_checkpoint_writes")
                                         .fetchone()[0], 1)
                    client.send(13032, position((1, 0, 0)))
                    self.flush_commands(client)
                    client.send(12399, recover)
                    self.flush_commands(client)
                    self.assertEqual(saved(web), ((scene.class_id, 1, 0, 0, 49, 61, 0), 17, 2000, items))
                with enter(web, game, (1, 0, 0), 49, 61) as client:
                    self.assertEqual(saved(web), ((scene.class_id, 1, 0, 0, 49, 61, 0), 17, 2000, items))
                    self.assertTrue(game.transfer_role("local", role, destination.class_id))
                    self.assertEqual(self.read_scene(client, role, class_id=destination.class_id, include_config=False),
                                     destination.spawn)

    def test_practice_target_counters_surviving_hits_and_allows_healing(self):
        """Check nonlethal practice and restore target HP and cooldown on reconnect."""
        target, skill = 8001, 77001
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(target, 2001, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill, "min_level": 1,
                         "damage": 3, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": scene.class_id, "server_id": target, "hp": 10,
                         "practice_counter_damage": 25}],
        }
        attack = integer(1, skill) + integer(2, target)
        serve = partial(self.serve, scene, combat=combat, bag=HEALING_BAG, starting_stats=LAB_STARTING_STATS)
        with patch("global_game.time_ns", return_value=1_000_000_000) as clock, serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "PracticeCounter")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                for message in (10870, 11754, 12914, 11606):
                    self.take(client, message)
                self.assertEqual(self.take(client, 12432)[2], 49)
                self.assertTrue(game.grant_item("local", role, 6000, 1))
                guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]

                for target_hp, role_hp in ((7, 24), (4, 1), (1, 24)):
                    client.send(12890, attack)
                    self.take(client, 10639)
                    self.assertEqual(self.take(client, 10672), {1: target, 2: target_hp})
                    self.take(client, 10708)
                    self.take(client, 10937)
                    self.assertEqual(self.take(client, 12432)[2], role_hp)
                    client.send(12890, attack)
                    self.flush_commands(client)
                    self.assertEqual(game.role("local", role)["hp"], role_hp)
                    if role_hp == 1:
                        client.send(12399, integer(1, 2))
                        self.flush_commands(client)
                        self.assertEqual(game.role("local", role)["hp"], 1)
                        client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                        self.take(client, 10408)
                        self.assertEqual(self.take(client, 12432)[2], 49)
                        self.take(client, 10241)
                    clock.return_value += 1_000_000_000

            clock.return_value -= 1_000_000
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                actor = dict(scalar_fields(self.take(client, 10870)[1]))
                self.assertEqual((actor[1], actor[12], actor[15]), (target, 1, 10))
                for message in (11754, 12914, 11606, 10241):
                    self.take(client, message)
                self.assertEqual(self.take(client, 12432)[2], 24)

                client.send(12890, attack)
                self.flush_commands(client)
                clock.return_value += 1_000_000
                client.send(12890, attack)
                self.take(client, 10639)
                self.assertEqual(self.take(client, 10672), {1: target, 2: 0})
                for message in (10708, 10937, 10716, 10528):
                    self.take(client, message)
                self.flush_commands(client)
                self.assertEqual(game.role("local", role)["hp"], 24)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                for message in (11754, 12914, 11606):
                    self.take(client, message)
                self.assertEqual(self.take(client, 12432)[2], 24)
                client.send(12890, attack)
                self.flush_commands(client)

    def test_combat_defeat_rolls_back_if_target_health_write_is_skipped(self):
        target, skill = 10001, 42100
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(target, 1007, (0, 0, 1), 28, 3),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill, "min_level": 1,
                         "damage": 5, "radius": 4, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 11, "server_id": target, "hp": 10, "experience": 7}],
        }
        serve = partial(self.serve, scene, combat=combat, starting_stats=LAB_STARTING_STATS)
        attack = integer(1, skill) + integer(2, target)

        def acknowledge(client, hp):
            client.send(10276, integer(1, 1))
            actor = dict(scalar_fields(self.take(client, 10870)[1]))
            self.assertEqual((actor[1], actor[12]), (target, hp))
            self.take(client, 11754)
            self.take(client, 12914)
            self.assertEqual(self.take(client, 12432)[9], 0)

        def hit(client, hp):
            client.send(12890, attack)
            self.assertEqual(self.take(client, 10639)[1], skill)
            self.assertEqual(self.take(client, 10672), {1: target, 2: hp})
            self.take(client, 10708)
            self.take(client, 10937)

        def saved(web, role):
            with closing(web.connect()) as database:
                return tuple(database.execute("""
                    SELECT target.hp, stats.experience, cooldown.ready_at
                    FROM global_role_stats AS stats
                    JOIN global_combat_targets AS target USING (character_id)
                    JOIN global_combat_cooldowns AS cooldown USING (character_id)
                    WHERE stats.character_id = ? AND target.server_id = ?
                """, (role, target)).fetchone())

        with patch("global_game.time_ns", return_value=10**9) as clock:
            with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "CombatWriteRetry")
                self.read_scene(client, role)
                acknowledge(client, 10)
                hit(client, 5)
                before = saved(web, role)
                self.assertEqual(before, (5, 0, 2000))
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER skip_lethal_hit BEFORE UPDATE OF hp ON global_combat_targets
                        WHEN NEW.hp = 0 BEGIN SELECT RAISE(IGNORE); END
                    """)
                clock.return_value += 10**9
                client.send(12890, attack)
                reply = client.receive_before_disconnect()
                self.assertEqual((reply[0] if reply is not None else None, saved(web, role)), (None, before))
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER skip_lethal_hit")

            with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role)
                acknowledge(client, 5)
                hit(client, 0)
                self.assertEqual(self.take(client, 10716), {1: target, 6: 1})
                self.assertEqual(self.take(client, 10528), {1: target})
                self.assertEqual(self.take(client, 12432)[9], 7)
                self.assertEqual(self.take(client, 11468), {1: 7})
                clock.return_value += 10**9
                client.send(12890, attack)
                self.flush_commands(client)
                self.assertEqual(saved(web, role), (0, 7, 3000))

    def test_ordinary_combat_target_awards_experience_once_on_defeat(self):
        target = 2006667
        scene = Scene(592, (91.0257, 298.32, 94.8783), npcs=(
            SceneNpc(target, 22964, (83.843, 298.64, 91.46), 1, 2),
        ))
        combat = {
            "attacks": [{"profession": 9, "skill_id": 95101, "followup_skill_ids": [95201, 95301],
                         "min_level": 1, "damage": 27, "radius": 8, "cooldown_ms": 567}],
            "targets": [{"scene_class": 592, "server_id": target, "hp": 80, "experience": 7}],
        }
        now = [1_000_000_000]
        with patch("global_game.time_ns", side_effect=lambda: now[0]), self.serve(
            scene, combat=combat, progression=EARLY_CONQUEST_PROGRESSION,
            starting_stats=EARLY_CONQUEST_STARTING_STATS,
        ) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TellusCombat", profession=9)
                self.read_scene(client, role, class_id=scene.class_id)
                self.assertTrue(game.grant_experience("local", role, 39))
                client.send(10276, integer(1, 1))
                actor = dict(scalar_fields(self.take(client, 10870)[1]))
                self.assertEqual((actor[1], actor[2], actor[12], actor[15]), (target, 22964, 80, 80))
                self.assertEqual(self.take(client, 11754)[1], 95101)
                self.assertEqual(self.take(client, 12914, repeated=True), [(1, 95101)])
                self.assertEqual(self.take(client, 12432)[9], 39)

                for skill, hp, damage in ((95101, 53, 27), (95201, 26, 27), (95301, 0, 26)):
                    attack = integer(1, skill) + integer(2, target)
                    client.send(12890, attack)
                    self.assertEqual(self.take(client, 10639)[1], skill)
                    self.assertEqual(self.take(client, 10672), {1: target, 2: hp})
                    self.assertEqual(self.take(client, 10708), {1: target, 2: 7, 3: damage})
                    self.assertEqual(self.take(client, 10937), {1: role, 2: 2, 3: skill})
                    if hp:
                        self.flush_commands(client)
                    now[0] += 567_000_000

                self.assertEqual(self.take(client, 10716), {1: target, 6: 1})
                self.assertEqual(self.take(client, 10528), {1: target})
                self.assertEqual(self.take(client, 12432)[9], 5)
                self.assertEqual(self.take(client, 10716), {1: role, 20: 2})
                self.assertEqual(self.take(client, 11468), {1: 7})
                client.send(12890, attack)
                self.flush_commands(client)
                self.assertEqual(game.role("local", role)["experience"], 5)

            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003)[9], 2)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=2, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 11754)
                self.take(client, 12914)
                self.assertEqual(self.take(client, 12432)[9], 5)
                client.send(12890, attack)
                self.flush_commands(client)

    def test_combat_quest_counts_defeats_and_restores_before_and_after_turn_in(self):
        guide = {"data_id": 5657, "position": [0, 0, 0], "radius": 2}
        scene = Scene(11, (0, 0, 0), npcs=(
            SceneNpc(2001309, 5657, (0, 0, 0), 10, 1),
            SceneNpc(2001310, 6191, (10, 0, 0), 1, 2),
            SceneNpc(2001539, 6191, (15, 0, 0), 1, 2),
        ))
        quest = [
            {"scene_class": 11, "mission_id": mission_id, "npc": guide,
             "experience": experience, "silver": silver,
             "action": {"position": [1, 0, 0], "radius": 0.3}}
            for mission_id, experience, silver in [(105, 16, 29), (254, 27, 47)]
        ] + [{"scene_class": 11, "mission_id": 321, "npc": guide, "experience": 73, "silver": 117,
              "action": {"loot": {"npc_data_id": 6191, "count": 4, "per_defeat": 2}}}]
        combat = {
            "attacks": [{"profession": 4, "skill_id": 42001, "followup_skill_ids": [42101, 42201],
                         "min_level": 1, "damage": 5, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 11, "server_id": obj_id, "hp": hp, "requires_mission": 321}
                        for obj_id, hp in [(2001310, 10), (2001539, 6)]],
        }
        con = partial(self.serve, scene, quest=quest, combat=combat,
                      starting_stats={"4:0": LAB_STARTING_STATS["1:0"]})
        now = [1_000_000_000]

        def attack_body(target, skill=42001):
            return integer(1, skill) + integer(2, target) + position((8.5, 0, 0, 0, 1, 0, 0, 10, 0, 0), start=3)

        def enter(client, targets, xp, silver):
            client.send(10276, integer(1, 1))
            self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[1], 2001309)
            for obj_id, hp, maximum in targets:
                actor = dict(scalar_fields(self.take(client, 10870)[1]))
                self.assertEqual((actor[1], actor[2], actor.get(12), actor.get(15)), (obj_id, 6191, hp, maximum))
            self.assertEqual(self.take(client, 11754), {1: 42001, 2: 0, 7: 1, 8: 0, 11: 1, 12: 1, 13: 1})
            self.assertEqual(self.take(client, 12914, repeated=True), [(1, 42001)])
            self.assertEqual(self.take(client, 12432)[10], silver)
            self.assertEqual(self.take(client, 12432)[9], xp)
            return self.take(client, 11306, repeated=True)

        def select(client, role):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role)

        def turn_in(client, mission_id, xp, experience, silver):
            client.send(12895, integer(1, mission_id))
            self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
            self.assertEqual(self.take(client, 12432)[9], xp)
            self.assertEqual(self.take(client, 11468), {1: experience})
            self.assertEqual(self.take(client, 12432)[10], silver)

        def hit(client, obj_id, hp, damage, *, skill=42001):
            client.send(12890, attack_body(obj_id, skill))
            reply = self.take(client, 10639)
            self.assertEqual((reply[1], reply[2], reply[3], reply[10]), (skill, role, obj_id, 0))
            self.assertEqual(self.take(client, 10672), {1: obj_id, 2: hp})
            self.assertEqual(self.take(client, 10708), {1: obj_id, 2: 7, 3: damage})
            self.assertEqual(self.take(client, 10937), {1: role, 2: 2, 3: skill})
            if not hp:
                self.assertEqual(self.take(client, 10716), {1: obj_id, 6: 1})
                self.assertEqual(self.take(client, 10528), {1: obj_id})

        with patch("global_game.time_ns", side_effect=lambda: now[0]), con() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LabCombat", profession=4)
                self.read_scene(client, role)
                client.send(12890, attack_body(2001310))
                self.flush_commands(client)
                enter(client, [(2001310, 10, 10), (2001539, 6, 6)], 0, 0)
                client.send(11257, integer(1, 321))
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(13032, position((8.5, 0, 0)))
                client.send(12890, attack_body(2001310))
                self.flush_commands(client)
                client.send(13032, position(scene.spawn))
                for mission_id, xp, experience, silver in [(105, 16, 16, 29), (254, 43, 27, 76)]:
                    client.send(11257, integer(1, mission_id))
                    self.assertEqual(self.take(client, 10482)[2], 1)
                    client.send(13032, position((1, 0, 0)))
                    self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 2})
                    turn_in(client, mission_id, xp, experience, silver)
                    client.send(13032, position(scene.spawn))
                client.send(11257, integer(1, 321))
                self.assert_mission_entry(self.take(client, 10482)[1], 321, 1)
                client.send(12890, attack_body(2001310))
                client.send(12040, integer(1, 321) + integer(2, 0) + integer(3, 2))
                client.send(12895, integer(1, 321))
                self.assertEqual(self.take(client, 12550), {1: 321, 2: 0})
                client.send(13032, position((8.5, 0, 0)))
                client.send(12890, attack_body(2001309))
                client.send(12890, attack_body(2001310, 999))
                client.send(12890, attack_body(2001310) + integer(2, 2001310))
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    database.execute("UPDATE global_role_stats SET hp = 0 WHERE character_id = ?", (role,))
                client.send(12890, attack_body(2001310))
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    database.execute("UPDATE global_role_stats SET hp = 49 WHERE character_id = ?", (role,))

                hit_sequence = client.sequence
                hit(client, 2001310, 5, 5)
                client.send(12890, attack_body(2001310, 42101))
                self.flush_commands(client)
                now[0] += 1_000_000_000
                next_sequence = client.sequence
                client.sequence = hit_sequence
                client.send(12890, attack_body(2001310))
                client.sequence = next_sequence
                self.flush_commands(client)
                hit(client, 2001310, 0, 5, skill=42101)
                self.assertEqual(self.take(client, 11525), {1: 321, 2: 0, 3: 0, 4: 2})
                now[0] += 1_000_000_000
                client.send(12890, attack_body(2001310))
                self.flush_commands(client)
                client.send(13032, position((14, 0, 0)))
                hit(client, 2001539, 1, 5)
            with closing(web.connect()) as database:
                database.execute("UPDATE global_roles SET scene_class = NULL WHERE character_id = ?", (role,))

        with patch("global_game.time_ns", side_effect=lambda: now[0]), con() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                select(client, role)
                snapshot = enter(client, [(2001539, 1, 6)], 43, 76)
                self.assert_mission_entry(dict(snapshot[:1])[1], 321, 1, count=2)
                client.send(12890, attack_body(2001539))
                self.flush_commands(client)
                now[0] += 1_000_000_000
                hit(client, 2001539, 0, 1)
                self.assertEqual(self.take(client, 11525), {1: 321, 2: 0, 3: 0, 4: 4})
                self.assertEqual(self.take(client, 11827), {1: 321, 2: 0, 3: 2})
                client.send(12895, integer(1, 321))
                self.assertEqual(self.take(client, 12550), {1: 321, 2: 0})
                client.send(13032, position(scene.spawn))
                turn_in(client, 321, 116, 73, 193)
                client.send(12895, integer(1, 321))
                self.assertEqual(self.take(client, 12550), {1: 321, 2: 0})

        with con() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                select(client, role)
                snapshot = enter(client, [], 116, 193)
                self.assertEqual({tag for tag, _ in snapshot}, {2})
                for mission_id in (105, 254, 321):
                    word, bit = divmod(mission_id, 32)
                    self.assertTrue(snapshot[word][1] & (1 << bit))

    def test_native_mission_requires_configured_turn_in_npc_in_its_scene(self):
        giver = Scene(41, (0.0, 0.0, 0.0))
        receiver = Scene(42, (3.0, 0.0, 0.0))
        quest = dict(LAB_QUEST, turn_in_npc={
            "scene_class": receiver.class_id, "data_id": 603, "position": list(receiver.spawn), "radius": 1,
        })
        mission = integer(1, quest["mission_id"])
        with self.serve(giver, extra_scenes=(receiver,), quest=quest,
                        starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TwoQuestNpcs")
                self.read_scene(client, role, class_id=giver.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.take(client, 11306)
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482)[2], 1)

                client.send(13032, position(receiver.spawn))
                self.assertEqual(self.take(client, 11827), {1: quest["mission_id"], 2: 0, 3: 2})
                for rejected in (receiver.spawn, giver.spawn):
                    client.send(13032, position(rejected))
                    client.send(12895, mission)
                    self.assertEqual(self.take(client, 12550), {1: quest["mission_id"], 2: 0})
                self.assertEqual(game.role("local", role)["experience"], 0)

                self.assertTrue(game.transfer_role("local", role, receiver.class_id))
                self.read_scene(client, role, class_id=receiver.class_id, include_config=False)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: quest["mission_id"], 2: 0})
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: quest["mission_id"], 2: 1})
                self.assertEqual(self.take(client, 12432)[9], quest["experience"])
                self.assertEqual(self.take(client, 11468), {1: quest["experience"]})
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: quest["mission_id"], 2: 0})

    def test_new_role_levels_up_with_experience_from_its_first_quest(self):
        scene = Scene(41, (0.0, 0.0, 0.0))
        mission = integer(1, LAB_QUEST["mission_id"])
        rules = {"1": {"exp_required": LAB_QUEST["experience"], "stat_increases": {"max_hp": 11, "strength": 2}}}
        options = dict(quest=LAB_QUEST, progression=rules, starting_stats=LAB_STARTING_STATS)
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "NewCourier")
                self.assertEqual(self.read_scene(client, role, class_id=scene.class_id), scene.spawn)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432), {1: role, 2: 49, 3: 61, 5: 49, 6: 61, 9: 0})
                self.take(client, 11306)
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482)[2], 1)
                client.send(13032, position((3.0, 0.0, 0.0)))
                self.assertEqual(self.take(client, 11827)[3], 2)
                client.send(13032, position(scene.spawn))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 701, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 7)
                self.assertEqual(self.take(client, 11468), {1: 7})
                client.send(10381, integer(1, 0))
                self.assertEqual(self.take(client, 10716), {1: role, 20: 2})
                self.assertEqual(self.take(client, 12432), {1: role, 2: 49, 3: 61, 5: 60, 6: 61, 9: 0})
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 701, 2: 0})

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.take(client, 10003)[9], 2)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=2, class_id=scene.class_id)
                client.send(12356)
                view = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual(tuple(view[tag] for tag in (3, 7, 12, 13)), (2, 60, 0, 9))

    def test_manual_level_gate_matches_client_fields_and_enforces_mission_and_time(self):
        mission = integer(1, LAB_QUEST["mission_id"])
        scene = Scene(41, (0, 0, 0))
        rules = {"1": {"exp_required": 41, "stat_increases": {"max_hp": 11, "strength": 2}}}
        gate = {"max_auto_level": 1, "server_level": 2, "season_prepare_start_level": 2,
                "unlock_time": 100, "required_mission": LAB_QUEST["mission_id"]}
        with self.serve(scene, quest=LAB_QUEST, progression=rules,
                        starting_stats=LAB_STARTING_STATS, level_gate=gate) as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ManualPromotion")
                self.read_scene(client, role, class_id=scene.class_id, config={587: 0, 2084: 2})
                client.send(10276, integer(1, 1))
                initial = self.take(client, 12432)
                self.assertEqual((initial[8], initial[79]), (1, 2))
                self.take(client, 11306)
                client.send(12356)
                view = dict(scalar_fields(self.take(client, 10333)[1]))
                gate_tags = (35, 37, 112, 116, 117, 118)
                gate_values = tuple(view[tag] for tag in gate_tags)
                self.assertEqual(gate_values, (2, 2, 1, 100, LAB_QUEST["mission_id"], 0))
                path = f"/characters/{role}/client-properties"
                status, preview = request(web.server_port, "GET", path, token)
                self.assertEqual(status, 200)
                fields = preview["messages"]["10333"]["fields"]
                self.assertEqual(tuple(fields[str(tag)]["value"] for tag in gate_tags), gate_values)

                self.assertTrue(game.grant_experience("local", role, 43))
                self.assertEqual(self.take(client, 12432)[9], 43)
                self.take(client, 11468)
                client.send(10381, integer(1, 0))
                self.flush_commands(client)

                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482)[2], 1)
                client.send(13032, position((3, 0, 0)))
                self.assertEqual(self.take(client, 11827)[3], 2)
                client.send(13032, position(scene.spawn))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550)[2], 1)
                self.assertEqual(self.take(client, 12432)[9], 50)
                self.take(client, 11468)
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[118], 1)
                status, preview = request(web.server_port, "GET", path, token)
                self.assertEqual(status, 200)
                self.assertEqual(preview["messages"]["10333"]["fields"]["118"]["value"], 1)

                with patch("global_game.time", return_value=99):
                    client.send(10381, integer(1, 0))
                    self.flush_commands(client)
                client.send(10381, integer(1, 0))
                self.assertEqual(self.take(client, 10716), {1: role, 20: 2})
                updated = self.take(client, 12432)
                self.assertEqual((updated[5], updated[8], updated[9]), (60, 1, 9))
                updated_view = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual(tuple(updated_view[tag] for tag in (3, 7, 12, 13)), (2, 60, 9, 9))
                client.send(10381, integer(1, 0))
                self.flush_commands(client)

        with self.serve(scene, quest=LAB_QUEST, progression=rules,
                        starting_stats=LAB_STARTING_STATS, level_gate=gate) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=2, class_id=scene.class_id, config={587: 0, 2084: 2})
                client.send(12356)
                restored = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual(tuple(restored[tag] for tag in (3, 7, 12, 13, 118)), (2, 60, 9, 9, 1))

    def test_native_mission_chain_requires_previous_turn_in_and_restores_progress(self):
        scene = Scene(41, (0.0, 0.0, 0.0))
        first = dict(LAB_QUEST, mission_id=105, experience=16)
        second = dict(LAB_QUEST, mission_id=254, experience=27,
                      action={"position": [-3, 0, 0], "radius": 0.5})
        first_request, second_request = integer(1, 105), integer(1, 254)
        rules = {"1": {"exp_required": 41, "stat_increases": {"strength": 2}}}
        options = dict(quest=[first, second], progression=rules, starting_stats=LAB_STARTING_STATS)
        done_flags = [0] * 256
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuestChain")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[9], 0)
                self.assertEqual(self.take(client, 11306, repeated=True), [(2, 0)] * 256)
                client.send(11257, second_request)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(11257, first_request)
                self.assert_mission_entry(self.take(client, 10482)[1], 105, 1)
                client.send(13032, position((3.0, 0.0, 0.0)))
                self.assertEqual(self.take(client, 11827), {1: 105, 2: 0, 3: 2})
                client.send(13032, position(scene.spawn))
                client.send(11257, second_request)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(12895, first_request)
                self.assertEqual(self.take(client, 12550), {1: 105, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 16)
                self.assertEqual(self.take(client, 11468), {1: 16})
                client.send(11257, second_request)
                self.assert_mission_entry(self.take(client, 10482)[1], 254, 1)

        done_flags[3] = 1 << 9
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[9], 16)
                snapshot = self.take(client, 11306, repeated=True)
                self.assertEqual(snapshot[0][0], 1)
                self.assert_mission_entry(snapshot[0][1], 254, 1)
                self.assertEqual(snapshot[1:], [(2, flag) for flag in done_flags])
                client.send(12895, second_request)
                self.assertEqual(self.take(client, 12550), {1: 254, 2: 0})
                client.send(13032, position((-3.0, 0.0, 0.0)))
                self.assertEqual(self.take(client, 11827), {1: 254, 2: 0, 3: 2})
                client.send(13032, position(scene.spawn))
                client.send(12895, second_request)
                self.assertEqual(self.take(client, 12550), {1: 254, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 43)
                self.assertEqual(self.take(client, 11468), {1: 27})
                client.send(12895, second_request)
                self.assertEqual(self.take(client, 12550), {1: 254, 2: 0})
                client.send(10381, integer(1, 0))
                self.assertEqual(self.take(client, 10716), {1: role, 20: 2})
                self.assertEqual(self.take(client, 12432)[9], 2)

        done_flags[7] = 1 << 30
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=2, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[9], 2)
                self.assertEqual(self.take(client, 11306, repeated=True), [(2, flag) for flag in done_flags])
                client.send(12356)
                view = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual(tuple(view[tag] for tag in (3, 12, 13)), (2, 2, 9))

    def test_native_mission_abandon_respects_profile_and_restores_other_active_missions(self):
        """Keep unrelated missions active after cancelling a permitted quest."""
        done_flags = bytes.fromhex("10 00") * 256
        scene = Scene(41, (0.0, 0.0, 0.0))
        primary = dict(LAB_QUEST, mission_id=105, can_abandon=True)
        side = dict(LAB_QUEST, mission_id=2447, prerequisite_id=None, can_abandon=True,
                    action={"position": [-3, 0, 0], "radius": 0.5}, silver=4)
        protected = dict(LAB_QUEST, mission_id=110, prerequisite_id=None)
        quests = [primary, side, protected]
        with self.serve(scene, quest=quests, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuestAbandon")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[10], 0)
                self.assertEqual(self.take(client, 12432)[9], 0)
                self.assertEqual(self.take_body(client, 11306), done_flags)
                for mission_id in (105, 2447, 110):
                    client.send(11257, integer(1, mission_id))
                    self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)
                for malformed in ("", "08 8f", "0a 02 8f 13", "08 8f 13 08 8f 13", "08 8f 13 18 00"):
                    with self.subTest(malformed=malformed):
                        client.send(12918, bytes.fromhex(malformed))
                        self.flush_commands(client)
                for command, response in (
                    ("protected", "protected"),
                    ("permitted", "abandoned"),
                    ("permitted", "already_abandoned"),
                ):
                    client.send(12918, protocol_body(12918, command))
                    self.assertEqual(self.take_body(client, 11347), protocol_body(11347, response))

        with self.serve(scene, quest=quests, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[10], 0)
                self.assertEqual(self.take(client, 12432)[9], 0)
                snapshot_body = self.take_body(client, 11306)
                self.assertEqual(snapshot_body, protocol_body(11306, "restored_active"))
                snapshot = list(scalar_fields(snapshot_body))
                self.assertEqual([field for field, _ in snapshot[:2]], [1, 1])
                for (_, entry), mission_id in zip(snapshot[:2], (105, 110), strict=True):
                    self.assert_mission_entry(entry, mission_id, 1)
                self.assertEqual(snapshot[2:], [(2, 0)] * 256)
                client.send(11257, integer(1, 2447))
                self.assert_mission_entry(self.take(client, 10482)[1], 2447, 1)
                client.send(13032, position((-3.0, 0.0, 0.0)))
                self.assertEqual(self.take(client, 11827), {1: 2447, 2: 0, 3: 2})
                client.send(13032, position(scene.spawn))
                client.send(12895, integer(1, 2447))
                self.assertEqual(self.take(client, 12550), {1: 2447, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 7)
                self.assertEqual(self.take(client, 11468), {1: 7})
                self.assertEqual(self.take(client, 12432)[10], 4)
                client.send(12918, integer(1, 2447))
                self.assertEqual(self.take(client, 11347), {1: 2447, 2: 0})

            self.assertEqual(game.role("local", role)["experience"], 7)
            with closing(web.connect()) as database:
                self.assertEqual(dict(database.execute(
                    "SELECT mission_id, stage FROM global_missions WHERE character_id = ?", (role,)
                )), {105: 1, 110: 1, 2447: 3})
                self.assertEqual(database.execute(
                    "SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0", (role,)
                ).fetchone()[0], 4)

    def test_timed_mission_reconciles_deadline_during_tick_turn_in_and_reentry(self):
        aya_position = (91.5, 298.209991, 92.830002)
        scene = Scene(592, aya_position)
        quest = {
            "scene_class": 592, "mission_id": 5603,
            "npc": {"data_id": 22502, "position": list(aya_position), "radius": 2},
            "action": {"countdown_seconds": 5}, "experience": 43, "silver": 69,
        }
        mission = integer(1, 5603)
        serve = partial(self.serve, scene, quest=quest, starting_stats=LAB_STARTING_STATS)

        def acknowledge(client, role):
            self.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
            self.assertEqual(self.take(client, 12432)[9], 0)

        for trigger in ("tick", "turn-in", "reentry"):
            with self.subTest(trigger=trigger):
                self.database = self.directory / f"timer-{trigger}.sqlite3"
                clock = Mock(return_value=1000)
                with serve() as (web, game):
                    web.clock = clock
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, "TimedMission")
                        acknowledge(client, role)
                        self.assertNotIn(1, self.take(client, 11306))
                        client.send(11257, mission)
                        self.assert_mission_entry(self.take(client, 10482)[1], 5603, 1)
                        self.assertEqual(self.take(client, 11827), {1: 5603, 2: 0, 3: 1})
                        self.assertEqual(self.take(client, 11525), {1: 5603, 2: 0, 3: 0, 4: 5})
                        clock.return_value = 1002
                        client.send(12895, mission)
                        self.assertEqual(self.take(client, 12550), {1: 5603, 2: 0})

                if trigger == "reentry":
                    clock.return_value = 1006
                with serve() as (web, game):
                    web.clock = clock
                    if trigger == "reentry":
                        with closing(web.connect()) as database:
                            database.execute("""
                                CREATE TRIGGER skip_timer_completion BEFORE UPDATE OF stage ON global_missions
                                BEGIN SELECT RAISE(IGNORE); END
                            """)
                        with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                            self.take(client, 10003)
                            client.send(11271, integer(1, role))
                            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                            acknowledge(client, role)
                            packet = client.receive()
                            remaining = None
                            if packet is not None:
                                self.assertEqual(packet[0], 11306)
                                self.assert_mission_entry(dict(scalar_fields(packet[1]))[1], 5603, 1)
                                remaining = self.take(client, 11525)[4]
                                if remaining >= 2**63:
                                    remaining -= 2**64
                            self.assertEqual((packet is None, remaining), (True, None))
                        with closing(web.connect()) as database:
                            saved = database.execute("""
                                SELECT stage, timer_deadline FROM global_missions
                                WHERE character_id = ? AND mission_id = 5603
                            """, (role,)).fetchone()
                            self.assertEqual(tuple(saved), (1, 1005))
                            database.execute("DROP TRIGGER skip_timer_completion")
                    _, ticket = self.ticket(web, TEST_KEY)
                    tick = patch.object(game, "service_actions") if trigger == "turn-in" else nullcontext()
                    with tick, self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                        acknowledge(client, role)
                        entry = self.take(client, 11306)[1]
                        self.assert_mission_entry(entry, 5603, 2 if trigger == "reentry" else 1)
                        if trigger != "reentry":
                            self.assertEqual(self.take(client, 11525), {1: 5603, 2: 0, 3: 0, 4: 3})
                            clock.return_value = 1005
                        if trigger == "turn-in":
                            client.send(12895, mission)
                        self.assertEqual(self.take(client, 11525), {1: 5603, 2: 0, 3: 0, 4: 0})
                        self.assertEqual(self.take(client, 11827), {1: 5603, 2: 0, 3: 2})
                        if trigger != "turn-in":
                            client.send(12895, mission)
                        self.assertEqual(self.take(client, 12550), {1: 5603, 2: 1})
                        self.assertEqual(self.take(client, 12432)[9], 43)
                        self.assertEqual(self.take(client, 11468), {1: 43})
                        self.assertEqual(self.take(client, 12432), {1: role, 10: 69})
                        client.send(12895, mission)
                        self.assertEqual(self.take(client, 12550), {1: 5603, 2: 0})
                        self.flush_commands(client)

    def test_failed_mission_timer_tick_leaves_game_listener_running(self):
        """Close the affected role's session while keeping the listener available."""
        scene = Scene(592, (91.5, 298.209991, 92.830002))
        quest = {
            "scene_class": 592, "mission_id": 5603,
            "npc": {"data_id": 22502, "position": list(scene.spawn), "radius": 2},
            "action": {"countdown_seconds": 5}, "experience": 43, "silver": 69,
        }
        mission = integer(1, 5603)
        clock = Mock(return_value=1000)

        def enter(client, role):
            """Load the selected role and read its first mission list."""
            self.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
            self.assertEqual(self.take(client, 12432)[9], 0)
            return self.take(client, 11306)

        with self.serve(scene, quest=quest, starting_stats=LAB_STARTING_STATS) as (web, game):
            web.clock = clock
            game.next_heartbeat = float("inf")
            with self.connect(game, self.ticket(web, OTHER_KEY)[1]) as observer:
                self.take(observer, 10003)
                self.assertNotIn(1, enter(observer, self.create(observer, "WatchingClock")))
                with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, "FailedClock")
                    self.assertNotIn(1, enter(client, role))
                    client.send(11257, mission)
                    self.assert_mission_entry(self.take(client, 10482)[1], 5603, 1)
                    self.assertEqual(self.take(client, 11827), {1: 5603, 2: 0, 3: 1})
                    self.assertEqual(self.take(client, 11525), {1: 5603, 2: 0, 3: 0, 4: 5})
                    with closing(web.connect()) as database:
                        database.execute(f"""
                            CREATE TRIGGER skip_timer_tick BEFORE UPDATE OF stage ON global_missions
                            WHEN OLD.character_id = {role}
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    clock.return_value = 1006
                    self.assertIsNone(client.receive())
                self.flush_commands(observer)
                with closing(web.connect()) as database:
                    row = database.execute("""
                        SELECT stage, timer_deadline FROM global_missions WHERE character_id = ? AND mission_id = 5603
                    """, (role,)).fetchone()
                    self.assertEqual(tuple(row), (1, 1005))
                    database.execute("DROP TRIGGER skip_timer_tick")

                with self.connect(game, self.ticket(web, TEST_KEY)[1]) as retry:
                    self.take(retry, 10003)
                    retry.send(11271, integer(1, role))
                    self.assertEqual(self.take(retry, 12354), {1: 0, 2: role})
                    self.assert_mission_entry(enter(retry, role)[1], 5603, 2)
                    self.assertEqual(self.take(retry, 11525), {1: 5603, 2: 0, 3: 0, 4: 0})
                    self.assertEqual(self.take(retry, 11827), {1: 5603, 2: 0, 3: 2})
                    retry.send(12895, mission)
                    self.assertEqual(self.take(retry, 12550), {1: 5603, 2: 1})
                    self.assertEqual(self.take(retry, 12432)[9], 43)
                    self.assertEqual(self.take(retry, 11468), {1: 43})
                    self.assertEqual(self.take(retry, 12432), {1: role, 10: 69})
                self.flush_commands(observer)

    def test_role_creation_starts_authored_mission_once_before_scene_assignment(self):
        scene = Scene(41, (0.0, 0.0, 0.0))
        starter = dict(LAB_QUEST, mission_id=110, npc=None, turn_in_npc=LAB_QUEST["npc"],
                       start_professions=[9], action={"position": [3, 0, 0], "radius": 1})
        options = dict(quest=starter, starting_stats={"9:0": LAB_STARTING_STATS["1:0"]})
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "StartingMission", profession=9)
                self.assert_mission_entry(self.take(client, 10482)[1], 110, 1)
                self.assertEqual(self.take(client, 11827), {1: 110, 2: 0, 3: 1})
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.assert_mission_entry(self.take(client, 11306)[1], 110, 1)
                client.send(11257, integer(1, 110))
                self.assertEqual(self.take(client, 10482), {2: 0})

            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                other = self.create(client, "NotTheStartingProfession")
                self.read_scene(client, other, class_id=scene.class_id)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.assert_mission_entry(self.take(client, 11306)[1], 110, 1)
            with closing(web.connect()) as database:
                self.assertEqual([tuple(row) for row in database.execute(
                    "SELECT character_id, mission_id, stage FROM global_missions"
                )], [(role, 110, 1)])

    def test_authored_blademaster_starter_rewards_and_unlocks_next_mission(self):
        """Verify the archived 105-to-254 authoring, rewards, and restart behavior.

        The synthetic position completes mission 105; its real client-side completion
        action is not established by the archived trace.
        """
        scene = Scene(11, (0.0, 0.0, 0.0), npcs=(SceneNpc(2001309, 5657, (0, 0, 0), 10, 1),))
        guide = {"data_id": 5657, "position": [0, 0, 0], "radius": 2}
        first = dict(LAB_QUEST, scene_class=11, mission_id=105, npc=None, turn_in_npc=guide,
                     start_professions=[4], experience=16, silver=29,
                     action={"position": [1, 0, 0], "radius": 0.3})
        second = dict(LAB_QUEST, scene_class=11, mission_id=254, npc=guide, prerequisite_id=105,
                      experience=27, silver=47)
        options = dict(quest=[first, second], starting_stats={"4:0": LAB_STARTING_STATS["1:0"]})
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "Blademaster105", profession=4)
                self.assert_mission_entry(self.take(client, 10482)[1], 105, 1)
                self.assertEqual(self.take(client, 11827), {1: 105, 2: 0, 3: 1})
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 12432)
                self.take(client, 12432)
                snapshot = self.take(client, 11306, repeated=True)
                self.assert_mission_entry(dict(snapshot)[1], 105, 1)
                client.send(13032, position((1, 0, 0)))
                self.assertEqual(self.take(client, 11827), {1: 105, 2: 0, 3: 2})
                client.send(12895, integer(1, 105))
                self.assertEqual(self.take(client, 12550), {1: 105, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 16)
                self.assertEqual(self.take(client, 11468), {1: 16})
                self.assertEqual(self.take(client, 12432)[10], 29)
                client.send(11257, integer(1, 254))
                self.assert_mission_entry(self.take(client, 10482)[1], 254, 1)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                attributes = self.take(client, 12432) | self.take(client, 12432)
                self.assertEqual((attributes[9], attributes[10]), (16, 29))
                snapshot = self.take(client, 11306, repeated=True)
                self.assert_mission_entry(dict(snapshot)[1], 254, 1)
                client.send(12895, integer(1, 105))
                self.assertEqual(self.take(client, 12550), {1: 105, 2: 0})
                with closing(web.connect()) as database:
                    self.assertEqual([tuple(row) for row in database.execute(
                        "SELECT mission_id, stage FROM global_missions WHERE character_id = ? ORDER BY mission_id",
                        (role,),
                    )], [(105, 3), (254, 1)])

    def test_mission_turn_in_commits_reward_and_automatic_follow_up_together(self):
        scene = Scene(41, (0.0, 0.0, 0.0))
        first = dict(LAB_QUEST, mission_id=916, auto_accept_next=257, experience=28, silver=40,
                     skill_soul=20,
                     items=[{"item_id": 20136, "quantity": 1}],
                     action={"complete_on_accept": True})
        turn_in_npc = dict(LAB_QUEST["npc"], data_id=603, position=[3, 0, 0])
        next_quest = dict(LAB_QUEST, mission_id=257, npc=None, turn_in_npc=turn_in_npc,
                          action={"complete_on_accept": True})
        third = dict(LAB_QUEST, mission_id=917, prerequisite_id=916)
        bag = {"slots": 1, "items": {"20136": {"max_stack": 1, "bound": True}}}
        options = dict(quest=[first, next_quest, third], bag=bag, starting_stats=LAB_STARTING_STATS)
        first_request = integer(1, 916)
        next_request = integer(1, 257)
        done_flags = [0] * 256
        done_flags[916 // 32] = 1 << (916 % 32)
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuestFollowUp")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.take(client, 12432)
                self.take(client, 11306)
                client.send(11257, next_request)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(11257, first_request)
                self.assert_mission_entry(self.take(client, 10482)[1], 916, 1)
                self.assertEqual(self.take(client, 11827), {1: 916, 2: 0, 3: 1})
                self.assertEqual(self.take(client, 11827), {1: 916, 2: 0, 3: 2})
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER reject_follow_up BEFORE INSERT ON global_missions
                        WHEN NEW.mission_id = 257
                        BEGIN SELECT RAISE(FAIL, 'test follow-up write failure'); END
                    """)
                client.send(12895, first_request)
                self.assertIsNone(client.receive())
            with closing(web.connect()) as database, database:
                self.assertEqual([tuple(row) for row in database.execute(
                    "SELECT mission_id, stage FROM global_missions"
                )], [(916, 2)])
                self.assertIsNone(database.execute("SELECT item_id FROM global_bag").fetchone())
                database.execute("DROP TRIGGER reject_follow_up")
            self.assertEqual(game.role("local", role)["experience"], 0)
            self.assertIsNone(game.role("local", role)["skill_soul"])
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.assertEqual(self.take(client, 12432)[9], 0)
                self.assert_mission_entry(self.take(client, 11306)[1], 916, 2)
                client.send(12895, first_request)
                self.assertEqual(self.take(client, 11468), {1: 28})
                award = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((award[1], award[3], award[4]), (20136, 1, 1))
                self.assert_mission_entry(self.take(client, 10482)[1], 257, 1)
                self.assertEqual(self.take(client, 11827), {1: 257, 2: 0, 3: 1})
                self.assertEqual(self.take(client, 11827), {1: 257, 2: 0, 3: 2})
                self.assertEqual(self.take(client, 12432), {1: role, 9: 28, 10: 40, 15: 20})
                self.assertEqual(self.take(client, 12550), {1: 916, 2: 1})
                client.send(12895, first_request)
                self.assertEqual(self.take(client, 12550), {1: 916, 2: 0})
                client.send(11257, next_request)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(12895, next_request)
                self.assertEqual(self.take(client, 12550), {1: 257, 2: 0})
                self.flush_commands(client)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), award)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 40})
                attributes = self.take(client, 12432)
                self.assertEqual((attributes[9], attributes[15]), (28, 20))
                snapshot = self.take(client, 11306, repeated=True)
                self.assertEqual(snapshot[0][0], 1)
                self.assert_mission_entry(snapshot[0][1], 257, 2)
                self.assertEqual(snapshot[1:], [(2, flag) for flag in done_flags])

    def test_global_leaf_credit_leads_to_immediate_delivery_and_copy_scene(self):
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
        targets = range(2001310, 2001314)
        source = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True,
                       npcs=tuple(SceneNpc(target, 6191, (0.75, 2.5, 0.25), 1, 2) for target in targets))
        destination = Scene(185, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=11)
        common = {"scene_class": 11, "npc": {"data_id": 5657, "position": list(source.spawn), "radius": 2}}
        quests = [
            dict(common, mission_id=254, action={"position": list(source.spawn), "radius": 1}),
            dict(common, mission_id=321, experience=73, silver=117,
                 action={"loot": {"npc_data_id": 6191, "count": 4, "per_defeat": 1}}),
            dict(common, mission_id=945, silver=100, action={"complete_on_accept": True}),
            dict(common, mission_id=713, action={"copy_scene": {
                "scene_class": 185, "min_level": 1, "profession": 4, "excluded_missions": [],
            }}),
        ]
        combat = {
            "attacks": [{"profession": 4, "skill_id": 42001, "min_level": 1,
                         "damage": 80, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": 11, "server_id": target, "hp": 80, "requires_mission": 321}
                        for target in targets],
        }
        serve = partial(self.serve, source, extra_scenes=(destination,), quest=quests, combat=combat,
                        starting_stats={"4:0": LAB_STARTING_STATS["1:0"]})
        now = [1_000_000_000]
        with patch("global_game.time_ns", side_effect=lambda: now[0]), serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LeafDeliveryCopy", profession=4)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                for target in targets:
                    npc = dict(scalar_fields(self.take(client, 10870)[1]))
                    self.assertEqual((npc[1], npc[2], npc[12]), (target, 6191, 80))
                self.take(client, 11754)
                self.take(client, 12914)
                self.take(client, 12432)
                self.take(client, 12432)
                self.take(client, 11306)

                for mission in (321, 945, 713):
                    client.send(11257, integer(1, mission))
                    self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(11257, integer(1, 254))
                self.assert_mission_entry(self.take(client, 10482)[1], 254, 1)
                client.send(13032, position(destination.spawn))
                self.assertEqual(self.take(client, 11827), {1: 254, 2: 0, 3: 2})
                client.send(12895, integer(1, 254))
                self.assertEqual(self.take(client, 12550), {1: 254, 2: 1})

                client.send(11257, integer(1, 321))
                self.assert_mission_entry(self.take(client, 10482)[1], 321, 1)
                for count, target in enumerate(targets, 1):
                    attack = integer(1, 42001) + integer(2, target)
                    client.send(12890, attack)
                    self.take(client, 10639)
                    self.assertEqual(self.take(client, 10672), {1: target, 2: 0})
                    self.take(client, 10708)
                    self.take(client, 10937)
                    self.take(client, 10716)
                    self.take(client, 10528)
                    self.assertEqual(self.take(client, 11525), {1: 321, 2: 0, 3: 0, 4: count})
                    if count == 4:
                        self.assertEqual(self.take(client, 11827), {1: 321, 2: 0, 3: 2})
                    now[0] += 1_000_000_000
                    client.send(12890, attack)
                    self.flush_commands(client)

                client.send(12895, integer(1, 321))
                self.assertEqual(self.take(client, 12550), {1: 321, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 73)
                self.assertEqual(self.take(client, 11468), {1: 73})
                self.assertEqual(self.take(client, 12432)[10], 117)
                client.send(12895, integer(1, 321))
                self.assertEqual(self.take(client, 12550), {1: 321, 2: 0})

                client.send(11257, integer(1, 945))
                self.assert_mission_entry(self.take(client, 10482)[1], 945, 1)
                self.assertEqual(self.take(client, 11827), {1: 945, 2: 0, 3: 1})
                self.assertEqual(self.take(client, 11827), {1: 945, 2: 0, 3: 2})
                client.send(11257, integer(1, 945))
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(11257, integer(1, 713))
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(12895, integer(1, 945))
                self.assertEqual(self.take(client, 12550), {1: 945, 2: 1})
                self.assertEqual(self.take(client, 12432)[10], 217)
                client.send(11257, integer(1, 713))
                self.assert_mission_entry(self.take(client, 10482)[1], 713, 3)
                client.send(11385, integer(1, 713))
                self.assertEqual(self.take(client, 11827), {1: 713, 2: 0, 3: 1})
                self.assertEqual(self.read_scene(client, role, class_id=185, include_config=False), destination.spawn)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=185)
                client.send(10276, integer(1, 1))
                self.take(client, 11754)
                self.take(client, 12914)
                self.assertEqual(self.take(client, 12432)[10], 217)
                self.assertEqual(self.take(client, 12432)[9], 73)
                fields = self.take(client, 11306, repeated=True)
                self.assert_mission_entry(fields[0][1], 713, 1)
                done = [value for tag, value in fields if tag == 2]
                for mission in (254, 321, 945):
                    self.assertTrue(done[mission // 32] & (1 << (mission % 32)))

    def test_copy_scene_battle_opens_next_wave_and_restores_victory_at_the_return_point(self):
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
        entrance, trial_spawn = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25)
        source = Scene(11, entrance, ground=ground, require_ground_contact=True)
        trial = Scene(185, trial_spawn, ground=ground, require_ground_contact=True, exit_to=11, npcs=(
            SceneNpc(7001, 6292, trial_spawn, 1, 3), SceneNpc(7002, 6297, trial_spawn, 1, 3),
        ))
        quest = {"mission_id": 713, "scene_class": 11, "experience": 34, "silver": 54,
                 "npc": {"data_id": 5657, "position": list(entrance), "radius": 2},
                 "action": {"copy_scene": {"scene_class": 185, "min_level": 1, "profession": 4,
                                           "excluded_missions": [], "defeat_targets": [7002]}}}
        combat = {
            "attacks": [{"profession": 4, "skill_id": 42001, "min_level": 1,
                         "damage": 10, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [
                {"scene_class": 185, "server_id": 7001, "hp": 10, "requires_mission": 713},
                {"scene_class": 185, "server_id": 7002, "hp": 20, "requires_mission": 713,
                 "requires_defeated": [7001]},
            ],
        }
        serve = partial(self.serve, source, extra_scenes=(trial,), quest=quest, combat=combat,
                        starting_stats={"4:0": LAB_STARTING_STATS["1:0"]})
        request = integer(1, 713)
        clock = [1_000_000_000]

        def attack(client, target, hp):
            client.send(12890, integer(1, 42001) + integer(2, target))
            self.take(client, 10639)
            self.assertEqual(self.take(client, 10672), {1: target, 2: hp})
            self.take(client, 10708)
            self.take(client, 10937)
            if not hp:
                self.take(client, 10716)
                self.take(client, 10528)
            clock[0] += 1_000_000_000

        def sync(client, target=None):
            client.send(10276, integer(1, 1))
            if target is not None:
                npc = dict(scalar_fields(self.take(client, 10870)[1]))
                self.assertEqual((npc[1], npc[2], npc[12]), target)
            self.take(client, 11754)
            self.take(client, 12914)
            self.assertEqual(self.take(client, 12432)[10], 0)
            self.assertEqual(self.take(client, 12432)[9], 0)

        with patch("global_game.time_ns", side_effect=lambda: clock[0]), serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TrialVictory", profession=4)
                self.read_scene(client, role)
                sync(client)
                self.take(client, 11306)
                client.send(11257, request)
                self.assert_mission_entry(self.take(client, 10482)[1], 713, 3)
                client.send(11385, request)
                self.assertEqual(self.take(client, 11827), {1: 713, 2: 0, 3: 1})
                self.read_scene(client, role, class_id=185, include_config=False)
                sync(client, (7001, 6292, 10))
                client.send(12890, integer(1, 42001) + integer(2, 7002))
                self.flush_commands(client)
                attack(client, 7001, 0)
                npc = dict(scalar_fields(self.take(client, 10870)[1]))
                self.assertEqual((npc[1], npc[2], npc[12]), (7002, 6297, 20))
                client.send(12895, request)
                self.assertEqual(self.take(client, 12550), {1: 713, 2: 0})
                attack(client, 7002, 10)

        with patch("global_game.time_ns", side_effect=lambda: clock[0]), serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=185)
                sync(client, (7002, 6297, 10))
                snapshot = self.take(client, 11306, repeated=True)
                self.assert_mission_entry(snapshot[0][1], 713, 1)
                with patch.object(game, "save_position", side_effect=AssertionError("Victory position was already saved")):
                    attack(client, 7002, 0)
                    self.assertEqual(self.take(client, 11827), {1: 713, 2: 0, 3: 2})
                    self.assertEqual(self.read_scene(client, role, include_config=False), entrance)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role), entrance)
                sync(client)
                snapshot = self.take(client, 11306, repeated=True)
                self.assert_mission_entry(snapshot[0][1], 713, 2)
                client.send(11385, request)
                self.flush_commands(client)
                client.send(12895, request)
                self.assertEqual(self.take(client, 12550), {1: 713, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 34)
                self.assertEqual(self.take(client, 11468), {1: 34})
                self.assertEqual(self.take(client, 12432)[10], 54)
                client.send(12895, request)
                self.assertEqual(self.take(client, 12550), {1: 713, 2: 0})

    def test_story_copy_accepts_ordered_client_events_and_restores_the_configured_return_point(self):
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 4, 1) + cell * 4)
        source = Scene(592, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        actors = tuple(SceneNpc(index + 900, data_id, (0.75, 2.5, 0.25), 50, 1)
                       for index, data_id in enumerate((22501, 22514, 22534)))
        destination = Scene(605, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True,
                            exit_to=592, environment_id=1, npcs=actors)
        npc = {"data_id": 22501, "position": list(source.spawn), "radius": 0.25}
        return_position = (1.25, 2.5, 0.25)
        quest = {"mission_id": 5602, "scene_class": 592, "npc": npc,
                 "turn_in_npc": dict(npc, position=list(return_position)),
                 "action": {"copy_scene": {"scene_class": 605, "min_level": 1, "profession": 9,
                                          "excluded_missions": [], "return_position": list(return_position),
                                          "events": [{"story": 293, "npcs": [900]},
                                                     {"cutscene": 570, "npcs": [901]},
                                                     {"story": 294, "npcs": [901, 902]}]}}}
        run = partial(self.serve, source, extra_scenes=(destination,), quest=quest)
        mission = integer(1, 5602)

        def acknowledge(client):
            client.send(10276, integer(1, 1))

        def npc_created(client, server_id):
            self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[1], server_id)

        def copy_state(client, phase):
            self.assertEqual(self.take(client, 11827), {1: 5602, 2: 0, 3: phase})

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TellusCopy", profession=9)
                self.read_scene(client, role, class_id=592)
                acknowledge(client)
                self.take(client, 11306)
                client.send(11566, integer(1, 294))
                self.flush_commands(client)

                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], 5602, 1)
                copy_state(client, 1)
                copy_state(client, 3)
                self.assertEqual(self.read_scene(client, role, class_id=605, include_config=False), destination.spawn)
                copy_state(client, 1)
                client.send(11566, integer(1, 293))
                self.flush_commands(client)
                acknowledge(client)
                npc_created(client, 900)
                self.assertEqual(self.take(client, 12974), {1: 293})
                self.assertEqual(self.take(client, 12908), {1: 1})
                client.send(11841, integer(1, 570))
                client.send(11566, integer(1, 294))
                self.flush_commands(client)
                client.send(11566, integer(1, 293))
                npc_created(client, 901)
                self.assertEqual(self.take(client, 10528), {1: 900})
                self.assertEqual(self.take(client, 11370), {1: 570})

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=605), destination.spawn)
                acknowledge(client)
                npc_created(client, 901)
                self.assertEqual(self.take(client, 11370), {1: 570})
                self.assertEqual(self.take(client, 12908), {1: 1})
                self.take(client, 11306)
                client.send(11566, integer(1, 293))
                self.flush_commands(client)
                client.send(11841, integer(1, 570))
                npc_created(client, 902)
                self.assertEqual(self.take(client, 12974), {1: 294})
                client.send(11566, integer(1, 294))
                copy_state(client, 2)
                self.assertEqual(self.take(client, 10167), {})
                self.assertEqual(self.read_scene(client, role, class_id=592, include_config=False), return_position)
                acknowledge(client)
                client.send(11566, integer(1, 294))
                self.flush_commands(client)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 5602, 2: 1})
                client.send(13032, position(source.spawn))
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})

    def test_client_accepted_story_copy_restores_the_selected_roles_pending_event(self):
        """Follow an authored story without an acceptance NPC across scene changes and restarts."""
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 4, 1) + cell * 4)
        source = Scene(6081, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        destination = Scene(6082, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True,
                            exit_to=source.class_id, environment_id=1)
        return_position = (1.25, 2.5, 0.25)
        predecessor_id, mission_id = 6151, 6152
        story_id, cutscene_id = 40901, 40902
        npc = {"data_id": 70001, "position": list(source.spawn), "radius": 0.25}
        predecessor = {"mission_id": predecessor_id, "scene_class": source.class_id, "npc": npc,
                       "action": {"complete_on_accept": True}}
        quest = {"mission_id": mission_id, "scene_class": source.class_id, "npc": None,
                 "prerequisite_id": predecessor_id, "experience": 5,
                 "turn_in_npc": dict(npc, position=list(return_position)),
                 "client_accept": {"logic_id": 40900, "min_level": 1, "profession": 9},
                 "action": {"copy_scene": {"scene_class": destination.class_id, "min_level": 1, "profession": 9,
                                          "excluded_missions": [], "return_position": list(return_position),
                                          "events": [{"story": story_id}, {"cutscene": cutscene_id}]}}}
        run = partial(self.serve, source, extra_scenes=(destination,), quest=[predecessor, quest],
                      starting_stats=EARLY_CONQUEST_STARTING_STATS)
        mission = integer(1, mission_id)
        previous = integer(1, predecessor_id)

        def acknowledge(client, *, copy_event=None, initial=False):
            """Acknowledge the current scene and read its published state.

            Args:
                client: TCP client entering the current scene.
                copy_event: Expected scripted message and event ID in a copy.
                initial: Whether to read the mission snapshot on first entry.

            Returns:
                The mission snapshot on first entry, or None on scene changes.
            """
            client.send(10276, integer(1, 1))
            if copy_event is not None:
                message, event_id = copy_event
                self.assertEqual(self.take(client, message), {1: event_id})
                self.assertEqual(self.take(client, 12908), {1: 1})
            self.take(client, 12432)
            return self.take(client, 11306, repeated=True) if initial else None

        def progress(web, role):
            """Read the selected role's stored mission progress.

            Args:
                web: Local server owning the test database.
                role: Character ID to inspect.

            Returns:
                The stage and pending event index, or None without a mission.
            """
            with closing(web.connect()) as database:
                row = database.execute("""
                    SELECT stage, copy_event FROM global_missions WHERE character_id = ? AND mission_id = ?
                """, (role, mission_id)).fetchone()
            return tuple(row) if row is not None else None

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "SignalKeeper", profession=9)
                self.read_scene(client, role, class_id=source.class_id)
                acknowledge(client, initial=True)
                initial_exp = game.role("local", role)["experience"]
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})
                self.assertIsNone(progress(web, role))
                client.send(11257, previous)
                self.assert_mission_entry(self.take(client, 10482)[1], predecessor_id, 1)
                self.assertEqual(self.take(client, 11827), {1: predecessor_id, 2: 0, 3: 1})
                self.assertEqual(self.take(client, 11827), {1: predecessor_id, 2: 0, 3: 2})
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})
                self.assertIsNone(progress(web, role))
                client.send(12895, previous)
                self.assertEqual(self.take(client, 12550), {1: predecessor_id, 2: 1})

                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)
                for stage in (1, 3):
                    self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: stage})
                self.assertEqual(self.read_scene(client, role, class_id=destination.class_id, include_config=False),
                                 destination.spawn)
                self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 1})
                client.send(11566, integer(1, story_id))
                self.flush_commands(client)
                self.assertEqual(progress(web, role), (1, 0))
                acknowledge(client, copy_event=(12974, story_id))
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(11841, integer(1, cutscene_id))
                self.flush_commands(client)
                self.assertEqual(progress(web, role), (1, 0))
                client.send(11566, integer(1, story_id))
                self.assertEqual(self.take(client, 11370), {1: cutscene_id})

                client.send(10449)
                for _ in range(2):
                    self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 3})
                self.assertEqual(self.take(client, 10167), {})
                self.assertEqual(self.read_scene(client, role, class_id=source.class_id, include_config=False),
                                 return_position)
                self.assertEqual(progress(web, role), (1, 1))

            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                peer = self.create(client, "SignalWitness", profession=9)
                self.read_scene(client, peer, class_id=source.class_id)
                acknowledge(client, initial=True)
                client.send(11385, mission)
                client.send(11841, integer(1, cutscene_id))
                self.flush_commands(client)
                self.assertIsNone(progress(web, peer))
                self.assertEqual(progress(web, role), (1, 1))

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=source.class_id), return_position)
                snapshot = acknowledge(client, initial=True)
                self.assert_mission_entry(snapshot[0][1], mission_id, 3)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 0})
                client.send(11385, mission)
                self.assertEqual(self.read_scene(client, role, class_id=destination.class_id, include_config=False),
                                 destination.spawn)
                self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 1})
                self.assertEqual(progress(web, role), (1, 1))

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=destination.class_id), destination.spawn)
                snapshot = acknowledge(client, copy_event=(11370, cutscene_id), initial=True)
                self.assert_mission_entry(snapshot[0][1], mission_id, 1)
                client.send(11841, integer(1, cutscene_id + 1))
                self.flush_commands(client)
                self.assertEqual(progress(web, role), (1, 1))

                client.send(11841, integer(1, cutscene_id))
                self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 2})
                self.assertEqual(self.take(client, 10167), {})
                self.assertEqual(self.read_scene(client, role, class_id=source.class_id, include_config=False),
                                 return_position)
                acknowledge(client)
                client.send(11841, integer(1, cutscene_id))
                self.flush_commands(client)
                self.assertEqual(progress(web, role), (2, 1))
                self.assertEqual(game.role("local", role)["experience"], initial_exp)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
                self.take(client, 12432)
                self.assertEqual(self.take(client, 11468), {1: 5})
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 0})
                self.assertEqual(game.role("local", role)["experience"], initial_exp + 5)
                self.assertEqual(progress(web, role), (3, 1))

    def test_copy_announces_only_its_pending_first_event_before_scene_ack(self):
        """Replay an unconfirmed early announcement once per assignment without advancing early."""
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 4, 1) + cell * 4)
        source = Scene(6083, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        actor = SceneNpc(84011, 70002, (0.75, 2.5, 0.25), 50, 1)
        destination = Scene(6084, actor.position, ground=ground, require_ground_contact=True,
                            exit_to=source.class_id, environment_id=9, npcs=(actor,))
        predecessor_id, mission_id = 6161, 6162
        cutscene_id, story_id = 40911, 40912
        npc = {"data_id": 70001, "position": list(source.spawn), "radius": 0.25}
        predecessor = {"mission_id": predecessor_id, "scene_class": source.class_id, "npc": npc,
                       "action": {"complete_on_accept": True}}
        quest = {"mission_id": mission_id, "scene_class": source.class_id, "npc": None,
                 "prerequisite_id": predecessor_id, "turn_in_npc": npc,
                 "client_accept": {"logic_id": 40910, "min_level": 1, "profession": 1},
                 "action": {"copy_scene": {"scene_class": destination.class_id, "min_level": 1, "profession": 1,
                                          "excluded_missions": [], "return_position": list(source.spawn),
                                          "announce_first_event_on_assignment": True,
                                          "events": [{"cutscene": cutscene_id, "npcs": [actor.server_id]},
                                                     {"story": story_id, "npcs": [actor.server_id]}]}}}
        run = partial(self.serve, source, extra_scenes=(destination,), quest=[predecessor, quest])
        previous = integer(1, predecessor_id)
        mission = integer(1, mission_id)
        scene_ack = integer(1, 1)
        cutscene_ack = integer(1, cutscene_id)

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "RiverWitness")
                self.read_scene(client, role, class_id=source.class_id)
                client.send(10276, scene_ack)
                self.take(client, 11306)
                client.send(11257, previous)
                self.assert_mission_entry(self.take(client, 10482)[1], predecessor_id, 1)
                for stage in (1, 2):
                    self.assertEqual(self.take(client, 11827), {1: predecessor_id, 2: 0, 3: stage})
                client.send(12895, previous)
                self.assertEqual(self.take(client, 12550), {1: predecessor_id, 2: 1})
                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)
                for stage in (1, 3):
                    self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: stage})
                self.assertEqual(self.read_scene(client, role, class_id=destination.class_id, include_config=False),
                                 destination.spawn)
                self.assertEqual(self.take(client, 11370), {1: cutscene_id})
                self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 1})
                client.send(11841, cutscene_ack)
                self.flush_commands(client)

        for pending_first in (True, False):
            with run() as (web, game):
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.assertEqual(self.read_scene(client, role, class_id=destination.class_id), destination.spawn)
                    if pending_first:
                        self.assertEqual(self.take(client, 11370), {1: cutscene_id})
                    self.flush_commands(client)

                    client.send(10276, scene_ack)
                    self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[1], actor.server_id)
                    if not pending_first:
                        self.assertEqual(self.take(client, 12974), {1: story_id})
                    self.assertEqual(self.take(client, 12908), {1: 9})
                    snapshot = self.take(client, 11306, repeated=True)
                    self.assert_mission_entry(snapshot[0][1], mission_id, 1)
                    client.send(10276, scene_ack)
                    self.flush_commands(client)
                    if pending_first:
                        client.send(11841, cutscene_ack)
                        self.assertEqual(self.take(client, 12974), {1: story_id})
                    else:
                        client.send(11566, integer(1, story_id))
                        self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 2})
                        self.assertEqual(self.take(client, 10167), {})
                        self.assertEqual(self.read_scene(client, role, class_id=source.class_id, include_config=False),
                                         source.spawn)

    def test_scripted_copy_opens_combat_after_cutscene_and_restores_target_health(self):
        """Verify that combat follows each character's saved event phase.

        Use the normal scene acknowledgement and attack messages so the test
        covers both visibility on entry and health across a server restart.
        """
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
        source = Scene(6085, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        actor = SceneNpc(84012, 70004, (0.75, 2.5, 0.25), 3, 1)
        trial = Scene(6086, actor.position, ground=ground, require_ground_contact=True,
                      exit_to=source.class_id, environment_id=9, npcs=(actor,))
        mission_id, cutscene_id, story_id, skill_id = 6163, 40921, 40922, 40923
        quest = {"mission_id": mission_id, "scene_class": source.class_id,
                 "npc": {"data_id": 70003, "position": list(source.spawn), "radius": 0.25},
                 "action": {"copy_scene": {"scene_class": trial.class_id, "min_level": 1, "profession": 1,
                                          "excluded_missions": [], "return_position": list(source.spawn),
                                          "announce_first_event_on_assignment": True,
                                          "events": [{"cutscene": cutscene_id},
                                                     {"story": story_id, "npcs": [actor.server_id]}]}}}
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill_id, "min_level": 1,
                         "damage": 10, "radius": 2.5, "cooldown_ms": 1000}],
            "targets": [{"scene_class": trial.class_id, "server_id": actor.server_id, "hp": 20,
                         "requires_mission": mission_id}],
        }
        run = partial(self.serve, source, extra_scenes=(trial,), quest=quest, combat=combat,
                      starting_stats=LAB_STARTING_STATS)
        mission = integer(1, mission_id)
        scene_ack = integer(1, 1)
        cutscene_ack = integer(1, cutscene_id)
        attack = integer(1, skill_id) + integer(2, actor.server_id)

        def finish_scene_sync(client):
            self.take(client, 11754)
            self.take(client, 12914)
            self.take(client, 12432)

        def read_target(client, hp):
            npc = dict(scalar_fields(self.take(client, 10870)[1]))
            self.assertEqual((npc[1], npc.get(12), npc.get(15)), (actor.server_id, hp, 20))
            self.assertEqual(self.take(client, 12974), {1: story_id})

        def enter_trial(client, name):
            self.take(client, 10003)
            role = self.create(client, name)
            self.read_scene(client, role, class_id=source.class_id)
            client.send(10276, scene_ack)
            finish_scene_sync(client)
            self.take(client, 11306)
            client.send(11257, mission)
            self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)
            for stage in (1, 3):
                self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: stage})
            self.assertEqual(self.read_scene(client, role, class_id=trial.class_id, include_config=False), trial.spawn)
            self.assertEqual(self.take(client, 11370), {1: cutscene_id})
            self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 1})
            client.send(10276, scene_ack)
            self.assertEqual(self.take(client, 12908), {1: 9})
            finish_scene_sync(client)
            client.send(12890, attack)
            self.flush_commands(client)
            client.send(11841, cutscene_ack)
            read_target(client, 20)
            return role

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                role = enter_trial(client, "RiverGuard")
                client.send(12890, attack)
                self.take(client, 10639)
                self.assertEqual(self.take(client, 10672), {1: actor.server_id, 2: 10})
                self.take(client, 10708)
                self.take(client, 10937)

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=trial.class_id), trial.spawn)
                client.send(10276, scene_ack)
                read_target(client, 10)
                self.assertEqual(self.take(client, 12908), {1: 9})
                finish_scene_sync(client)
                self.assert_mission_entry(self.take(client, 11306)[1], mission_id, 1)
                client.send(11841, cutscene_ack)
                self.flush_commands(client)

            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                enter_trial(client, "RiverVisitor")

    def test_copy_scene_trigger_checks_its_type_and_id_before_unlocking_the_reward(self):
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 4, 1) + cell * 4)
        source = Scene(592, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        destination = Scene(606, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True,
                            exit_to=592, environment_id=-1)
        npc = {"data_id": 22502, "position": list(source.spawn), "radius": 0.25}
        return_position = (1.25, 2.5, 0.25)
        quest = {"mission_id": 5604, "scene_class": 592, "npc": npc,
                 "turn_in_npc": {"position": list(return_position), "radius": 0.25},
                 "items": [{"item_id": 20136, "quantity": 1}],
                 "action": {"copy_scene": {"scene_class": 606, "min_level": 1, "profession": 9,
                                          "excluded_missions": [], "return_position": list(return_position),
                                          "events": [{"trigger": [1, 611]}]}}}
        bag = {"slots": 2, "items": {"20136": {"max_stack": 1, "bound": True}}}
        mission = integer(1, 5604)
        trigger = integer(1, 1) + integer(2, 611)
        with self.serve(source, extra_scenes=(destination,), quest=quest, bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TellusTrigger", profession=9)
                self.read_scene(client, role, class_id=592)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 11306)
                client.send(11637, trigger)
                self.flush_commands(client)
                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], 5604, 1)
                self.assertEqual(self.take(client, 11827), {1: 5604, 2: 0, 3: 1})
                self.assertEqual(self.take(client, 11827), {1: 5604, 2: 0, 3: 3})
                self.read_scene(client, role, class_id=606, include_config=False)
                self.assertEqual(self.take(client, 11827), {1: 5604, 2: 0, 3: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12908), {1: 2**64 - 1})
                self.take(client, 11606)
                for payload in (integer(1, 2) + integer(2, 611), integer(1, 1) + integer(2, 610)):
                    client.send(11637, payload)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 5604, 2: 0})
                client.send(11637, trigger)
                self.assertEqual(self.take(client, 11827), {1: 5604, 2: 0, 3: 2})
                self.assertEqual(self.take(client, 10167), {})
                self.assertEqual(self.read_scene(client, role, class_id=592, include_config=False), return_position)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 5604, 2: 1})
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[1], 20136)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 5604, 2: 0})

            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=592), return_position)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[1], 20136)

    def test_copy_mount_and_pose_are_published_before_the_trigger_and_cleared_on_exit(self):
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 4, 1) + cell * 4)
        source = Scene(592, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        destination = Scene(606, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True,
                            exit_to=592, environment_id=-1)
        pose = (1.25, 2.5, 0.25)
        return_position = (1.375, 2.5, 0.25)
        npc = {"data_id": 22502, "position": list(source.spawn), "radius": 0.25}
        ride = {"mount_id": 29, "fashion_id": 106, "impact_id": 60128, "buff_id": 53201,
                "fashion_lifetime_seconds": 108000, "position": list(pose), "facing": 1.5, "notice_event": 1}
        quest = {"mission_id": 5604, "scene_class": 592, "npc": npc,
                 "action": {"copy_scene": {"scene_class": 606, "min_level": 1, "profession": 9,
                                          "excluded_missions": [], "return_position": list(return_position),
                                          "events": [{"trigger": [1, 611]}], "transient_mount": ride}}}
        bag = self.mount_skin_items_from_tables(mount_profile={
            "colors": [22, 7, 1, -1, -1], "mount_id": 14, "charm_value": 0,
            "color_charm_values": [0, 0, 0, 0, 0],
        })
        mission = integer(1, 5604)
        trigger = integer(1, 1) + integer(2, 611)
        none = 2**64 - 1

        def acknowledge(client, fashion=None):
            client.send(10276, integer(1, 1))
            if fashion is not None:
                self.assertEqual(self.take(client, 12908), {1: none})
            self.take(client, 11606)
            wardrobe = self.take(client, 10431, repeated=True)
            self.assertEqual([value for field, value in wardrobe if field == 1],
                             [] if fashion is None else [fashion])
            if fashion is None:
                self.assertEqual(self.take(client, 12336), {1: 0, 2: none})

        def expect_cleared(client, role):
            self.assertEqual(self.take(client, 11858), {1: role, 3: 1, 4: 1})
            self.assertEqual(self.take(client, 12299), {1: role, 2: none})
            self.assertEqual(self.take(client, 12336), {1: none, 2: none})
            self.assertEqual(self.take(client, 10912), {1: 7, 2: 106, 3: 2})
            self.assertEqual(self.take(client, 10272), {})
            self.assertEqual(self.take(client, 10167), {})

        with self.serve(source, extra_scenes=(destination,), quest=quest, bag=bag) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "TellusRide", profession=9)
                self.read_scene(client, role, class_id=592, config={587: 0, 801: 1})
                acknowledge(client)
                self.take(client, 11306)
                client.send(11257, mission)
                self.take(client, 10482)
                self.take(client, 11827)
                self.take(client, 11827)
                self.assertEqual(self.read_scene(client, role, class_id=606, include_config=False), destination.spawn)
                self.assertEqual(self.take(client, 12336), {1: 29, 2: none})
                self.assertEqual(self.take(client, 10263), {1: role, 2: role, 3: 60128})
                self.assertEqual(self.take(client, 11412), {1: role, 2: 53201, 3: 1, 4: 1, 5: none, 6: none,
                                                          9: 2**64 - 99, 10: 1, 13: role, 14: 1})
                self.assertEqual(self.take(client, 12299), {1: role, 2: 29, 3: 106, 4: none})
                addition = self.take(client, 13062)
                fashion = addition[1]
                self.assertEqual(addition[3], 1)
                wardrobe_fields = list(scalar_fields(fashion))
                appearance = dict(wardrobe_fields)
                self.assertEqual((appearance[1], appearance[4]), (106, 100000000))
                self.assertAlmostEqual(appearance[2], int(time()) + 108000, delta=10)
                self.assertEqual([value for field, value in wardrobe_fields if field == 3], [1] + [0] * 49)
                self.assertEqual([value for field, value in wardrobe_fields if field == 6], [none] * 5)
                self.assertEqual([value for field, value in wardrobe_fields if field == 7], [0] * 5)
                schemes = [dict(scalar_fields(value)) for field, value in wardrobe_fields if field == 8]
                unset_color = integer(1, none) + integer(2, none) + integer(3, none)
                self.assertEqual(schemes, [dict.fromkeys(range(1, 5), unset_color)] * 5)
                self.assertEqual(appearance[9], none)
                self.assertEqual(self.take(client, 11727), {1: 106, 2: fashion})
                self.assertEqual(self.take(client, 12856),
                                 dict(scalar_fields(integer(1, role) + position(pose, 2)
                                                    + integer(5, 0) + integer(6, none))))
                self.assertEqual(self.take(client, 10534), {1: role, 2: struct.pack("<f", 1.5), 3: 1})
                zero = struct.pack("<f", 0)
                self.assertEqual(self.take(client, 10111, repeated=True),
                                 [(1, 606), (2, 1), (3, 1), (4, zero), (4, zero), (4, zero), (5, b""), (6, none)])
                self.assertEqual(self.take(client, 11827), {1: 5604, 2: 0, 3: 1})
                client.send(11637, trigger)
                self.flush_commands(client)
                acknowledge(client, fashion)
                with closing(web.connect()) as database:
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM global_mount_skins").fetchone()[0], 0)
                    self.assertEqual(tuple(database.execute(
                        "SELECT x, y, z, scene_class FROM global_roles WHERE character_id = ?", (role,)
                    ).fetchone()), (*pose, 606))
                client.send(11637, trigger)
                self.assertEqual(self.take(client, 11827), {1: 5604, 2: 0, 3: 2})
                expect_cleared(client, role)
                self.assertEqual(self.read_scene(client, role, class_id=592, include_config=False), return_position)
                acknowledge(client)
                client.send(11637, trigger)
                self.flush_commands(client)

            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=592, config={587: 0, 801: 1}), return_position)
                acknowledge(client)
                self.take(client, 11306)
                self.flush_commands(client)

    def test_interrupted_practice_entry_saves_position_and_riding_together(self):
        """Keep the saved mount consistent with the new scene if its first reply is lost."""
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10.0, 2, 1) + cell * 2)
        source = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True, mount_min_level=3)
        quest = {"mission_id": 713, "scene_class": 11,
                 "npc": {"data_id": 5657, "position": list(source.spawn), "radius": 2},
                 "action": {"copy_scene": {"scene_class": 185, "min_level": 1, "profession": 4,
                                          "excluded_missions": []}}}
        bag = self.mount_skin_items_from_tables(mount_profile={
            "colors": [22, 7, 1], "mount_id": 14, "charm_value": 10, "color_charm_values": [4, 8, 4],
        })
        config = {587: 0, 801: 1}
        no_mount = 2**64 - 1
        entry, ride = integer(1, 713), integer(1, 14)

        def acknowledge(client, current, *, owned):
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            wardrobe = self.take(client, 10431)
            if owned:
                self.assertEqual(dict(scalar_fields(wardrobe[1]))[1], 91)
            self.assertEqual(self.take(client, 12336), {1: 14 if owned else 0, 2: current})
            if owned:
                self.assertEqual(self.take(client, 12366), {1: 14, 2: 0})
            self.take(client, 12432)
            return self.take(client, 11306, repeated=True)

        def saved(web, role):
            with closing(web.connect()) as database:
                return tuple(database.execute("""
                    SELECT r.scene_class, r.x, r.y, r.z, q.stage, s.auto_mount_id, s.riding
                    FROM global_roles r JOIN global_missions q USING (character_id)
                    JOIN global_mount_skins s USING (character_id)
                    WHERE r.character_id = ? AND q.mission_id = 713 AND s.fashion_id = 91
                """, (role,)).fetchone())

        cases = ((False, None), (True, None), (False, "scene_class"), (False, "riding"))
        for allows_mount, ignored_field in cases:
            with self.subTest(allows_mount=allows_mount, ignored_field=ignored_field):
                self.database = self.directory / f"mounted-practice-{allows_mount}-{ignored_field}.sqlite3"
                destination = Scene(185, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=11,
                                    mount_min_level=3 if allows_mount else None)
                serve = partial(self.serve, source, extra_scenes=(destination,), quest=quest,
                                bag=bag, starting_stats=EARLY_CONQUEST_STARTING_STATS)
                expected_scene = source if ignored_field else destination
                expected_riding = allows_mount or ignored_field is not None
                expected = (expected_scene.class_id, *expected_scene.spawn, 1, 14, int(expected_riding))
                before_reply = []
                original_reply = GameHandler.reply

                def drop_first_entry_frame(handler, message, body):
                    if message == 11827 and dict(scalar_fields(body)) == {1: 713, 2: 0, 3: 1}:
                        before_reply.append(saved(web, role))
                        raise BrokenPipeError("copy entry reply lost")
                    original_reply(handler, message, body)

                with serve() as (web, game):
                    ticket = self.ticket(web, TEST_KEY)[1]
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, "MountedPractice", profession=4)
                        self.read_scene(client, role, config=config)
                        with closing(web.connect()) as database, database:
                            database.execute("UPDATE global_role_stats SET level = 3 WHERE character_id = ?", (role,))
                        acknowledge(client, no_mount, owned=False)
                        self.assertTrue(game.grant_item("local", role, 20136, 1))
                        stack = dict(scalar_fields(self.take(client, 10408)[3]))
                        client.send(10894, integer(1, 0) + integer(2, stack[2]) + integer(3, 1))
                        for message in (12299, 12336, 13062, 12366, 10408):
                            self.take(client, message)
                        client.send(12826, ride)
                        self.assertEqual(self.take(client, 12299), {1: role, 2: 14, 3: 91, 4: 100000022})
                        client.send(11257, entry)
                        self.assert_mission_entry(self.take(client, 10482)[1], 713, 3)
                        self.assertEqual(saved(web, role), (11, *source.spawn, 1, 14, 1))
                        if ignored_field:
                            table = "global_roles" if ignored_field == "scene_class" else "global_mount_skins"
                            with closing(web.connect()) as database, database:
                                database.execute(f"""
                                    CREATE TRIGGER skip_scene_update BEFORE UPDATE OF {ignored_field} ON {table}
                                    BEGIN SELECT RAISE(IGNORE); END
                                """)
                            client.send(11385, entry)
                            self.assertIsNone(client.receive())
                        else:
                            with patch.object(GameHandler, "reply", drop_first_entry_frame):
                                client.send(11385, entry)
                                self.assertIsNone(client.receive())
                            self.assertEqual(before_reply, [expected])
                        self.assertEqual(saved(web, role), expected)

                with serve() as (web, game):
                    ticket = self.ticket(web, TEST_KEY)[1]
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                        self.assertEqual(self.take(client, 12035), config)
                        assigned = self.take(client, 10954)
                        self.assertEqual((assigned[1], assigned[2], assigned[5]), (expected_scene.class_id, 1, role))
                        self.assertEqual(tuple(struct.unpack("<f", assigned[field])[0] for field in (6, 7, 8)),
                                         expected_scene.spawn)
                        self.assertEqual(self.take(client, 12507).get(7), 14 if expected_riding else None)
                        snapshot = acknowledge(client, 14 if expected_riding else no_mount, owned=True)
                        self.assert_mission_entry(snapshot[0][1], 713, 3 if ignored_field else 1)
                        self.assertEqual(saved(web, role), expected)

                        if ignored_field is None:
                            client.send(10449)
                            waiting = {1: 713, 2: 0, 3: 3}
                            self.assertEqual(self.take(client, 11827), waiting)
                            self.assertEqual(self.take(client, 11827), waiting)
                            self.assertEqual(self.take(client, 10167), {})
                            self.assertEqual(self.read_scene(client, role, level=3, include_config=False), source.spawn)
                            self.assertEqual(saved(web, role), (11, *source.spawn, 1, 14, int(expected_riding)))

    def test_mission_copy_scene_admits_waiting_role_without_completing_the_quest(self):
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
        source = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        destination = Scene(185, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=11)
        npc = {"data_id": 5657, "position": list(source.spawn), "radius": 0.5}
        objective = (1.25, 2.5, 0.25)
        return_position = (0.375, 2.5, 0.25)
        predecessor = {"mission_id": 945, "scene_class": 11, "npc": npc,
                       "action": {"position": list(objective), "radius": 0.125}}
        quest = {"mission_id": 713, "scene_class": 11, "npc": npc, "prerequisite_id": 945,
                 "action": {"copy_scene": {"scene_class": 185, "min_level": 1, "profession": 4,
                                          "excluded_missions": [1982, 705, 137],
                                          "return_position": list(return_position)}}}
        serve = partial(self.serve, source, extra_scenes=(destination,), quest=[predecessor, quest])
        request = integer(1, 713)
        prior = integer(1, 945)

        def finish_prerequisite(client):
            client.send(11257, prior)
            self.assert_mission_entry(self.take(client, 10482)[1], 945, 1)
            client.send(13032, position(objective))
            self.assertEqual(self.take(client, 11827), {1: 945, 2: 0, 3: 2})
            client.send(13032, position(source.spawn))
            client.send(12895, prior)
            self.assertEqual(self.take(client, 12550), {1: 945, 2: 1})

        def snapshot(client, waiting=None):
            client.send(10276, integer(1, 1))
            fields = self.take(client, 11306, repeated=True)
            if waiting is not None:
                self.assertEqual(fields[0][0], 1)
                self.assert_mission_entry(fields[0][1], 713, waiting)
            return [value for tag, value in fields if tag == 2]

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                wrong = self.create(client, "WrongCopyProfession", profession=1)
                self.read_scene(client, wrong)
                snapshot(client)
                finish_prerequisite(client)
                client.send(11257, request)
                self.assertEqual(self.take(client, 10482), {2: 0})

                role = self.create(client, "CopyQuest", profession=4)
                self.read_scene(client, role)
                client.send(11385, request)
                self.flush_commands(client)
                snapshot(client)
                client.send(11257, request)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(11385, request)
                self.flush_commands(client)
                finish_prerequisite(client)
                client.send(11257, request)
                self.assert_mission_entry(self.take(client, 10482)[1], 713, 3)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(11385, request)
                self.flush_commands(client)
                done = snapshot(client, waiting=3)
                self.assertEqual(done[945 // 32], 1 << (945 % 32))
                self.assertEqual(done[713 // 32], 0)
                for payload in (b"", request + request, prior):
                    client.send(11385, payload)
                client.send(13032, position(objective))
                client.send(11385, request)
                self.flush_commands(client)
                self.assertEqual(game.role("local", role)["scene_class"], source.class_id)
                client.send(13032, position(source.spawn))
                client.send(11385, request)
                self.assertEqual(self.take(client, 11827), {1: 713, 2: 0, 3: 1})
                self.assertEqual(self.read_scene(client, role, class_id=185, include_config=False), destination.spawn)
                client.send(10276, integer(1, 1))
                client.send(11385, request)
                client.send(12895, request)
                self.assertEqual(self.take(client, 12550), {1: 713, 2: 0})
                self.flush_commands(client)

                client.send(10449)
                self.assertEqual(self.take(client, 11827), {1: 713, 2: 0, 3: 3})
                self.assertEqual(self.take(client, 11827), {1: 713, 2: 0, 3: 3})
                self.assertEqual(self.take(client, 10167), {})
                self.assertEqual(self.read_scene(client, role, include_config=False), return_position)
                with closing(web.connect()) as database:
                    stage, deadline = database.execute("""
                        SELECT stage, timer_deadline FROM global_missions WHERE character_id = ? AND mission_id = ?
                    """, (role, 713)).fetchone()
                self.assertEqual((stage, deadline), (1, None))

                client.send(11385, request)
                self.flush_commands(client)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role), return_position)
                self.assertEqual(snapshot(client, waiting=3), done)
                client.send(11385, request)
                self.assertEqual(self.take(client, 11827), {1: 713, 2: 0, 3: 1})
                self.assertEqual(self.read_scene(client, role, class_id=185, include_config=False), destination.spawn)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=185), destination.spawn)
                self.assertEqual(snapshot(client, waiting=1), done)
                with closing(web.connect()) as database:
                    self.assertEqual(tuple(database.execute("""
                        SELECT stage, timer_deadline FROM global_missions WHERE character_id = ? AND mission_id = ?
                    """, (role, 713)).fetchone()), (1, None))
                self.flush_commands(client)

        route = quest["action"]["copy_scene"]
        off_ground = quest | {"action": {"copy_scene": route | {"return_position": [0.375, 4.0, 0.25]}}}
        misdirected = Scene(185, destination.spawn, ground=ground, require_ground_contact=True, exit_to=38)
        conflicting = quest | {"mission_id": 714,
                               "action": {"copy_scene": route | {"return_position": [0.5, 2.5, 0.25]}}}
        for extra_scenes, chain, error in (
            ((destination,), [predecessor, off_ground], "checked return position"),
            ((misdirected, Scene(38, source.spawn)), [predecessor, quest], "checked return position"),
            ((destination,), [predecessor, quest, conflicting], "single configured leave position"),
        ):
            with (self.subTest(chain=chain, extra_scenes=extra_scenes), self.assertRaisesRegex(ValueError, error),
                  self.serve(source, extra_scenes=extra_scenes, quest=chain)):
                self.fail("Server started with an invalid copy return route")

        for extra_scenes in ((), (Scene(185, destination.spawn),)):
            with (self.subTest(extra_scenes=extra_scenes),
                  self.assertRaisesRegex(ValueError, "checked ground"),
                  self.serve(source, extra_scenes=extra_scenes, quest=[predecessor, quest])):
                self.fail("Server started without a checked destination")

    def test_rejects_empty_or_ambiguous_mission_chains(self):
        scene = Scene(41, (0.0, 0.0, 0.0))
        for profiles, error in (
            ([], "at least one mission"),
            ([LAB_QUEST, LAB_QUEST], "Duplicate mission ID"),
            ([LAB_QUEST, dict(LAB_QUEST, mission_id=254, scene_class=42)], "Mission scene is missing"),
            ([dict(LAB_QUEST, auto_accept_next=254)], "must be a later mission"),
            ([dict(LAB_QUEST, auto_accept_next=254), dict(LAB_QUEST, mission_id=254, prerequisite_id=None)],
             "must be a later mission"),
            ([dict(LAB_QUEST, npc=None, turn_in_npc=LAB_QUEST["npc"])], "requires an automatic predecessor"),
        ):
            with self.subTest(profiles=profiles):
                with self.assertRaisesRegex(ValueError, error), self.serve(scene, quest=profiles):
                    self.fail("Server started with invalid missions")

    def test_initializes_only_legacy_roles_missing_stats_for_the_configured_profile(self):
        with self.serve() as (web, game):
            uninitialized = game.create_role("local", "First", {2: 0, 3: 1}, [])["id"]
            initialized = game.create_role("local", "Second", {2: 0, 3: 1}, [])["id"]
            unknown_class = game.create_role("local", "Third", {2: 0, 3: 2}, [])["id"]
            unknown_sex = game.create_role("local", "Fourth", {2: 1, 3: 1}, [])["id"]
            self.seed_progression_role(web, initialized, 17)
        with self.serve(starting_stats=LAB_STARTING_STATS) as (_, game):
            keys = ("level", "hp", "mp", "experience", "strength")
            first = game.role("local", uninitialized)
            self.assertEqual(tuple(first[key] for key in keys), (1, 49, 61, 0, 7))
            second = game.role("local", initialized)
            self.assertEqual(tuple(second[key] for key in keys), (2, 31, 60, 17, 7))
            self.assertIsNone(game.role("local", unknown_class)["hp"])
            self.assertIsNone(game.role("local", unknown_sex)["hp"])

    def test_native_mission_reward_failure_preserves_completed_stage(self):
        scene = Scene(41, (0.0, 0.0, 0.0))
        mission = integer(1, LAB_QUEST["mission_id"])
        with self.serve(scene, quest=LAB_QUEST) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LabRetry")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11306, repeated=True), [(2, 0)] * 256)
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482)[2], 1)
                client.send(13032, position((3.0, 0.0, 0.0)))
                self.take(client, 11827)
                client.send(13032, position(scene.spawn))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 701, 2: 0})
        with self.serve(scene, quest=LAB_QUEST) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                snapshot = self.take(client, 11306)
                self.assert_mission_entry(snapshot[1], 701, 2)
                self.seed_progression_role(web, role, 3)
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 701, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 10)
                self.assertEqual(self.take(client, 11468), {1: 7})

    def test_blade_soul_starter_journey_persists_level_silver_and_bag(self):
        from dataclasses import replace

        from global_inventory import BagItem
        from inspect_poles import PoleGrid

        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 7.0, 0.5, 10.0, 14, 1) + cell * 14)
        walkable = {"ground": ground, "require_ground_contact": True}
        spawn, aya_position, forger_position = (0.25, 2.5, 0.25), (1.25, 2.5, 0.25), (6.25, 2.5, 0.25)
        starter_destination = (3.25, 2.5, 0.25)
        ale = {"data_id": 22501, "position": list(spawn), "radius": 0.5}
        aya = {"data_id": 22502, "position": list(aya_position), "radius": 0.5}
        forger = SceneNpc(600, 22505, forger_position, 1, 0)
        scene = Scene(592, spawn, npcs=(forger,), **walkable)
        copies = (Scene(605, spawn, exit_to=592, environment_id=1, **walkable),
                  Scene(606, spawn, exit_to=592, environment_id=-1, **walkable))
        quests = [
            {"mission_id": 110, "npc": None, "turn_in_npc": ale, "start_professions": [9],
             "action": {"position": list(starter_destination), "radius": 0.5}, "experience": 28, "silver": 50},
            {"mission_id": 5602, "npc": ale, "experience": 64, "silver": 103, "action": {"copy_scene": {
                "scene_class": 605, "min_level": 1, "profession": 9, "excluded_missions": [],
                "return_position": list(spawn),
                "events": [{"story": 293}, {"cutscene": 570}, {"story": 294}],
            }}},
            {"mission_id": 5603, "npc": aya, "experience": 43, "silver": 69,
             "action": {"countdown_seconds": 5}},
            {"mission_id": 5604, "npc": aya, "experience": 93, "silver": 134,
             "items": [{"item_id": 20136, "quantity": 1}], "action": {"copy_scene": {
                 "scene_class": 606, "min_level": 1, "profession": 9, "excluded_missions": [],
                 "return_position": list(aya_position), "events": [{"trigger": [1, 611]}],
             }}},
        ]
        bag = self.mount_skin_items_from_tables(selection=(20136,), mount_profile={
            "colors": [22, 7, 1], "mount_id": 14, "charm_value": 10, "color_charm_values": [4, 8, 4],
        })
        bag = replace(bag, items=bag.items | {96568: BagItem(1, True), 6600: BagItem(9999, True)})
        shop = {
            "shop_id": 8, "scene_class": 592, "npc_data_id": forger.data_id, "radius": 5,
            "starting_balances": {"0": 0},
            "offers": {"0": {"item_id": 96568, "buy_currency": 0, "buy_price": 50,
                             "sell_currency": 0, "sell_price": 0, "profession": 9}},
            "catalogs": {"4": {"4": {"item_id": 6600, "buy_currency": 0, "buy_price": 10,
                                     "sell_currency": 0, "sell_price": 1}}},
        }
        run = partial(self.serve, scene, extra_scenes=copies,
                      quest=[{"scene_class": 592, **quest} for quest in quests],
                      bag=bag, shop=shop, starting_stats=EARLY_CONQUEST_STARTING_STATS,
                      progression=EARLY_CONQUEST_PROGRESSION)
        config = {587: 0, 801: 1}
        empty_item = 2**64 - 1
        empty_stack = {1: empty_item, 2: 0, 3: 0, 4: 0}
        clock = [1000]

        def exchange(client, message, payload=b""):
            client.send(message, payload)
            client.send(1)
            replies = {}
            while True:
                packet = client.receive()
                self.assertIsNotNone(packet)
                reply, body = packet
                if reply == 2:
                    return replies
                if reply == 1:
                    client.send(2)
                else:
                    replies.setdefault(reply, []).append(dict(scalar_fields(body)))

        def turn_in(client, mission, earned, experience, silver, level=None):
            replies = exchange(client, 12895, integer(1, mission))
            self.assertEqual(replies[12550], [{1: mission, 2: 1}])
            self.assertEqual(replies[11468], [{1: earned}])
            self.assertEqual([update[9] for update in replies[12432] if 9 in update], [experience])
            self.assertIn({1: role, 10: silver}, replies[12432])
            self.assertEqual(replies.get(10716, []), [] if level is None else [{1: role, 20: level}])
            return replies

        def complete_copy(client, mission, destination, steps):
            replies = exchange(client, 11257, integer(1, mission))
            self.assert_mission_entry(replies[10482][0][1], mission, 1)
            self.assertEqual((replies[10954][0][1], replies[10954][0][5]), (destination, role))
            exchange(client, 10276, integer(1, 1))
            for message, payload in steps:
                replies = exchange(client, message, payload)
            self.assertEqual(replies[11827], [{1: mission, 2: 0, 3: 2}])
            self.assertEqual((replies[10954][0][1], replies[10954][0][5]), (592, role))
            exchange(client, 10276, integer(1, 1))

        def bag_items(replies):
            return [dict(scalar_fields(slot[3])) for slot in replies.get(10408, []) if slot[1] == 0]

        def purchase(client, catalog, offer, quantity, item_id, silver):
            replies = exchange(client, 12131, integer(1, catalog) + integer(2, offer) + integer(3, quantity))
            item, = bag_items(replies)
            self.assertEqual((item[1], item[3], item[4]), (item_id, 1, quantity))
            self.assertEqual(replies[12432], [{1: role, 10: silver}])
            return item

        with run() as (web, game):
            web.clock = lambda: clock[0]
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "BladeSoulJourney", profession=9)
                self.assert_mission_entry(self.take(client, 10482)[1], 110, 1)
                self.assertEqual(self.take(client, 11827), {1: 110, 2: 0, 3: 1})
                self.read_scene(client, role, class_id=592, config=config)
                replies = exchange(client, 10276, integer(1, 1))
                self.assertIn({1: role, 10: 0}, replies[12432])
                self.assertEqual(bag_items(replies), [])

                replies = exchange(client, 13032, position(starter_destination))
                self.assertEqual(replies[11827], [{1: 110, 2: 0, 3: 2}])
                exchange(client, 13032, position(spawn))
                turn_in(client, 110, 28, 28, 50)
                complete_copy(client, 5602, 605, (
                    (11566, integer(1, 293)), (11841, integer(1, 570)), (11566, integer(1, 294)),
                ))
                turn_in(client, 5602, 64, 51, 153, level=2)

                exchange(client, 13032, position(aya_position))
                replies = exchange(client, 11257, integer(1, 5603))
                self.assertEqual(replies[11525], [{1: 5603, 2: 0, 3: 0, 4: 5}])
                clock[0] += 5
                self.assertEqual(self.take(client, 11525), {1: 5603, 2: 0, 3: 0, 4: 0})
                self.assertEqual(self.take(client, 11827), {1: 5603, 2: 0, 3: 2})
                turn_in(client, 5603, 43, 94, 222)
                complete_copy(client, 5604, 606, ((11637, integer(1, 1) + integer(2, 611)),))
                amber, = bag_items(turn_in(client, 5604, 93, 82, 356, level=3))
                self.assertEqual((amber[1], amber[3], amber[4]), (20136, 1, 1))
                replies = exchange(client, 10894, integer(1, 0) + integer(2, amber[2]) + integer(3, 1))
                self.assertEqual(replies[12299], [{1: role, 2: 14, 3: 91, 4: empty_item}])
                self.assertEqual(replies[12366], [{1: 14, 2: 0}])
                self.assertEqual(bag_items(replies), [empty_stack])

                exchange(client, 13032, position(forger_position))
                weapon = purchase(client, 8, 0, 1, 96568, 306)
                charm = purchase(client, 4, 4, 2, 6600, 286)
                replies = exchange(client, 11596, integer(1, 0) + integer(2, charm[2]))
                self.assertEqual(bag_items(replies), [empty_stack])
                self.assertEqual(replies[12432], [{1: role, 10: 288}])

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, level=3, class_id=592, config=config)
                replies = exchange(client, 10276, integer(1, 1))
                self.assertIn({1: role, 10: 288}, replies[12432])
                self.assertEqual([update[9] for update in replies[12432] if 9 in update], [82])
                self.assertEqual(bag_items(replies), [weapon])
                self.assertEqual(dict(scalar_fields(replies[10431][0][1]))[1], 91)
                self.assertEqual(replies[12366], [{1: 14, 2: 0}])

    def test_native_mission_silver_funds_shop_after_reconnect(self):
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(600, 602, (0, 0, 0), 1, 0),))
        quest = dict(LAB_QUEST, silver=29, items=[{"item_id": 6000, "quantity": 1}])
        mission = integer(1, quest["mission_id"])
        shop = {
            "shop_id": 91, "scene_class": 41, "npc_data_id": 602, "radius": 2,
            "starting_balances": {"0": 0},
            "offers": {"62": {"item_id": 6000, "buy_currency": 0, "buy_price": 20,
                              "sell_currency": 0, "sell_price": 3}},
        }
        options = dict(quest=quest, bag=HEALING_BAG, shop=shop, starting_stats=LAB_STARTING_STATS)
        buy = integer(1, 91) + integer(2, 62) + integer(3, 1)
        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuestSilver")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.assertEqual(self.take(client, 12432)[9], 0)
                self.take(client, 11306)
                client.send(12131, buy)
                self.flush_commands(client)

                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], quest["mission_id"], 1)
                client.send(13032, position((3, 0, 0)))
                self.assertEqual(self.take(client, 11827)[3], 2)
                client.send(13032, position(scene.spawn))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: quest["mission_id"], 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 7)
                self.assertEqual(self.take(client, 11468), {1: 7})
                saved_item = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual(saved_item[4], 1)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 29})
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: quest["mission_id"], 2: 0})
                self.flush_commands(client)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), saved_item)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 29})
                self.assertEqual(self.take(client, 12432)[9], 7)
                self.take(client, 11306)

                client.send(12131, buy)
                item = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual(item, dict(saved_item) | {4: 2})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 9})
                client.send(11596, integer(1, 0) + integer(2, saved_item[2]))
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[1], 2**64 - 1)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 15})

    def test_native_mission_silver_rolls_back_if_wallet_write_fails(self):
        """Keep the mission and all rewards unchanged when its wallet write fails."""
        scene = Scene(41, (0, 0, 0))
        quest = dict(LAB_QUEST, silver=47, skill_soul=20, items=[{"item_id": 6000, "quantity": 1}])
        mission = integer(1, quest["mission_id"])
        with self.serve(scene, quest=quest, bag=HEALING_BAG, starting_stats=LAB_STARTING_STATS) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "WalletRollback")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.assertEqual(self.take(client, 12432)[9], 0)
                self.take(client, 11306)
                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], quest["mission_id"], 1)
                client.send(13032, position((3, 0, 0)))
                self.assertEqual(self.take(client, 11827)[3], 2)
                client.send(13032, position(scene.spawn))
                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER reject_quest_silver BEFORE INSERT ON global_wallet
                        BEGIN SELECT RAISE(FAIL, 'test quest wallet write failure'); END
                    """)
                client.send(12895, mission)
                self.assertIsNone(client.receive())

            self.assertEqual(game.role("local", role)["experience"], 0)
            self.assertIsNone(game.role("local", role)["skill_soul"])
            with closing(web.connect()) as database:
                self.assertEqual(database.execute(
                    "SELECT stage FROM global_missions WHERE character_id = ?", (role,)
                ).fetchone()[0], 2)
                self.assertEqual(list(database.execute("SELECT item_id FROM global_bag WHERE character_id = ?", (role,))), [])
                self.assertEqual(list(database.execute("SELECT balance FROM global_wallet WHERE character_id = ?", (role,))), [])

    def test_mission_rewards_roll_back_if_experience_write_is_skipped(self):
        """Rollback one reward when either experience update leaves SQLite unchanged."""
        scene = Scene(41, (0, 0, 0))
        quest = dict(LAB_QUEST, experience=43, silver=47, skill_soul=20,
                     items=[{"item_id": 6000, "quantity": 1}])
        mission_id = quest["mission_id"]
        mission = integer(1, mission_id)
        options = dict(quest=quest, bag=HEALING_BAG, progression=EARLY_CONQUEST_PROGRESSION,
                       starting_stats=EARLY_CONQUEST_STARTING_STATS)

        for profession, expected_level, expected_exp in ((1, 1, 43), (4, 2, 2)):
            with self.subTest(profession=profession):
                self.database = self.directory / f"game-{profession}.sqlite3"
                with self.serve(scene, **options) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        role = self.create(client, "ExperienceRollback", profession=profession)
                        self.read_scene(client, role, class_id=scene.class_id)
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                        self.assertEqual(self.take(client, 12432)[9], 0)
                        self.take(client, 11306)
                        client.send(11257, mission)
                        self.assertEqual(self.take(client, 10482)[2], 1)
                        client.send(13032, position((3, 0, 0)))
                        self.assertEqual(self.take(client, 11827)[3], 2)
                        client.send(13032, position(scene.spawn))
                        with closing(web.connect()) as database:
                            database.execute("""
                                CREATE TRIGGER skip_experience BEFORE UPDATE OF experience ON global_role_stats
                                BEGIN SELECT RAISE(IGNORE); END
                            """)
                        client.send(12895, mission)
                        response = client.receive()

                    with closing(web.connect()) as database:
                        self.assertEqual(database.execute("SELECT stage FROM global_missions").fetchone()[0], 2)
                        self.assertEqual(tuple(database.execute(
                            "SELECT level, experience FROM global_role_stats"
                        ).fetchone()), (1, 0))
                        self.assertIsNone(database.execute("SELECT skill_soul FROM global_roles").fetchone()[0])
                        for table in ("global_bag", "global_wallet"):
                            self.assertIsNone(database.execute(f"SELECT 1 FROM {table}").fetchone())
                        database.execute("DROP TRIGGER skip_experience")
                    self.assertIsNone(response)

                with self.serve(scene, **options) as (web, game):
                    _, ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                        self.read_scene(client, role, class_id=scene.class_id)
                        client.send(10276, integer(1, 1))
                        self.take(client, 11606)
                        self.take(client, 12432)
                        self.assertEqual(self.take(client, 12432)[9], 0)
                        self.assert_mission_entry(self.take(client, 11306)[1], mission_id, 2)
                        client.send(12895, mission)
                        if expected_level == 2:
                            attributes = self.take(client, 12432)
                            self.assertEqual(self.take(client, 10716), {1: role, 20: 2})
                            self.assertEqual(self.take(client, 11468), {1: 43})
                        self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
                        if expected_level == 1:
                            attributes = self.take(client, 12432)
                            self.assertEqual(self.take(client, 11468), {1: 43})
                        self.assertEqual((attributes[9], attributes[15]), (expected_exp, 20))
                        item = dict(scalar_fields(self.take(client, 10408)[3]))
                        self.assertEqual((item[1], item[4]), (6000, 1))
                        self.assertEqual(self.take(client, 12432), {1: role, 10: 47})
                        client.send(12895, mission)
                        self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 0})
                        self.flush_commands(client)

    def test_native_mission_item_award_rolls_back_and_survives_restart(self):
        scene = Scene(41, (0.0, 0.0, 0.0))
        quest = dict(LAB_QUEST, mission_id=8189, items=[
            {"item_id": 70001, "quantity": 4}, {"item_id": 70002, "quantity": 1},
        ])
        mission_id = quest["mission_id"]
        mission = integer(1, mission_id)
        bag = {"slots": 2, "items": {
            "70001": {"max_stack": 5, "bound": True},
            "70002": {"max_stack": 1, "bound": False},
            "70003": {"max_stack": 1, "bound": False},
        }}
        options = dict(quest=quest, bag=bag, starting_stats=LAB_STARTING_STATS)
        capacity = {1: 0, 2: 2, 3: 0}

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LabBagPrize")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), capacity)
                self.assertEqual(self.take(client, 12432)[9], 0)
                self.take(client, 11306)
                self.assertTrue(game.grant_item("local", role, 70001, 1))
                first = self.take(client, 10408)
                first_guid = dict(scalar_fields(first[3]))[2]
                self.assertTrue(game.grant_item("local", role, 70003, 1))
                filler_guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)
                client.send(13032, position((3.0, 0.0, 0.0)))
                self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 2})
                client.send(13032, position(scene.spawn))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 0})
                self.flush_commands(client)
                self.assertEqual(game.role("local", role)["experience"], 0)
                with closing(web.connect()) as database, database:
                    self.assertEqual(database.execute("SELECT stage FROM global_missions").fetchone()[0], 2)
                    stacks = database.execute("SELECT slot, guid, quantity FROM global_bag ORDER BY slot")
                    self.assertEqual([tuple(stack) for stack in stacks], [(0, first_guid, 1), (1, filler_guid, 1)])
                    database.execute("DELETE FROM global_bag WHERE guid = ?", (filler_guid,))
                    database.execute("""
                        CREATE TRIGGER reject_reward_experience BEFORE UPDATE OF experience ON global_role_stats
                        BEGIN SELECT RAISE(FAIL, 'test reward write failure'); END
                    """)
                client.send(12895, mission)
                self.assertIsNone(client.receive())
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER reject_reward_experience")

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), capacity)
                self.assertEqual(self.take(client, 10408), first)
                self.assertEqual(self.take(client, 12432)[9], 0)
                self.assert_mission_entry(self.take(client, 11306)[1], mission_id, 2)
                events = Mock()
                with patch("global_game.record") as audit, patch("global_game.send_frame", wraps=send_frame) as packets:
                    events.attach_mock(audit, "record")
                    events.attach_mock(packets, "send")
                    client.send(12895, mission)
                    self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
                    self.assertEqual(self.take(client, 12432)[9], 7)
                    self.assertEqual(self.take(client, 11468), {1: 7})
                    updated, added = (self.take(client, 10408) for _ in range(2))
                self.assertEqual(events.mock_calls[0], call.record(
                    "game_mission_turned_in", role_id=role, mission_id=mission_id, npc_data_id=quest["npc"]["data_id"]))
                self.assertEqual([(fields[1], fields[2], fields[4]) for fields in (updated, added)],
                                 [(0, 0, 0), (0, 1, 0)])
                self.assertEqual(dict(scalar_fields(updated[3])), {1: 70001, 2: first_guid, 3: 1, 4: 5})
                added_stack = dict(scalar_fields(added[3]))
                self.assertGreater(added_stack[2], filler_guid)
                self.assertEqual(added_stack, {1: 70002, 2: added_stack[2], 3: 0, 4: 1})
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 0})
                self.flush_commands(client)

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 11606), capacity)
                self.assertEqual([self.take(client, 10408) for _ in range(2)], [updated, added])
                self.assertEqual(self.take(client, 12432)[9], 7)
                word, bit = divmod(mission_id, 32)
                snapshot = self.take(client, 11306, repeated=True)
                self.assertEqual(snapshot, [(2, 1 << bit if index == word else 0) for index in range(256)])
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 0})
                self.flush_commands(client)

    def test_native_mission_interaction_requires_valid_confirmation_and_persists(self):
        profile = Path(__file__).with_name("mission_profiles") / "interaction.json"
        quest = json.loads(profile.read_text(encoding="utf-8"))
        scene = Scene(quest["scene_class"], (0.0, 0.0, 0.0))
        mission_id = quest["mission_id"]
        mission = integer(1, mission_id)
        completion = mission + integer(2, 0) + integer(3, 2)

        with self.serve(scene, quest=quest) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LabInteraction")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.take(client, 11306)
                client.send(13032, position(quest["action"]["position"]))
                client.send(12040, completion)
                self.flush_commands(client)
                client.send(13032, position(scene.spawn))
                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)

                client.send(13032, position((3.0, 0.5, 0.0)))
                client.send(12040, completion)
                self.flush_commands(client)
                client.send(13032, position(quest["action"]["position"]))
                for invalid in (
                    mission + integer(2, 1) + integer(3, 2),
                    mission + integer(2, 0) + integer(3, 1),
                    completion + integer(2, 0),
                    completion[:-1],
                ):
                    client.send(12040, invalid)
                self.flush_commands(client)
                client.send(12040, completion)
                self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 2})
                client.send(12040, completion)
                self.flush_commands(client)

        with self.serve(scene, quest=quest) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.assert_mission_entry(self.take(client, 11306)[1], mission_id, 2)
                client.send(13032, position(scene.spawn))
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
                self.flush_commands(client)

    def test_guard_clues_turn_in_credits_skill_soul_and_restores_it_after_restart(self):
        """Use the Guard route to collect Clues and restore the imported reward."""
        from build_global_quest_reward_profile import quest_profile_with_rewards

        guard = {"data_id": 5658, "position": [80.29, 323.63, 168.15], "radius": 2}
        track = {"position": [71.79, 321.86, 160.45], "radius": 2}
        clues = quest_profile_with_rewards(
            {"mission_id": 224, "scene_class": 11, "npc": guard, "turn_in_npc": track,
             "action": track | {"requires_interaction": True}},
            {224: {"m_BonusID": 224}},
            {224: {"m_Exp": 0, "m_Money": 75, "m_SkillSoul": 20, "m_ChoosedID": -1, "m_GoldIssueRandomId": 0,
                   "m_ProItemID": [-1], "m_ProNum": [-1], "m_ItemID": [-1], "m_ItemNum": [-1],
                   "m_ToolID": [-1], "m_ToolNum": [-1]}},
        )
        quests = [
            {"mission_id": 916, "scene_class": 11, "auto_accept_next": 257,
             "npc": {"data_id": 5657, "position": [120.64, 299.48, 72.14], "radius": 2},
             "turn_in_npc": {"data_id": 5841, "position": [87.26, 300.42, 83.02], "radius": 2},
             "action": {"complete_on_accept": True}},
            {"mission_id": 257, "scene_class": 11, "npc": None, "turn_in_npc": guard,
             "action": {"complete_on_accept": True}, "experience": 42, "silver": 60},
            clues | {"prerequisite_id": 257},
        ]
        serve = partial(self.serve, Scene(11, tuple(guard["position"])), quest=quests,
                        starting_stats=EARLY_CONQUEST_STARTING_STATS)
        commit_guard, accept_clues = integer(1, 257), integer(1, 224)
        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LabGuardClues", profession=4)
                self.read_scene(client, role)
                with closing(web.connect()) as database, database:
                    database.executemany("INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, ?, ?)",
                                         [(role, 916, 3), (role, 257, 2)])
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.take(client, 12432)
                self.assert_mission_entry(self.take(client, 11306)[1], 257, 2)
                client.send(11257, accept_clues)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(12895, commit_guard)
                self.assertEqual(self.take(client, 12550), {1: 257, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 42)
                self.assertEqual(self.take(client, 11468), {1: 42})
                self.assertEqual(self.take(client, 12432)[10], 60)
                client.send(11257, accept_clues)
                self.assert_mission_entry(self.take(client, 10482)[1], 224, 1)
                client.send(13032, position(track["position"]))
                client.send(12040, accept_clues + integer(2, 0) + integer(3, 2))
                self.assertEqual(self.take(client, 11827), {1: 224, 2: 0, 3: 2})
                client.send(12895, accept_clues)
                self.assertEqual(self.take(client, 12550), {1: 224, 2: 1})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 135, 15: 20})
                self.flush_commands(client)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.assertEqual(self.take(client, 12432)[10], 135)
                self.assertEqual(self.take(client, 12432)[15], 20)
                done = [value for tag, value in self.take(client, 11306, repeated=True) if tag == 2]
                self.assertTrue(done[224 // 32] & (1 << (224 % 32)))
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[113], 20)
                client.send(12895, accept_clues)
                self.assertEqual(self.take(client, 12550), {1: 224, 2: 0})
                self.flush_commands(client)

    def test_lost_sword_follow_up_and_mirage_stone_survive_restart(self):
        """Finish the Lost Sword lab chain over TCP and restore its single reward."""
        profile = Path(__file__).with_name("mission_profiles") / "lab-global-17990-lost-sword.json"
        quests = json.loads(profile.read_text(encoding="utf-8"))
        sword = tuple(quests[1]["action"]["position"])
        ford = tuple(quests[1]["npc"]["position"])
        scene = Scene(11, sword)
        bag = {"slots": 1, "items": {"2000": {"max_stack": 9999, "bound": True}}}
        serve = partial(self.serve, scene, quest=quests, bag=bag, starting_stats=LAB_STARTING_STATS)
        find_sword, restore_sword, reward = (integer(1, mission) for mission in (2447, 2448, 2449))

        @contextmanager
        def login(web, game, role=None, *, has_award=False):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                if role is None:
                    role = self.create(client, "LabLostSword")
                else:
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                award = self.take(client, 10408) if has_award else None
                self.assertEqual(self.take(client, 12432)[9], 0)
                yield client, role, self.take(client, 11306), award

        with serve() as (web, game), login(web, game) as (client, role, missions, _):
            self.assertNotIn(1, missions)
            client.send(11257, find_sword)
            self.assert_mission_entry(self.take(client, 10482)[1], 2447, 1)
            client.send(13032, position(ford))
            self.assertEqual(self.take(client, 11827), {1: 2447, 2: 0, 3: 2})
            client.send(11257, restore_sword)
            self.assertEqual(self.take(client, 10482), {2: 0})
            client.send(12895, reward)
            self.assertEqual(self.take(client, 12550), {1: 2449, 2: 0})
            client.send(12895, find_sword)
            self.assertEqual(self.take(client, 12550), {1: 2447, 2: 1})
            client.send(11257, restore_sword)
            self.assert_mission_entry(self.take(client, 10482)[1], 2448, 1)
            client.send(13032, position(sword))
            client.send(12040, restore_sword + integer(2, 0) + integer(3, 2))
            self.assertEqual(self.take(client, 11827), {1: 2448, 2: 0, 3: 2})
            client.send(12895, restore_sword)
            self.assert_mission_entry(self.take(client, 10482)[1], 2449, 1)
            self.assertEqual(self.take(client, 12550), {1: 2448, 2: 1})
            self.flush_commands(client)

        with serve() as (web, game), login(web, game, role) as (client, _, missions, _):
            self.assert_mission_entry(missions[1], 2449, 1)
            client.send(12895, reward)
            self.assertEqual(self.take(client, 12550), {1: 2449, 2: 0})
            client.send(13032, position(ford))
            self.assertEqual(self.take(client, 11827), {1: 2449, 2: 0, 3: 2})
            client.send(12895, reward)
            self.assertEqual(self.take(client, 12550), {1: 2449, 2: 1})
            award = self.take(client, 10408)
            self.assertEqual((award[1], award[2], award[4]), (0, 0, 0))
            item = dict(scalar_fields(award[3]))
            self.assertEqual((item[1], item[3], item[4]), (2000, 1, 1))

        with serve() as (web, game), login(web, game, role, has_award=True) as (client, _, missions, saved):
            self.assertEqual(saved, award)
            self.assertNotIn(1, missions)
            client.send(12895, reward)
            self.assertEqual(self.take(client, 12550), {1: 2449, 2: 0})
            self.flush_commands(client)
            with closing(web.connect()) as database:
                self.assertEqual(dict(database.execute(
                    "SELECT mission_id, stage FROM global_missions WHERE character_id = ?", (role,)
                )), {2447: 3, 2448: 3, 2449: 3})
                self.assertEqual([tuple(row) for row in database.execute(
                    "SELECT item_id, guid, quantity FROM global_bag WHERE character_id = ?", (role,)
                )], [(2000, item[2], 1)])

    def test_tellus_client_action_requires_predecessor_profession_scene_and_confirmation(self):
        profile = Path(__file__).with_name("mission_profiles") / "global-17990-tellus-5605.json"
        quest = json.loads(profile.read_text(encoding="utf-8"))
        start = (143.0, 301.09, 146.88)
        objective = tuple(quest["action"]["position"])
        scene = Scene(592, start)
        other_scene = Scene(11, objective)
        npc = {"data_id": 22502, "position": list(start), "radius": 2}
        predecessor = {"scene_class": 592, "mission_id": 5604, "npc": npc,
                       "action": {"complete_on_accept": True}}
        ordinary = {"scene_class": 592, "mission_id": 5999, "npc": npc, "prerequisite_id": 5604,
                    "action": {"position": [165, 301.09, 146.88], "radius": 2}}
        options = dict(quest=[predecessor, quest, ordinary], extra_scenes=(other_scene,),
                       starting_stats=EARLY_CONQUEST_STARTING_STATS)
        mission = integer(1, 5605)
        previous = integer(1, 5604)
        completion = mission + integer(2, 0) + integer(3, 2)

        def acknowledge(client, *, include_missions=True):
            client.send(10276, integer(1, 1))
            self.take(client, 12432)
            self.take(client, 12432)
            if include_missions:
                self.take(client, 11306)

        def transfer(client, game, role, destination):
            self.assertTrue(game.transfer_role("local", role, destination))
            self.read_scene(client, role, class_id=destination, include_config=False)
            acknowledge(client, include_missions=False)

        def create(client, name, profession):
            self.take(client, 10003)
            role = self.create(client, name, profession=profession)
            self.read_scene(client, role, class_id=scene.class_id)
            acknowledge(client)
            return role

        def turn_in_predecessor(client):
            client.send(11257, previous)
            self.assert_mission_entry(self.take(client, 10482)[1], 5604, 1)
            self.assertEqual(self.take(client, 11827), {1: 5604, 2: 0, 3: 1})
            self.assertEqual(self.take(client, 11827), {1: 5604, 2: 0, 3: 2})
            client.send(11257, mission)
            self.assertEqual(self.take(client, 10482), {2: 0})
            client.send(12895, previous)
            self.assertEqual(self.take(client, 12550), {1: 5604, 2: 1})

        with self.serve(scene, **options) as (web, game):
            _, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                create(client, "AuraWrongProfession", 4)
                turn_in_predecessor(client)
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})

            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                role = create(client, "AuraOfArtifact", 9)
                turn_in_predecessor(client)
                transfer(client, game, role, other_scene.class_id)
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})
                transfer(client, game, role, scene.class_id)

                client.send(11257, mission)
                self.assert_mission_entry(self.take(client, 10482)[1], 5605, 1)
                self.assertEqual(self.take(client, 11827), {1: 5605, 2: 0, 3: 1})
                client.send(11257, mission)
                self.assertEqual(self.take(client, 10482), {2: 0})
                client.send(12040, completion)
                self.flush_commands(client)

                transfer(client, game, role, other_scene.class_id)
                client.send(12040, completion)
                self.flush_commands(client)
                transfer(client, game, role, scene.class_id)
                client.send(11257, integer(1, 5999))
                self.assert_mission_entry(self.take(client, 10482)[1], 5999, 1)
                client.send(13032, position(objective))
                client.send(12040, integer(1, 5999) + integer(2, 0) + integer(3, 2))
                client.send(12857, mission)
                self.flush_commands(client)
                client.send(12040, completion)
                self.assertEqual(self.take(client, 11827), {1: 5605, 2: 0, 3: 2})
                client.send(12040, completion)
                self.flush_commands(client)

                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 5605, 2: 1})
                self.assertEqual(self.take(client, 12432)[9], 93)
                self.assertEqual(self.take(client, 11468), {1: 93})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 134})
                client.send(12895, mission)
                self.assertEqual(self.take(client, 12550), {1: 5605, 2: 0})
                self.flush_commands(client)

            with closing(web.connect()) as database:
                self.assertEqual(dict(database.execute(
                    "SELECT mission_id, stage FROM global_missions WHERE character_id = ?", (role,)
                )), {5604: 3, 5605: 3, 5999: 1})
                self.assertEqual(database.execute(
                    "SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0", (role,)
                ).fetchone()[0], 134)
            self.assertEqual(game.role("local", role)["experience"], 93)

    def assert_mission_entry(self, payload, mission_id, state, *, count=0):
        fields = list(scalar_fields(payload))
        self.assertEqual(fields[:2], [(1, mission_id), (2, 1)])
        self.assertEqual([field for field, _ in fields[2:]], [3] * 3)
        for (_, target), target_state, amount in zip(fields[2:], (state, 0, 0), (count, 0, 0)):
            self.assertEqual(list(scalar_fields(target)), [(1, target_state), (2, amount)] + [(2, 0)] * 4)

    def test_personal_chat_echoes_server_identities_only_to_the_two_ready_roles(self):
        third_key = "third-account-key-for-personal-chat"
        accounts = ACCOUNTS | {"third": third_key}
        destination = Scene(12, (218, 353, 265))
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(extra_scenes=(destination,), accounts=accounts, game_factory=factory) as (web, game):
            tickets = [self.ticket(web, key)[1] for key in (TEST_KEY, OTHER_KEY, third_key)]
            with (self.connect(game, tickets[0]) as a, self.connect(game, tickets[1]) as b,
                  self.connect(game, tickets[2]) as c):
                roles = []
                for client, name, profession in ((a, "WhisperA", 4), (b, "WhisperB", 1), (c, "ObserverC", 1)):
                    self.take(client, 10003)
                    roles.append(self.create(client, name, profession=profession))
                    self.read_scene(client, roles[-1])
                role_a, role_b, role_c = roles

                a.send(10276, integer(1, 1))
                a.send(10371, text(1, "Not ready") + integer(2, role_b))
                b.send(10371, text(1, "Sender not ready") + integer(2, role_a))
                self.flush_commands(a)
                self.flush_commands(b)
                for client in (b, c):
                    client.send(10276, integer(1, 1))
                for client, role in zip((a, b, c), roles):
                    self.assertEqual({self.take(client, 12507)[4] for _ in range(2)}, set(roles) - {role})

                a.send(10371, text(1, "Привет") + integer(2, role_b) + integer(5, 41))
                expected = {1: role_a, 2: b"WhisperA", 4: 4, 5: 0, 11: role_b, 12: b"WhisperB",
                            21: "Привет".encode()}
                for client in (a, b):
                    self.assertEqual(self.take(client, 10557), expected)
                self.flush_commands(c)

                self.assertTrue(game.transfer_role("second", role_b, destination.class_id))
                for client in (a, c):
                    self.assertEqual(self.take(client, 10528), {1: role_b})
                self.assertEqual({self.take(b, 10528)[1] for _ in range(2)}, {role_a, role_c})
                self.read_scene(b, role_b, class_id=12, include_config=False)
                b.send(10276, integer(1, 1))
                self.flush_commands(b)
                b.send(10371, text(1, "Reply") + integer(2, role_a))
                expected = {1: role_b, 2: b"WhisperB", 4: 1, 5: 0, 11: role_a, 12: b"WhisperA", 21: b"Reply"}
                for client in (b, a):
                    self.assertEqual(self.take(client, 10557), expected)
                self.flush_commands(c)

                for payload in (text(1, "Я" * 257) + integer(2, role_b),
                                text(1, "\n") + integer(2, role_b),
                                text(1, "Forged") + integer(2, role_b) + integer(11, role_c),
                                text(1, "Self") + integer(2, role_a)):
                    a.send(10371, payload)
                for client in (a, b, c):
                    self.flush_commands(client)

                account_b = web.account_for_session("second")
                with account_b.lock:
                    deadline = account_b.deadline
                    account_b.deadline = 0
                    try:
                        a.send(10371, text(1, "Expired session") + integer(2, role_b))
                        self.flush_commands(a)
                    finally:
                        account_b.deadline = deadline
                self.flush_commands(b)
                self.flush_commands(c)

    def test_personal_chat_discards_queued_stale_target_and_does_not_echo_failed_write(self):
        factory = partial(GlobalGameServer, scene_players=True)
        blocked, resume, rejected, fail_write = Event(), Event(), Event(), Event()
        with self.serve(game_factory=factory) as (web, game):
            _, ticket_a = self.ticket(web, TEST_KEY)
            _, ticket_b = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                self.take(a, 10003)
                self.take(b, 10003)
                role_a = self.create(a, "WhisperA")
                role_b = self.create(b, "WhisperB")
                self.read_scene(a, role_a)
                self.read_scene(b, role_b)
                for client in (a, b):
                    client.send(10276, integer(1, 1))
                self.assertEqual(self.take(a, 12507)[4], role_b)
                self.assertEqual(self.take(b, 12507)[4], role_a)
                receiver = game.active_handler(web.account_for_session("second"), role_b)

                def stall_and_reject(connection, message, body):
                    if connection is receiver.request and message == 2 and not blocked.is_set():
                        blocked.set()
                        if not resume.wait(5):
                            raise AssertionError("Blocked writer was never released")
                    if connection is receiver.request and message == 10557 and fail_write.is_set():
                        rejected.set()
                        raise OSError("test failed personal chat write")
                    send_frame(connection, message, body)

                with patch("global_game.send_frame", side_effect=stall_and_reject):
                    try:
                        b.send(1)
                        self.assertTrue(blocked.wait(2))
                        a.send(10371, text(1, "Queued before selection") + integer(2, role_b))
                        with receiver.scene_update_condition:
                            self.assertTrue(receiver.scene_update_condition.wait_for(
                                lambda: any(frame[0] == 10557 for frame in receiver.scene_replies), timeout=1,
                            ))
                        self.flush_commands(a)
                        b.send(10004, text(1, "WhisperAlt") + integer(2, 0) + integer(3, 1)
                               + integer(4, 17) + integer(5, 23) + integer(6, 31) + integer(7, 42) + integer(7, 131))
                        self.assertEqual(self.take(a, 10528), {1: role_b})
                        resume.set()
                        self.take(b, 2)
                        alternate = self.take(b, 10005)[5]
                        self.assertEqual(self.take(b, 10528), {1: role_a})
                        self.read_scene(b, alternate)
                        b.send(10276, integer(1, 1))
                        self.assertEqual(self.take(a, 12507)[4], alternate)
                        self.assertEqual(self.take(b, 12507)[4], role_a)
                        self.flush_commands(a)

                        a.send(10371, text(1, "Retired role") + integer(2, role_b))
                        self.flush_commands(a)
                        self.flush_commands(b)

                        fail_write.set()
                        a.send(10371, text(1, "Write failure") + integer(2, alternate))
                        self.assertTrue(rejected.wait(2))
                        self.assertIsNone(b.receive())
                        self.assertEqual(self.take(a, 10528), {1: alternate})
                        self.flush_commands(a)
                    finally:
                        resume.set()

    def test_personal_chat_rechecks_the_role_at_selection_ack_and_after_dequeue(self):
        self.check_addressed_chat_role_switch(10371, 10557)

    def test_tell_chat_rechecks_the_role_at_selection_ack_and_after_dequeue(self):
        self.check_addressed_chat_role_switch(10879, 12560)

    def check_addressed_chat_role_switch(self, request_opcode, delivery_opcode):
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(game_factory=factory) as (web, game):
            _, ticket_a = self.ticket(web, TEST_KEY)
            _, ticket_b = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                self.take(a, 10003)
                self.take(b, 10003)
                role_a = self.create(a, "WhisperA")
                role_b = self.create(b, "WhisperB")
                self.read_scene(a, role_a)
                self.read_scene(b, role_b)
                alternate = self.create(b, "WhisperAlt")
                self.read_scene(b, alternate)
                b.send(11271, integer(1, role_b))
                self.assertEqual(self.take(b, 12354), {1: 0, 2: role_b})
                self.read_scene(b, role_b)
                for client in (a, b):
                    client.send(10276, integer(1, 1))
                self.assertEqual(self.take(a, 12507)[4], role_b)
                self.assertEqual(self.take(b, 12507)[4], role_a)
                receiver = game.active_handler(web.account_for_session("second"), role_b)

                def send(content, role):
                    payload = (text(1, content) + integer(2, role) if request_opcode == 10371 else
                               text(1, content) + integer(2, 9) + integer(5, role) + text(6, "Recipient"))
                    a.send(request_opcode, payload)

                entered, attempted, resume_enter = Event(), Event(), Event()
                enter_scene = GameHandler.enter_scene
                deliver_addressed_chat = GameHandler.deliver_addressed_chat

                def pause_enter(handler, role, **kwargs):
                    if handler is receiver and role["id"] == alternate:
                        entered.set()
                        if not resume_enter.wait(5):
                            raise AssertionError("Paused scene entry was never released")
                    return enter_scene(handler, role, **kwargs)

                def observe_request(handler, *args, **kwargs):
                    deliver_addressed_chat(handler, *args, **kwargs)
                    attempted.set()

                with (patch.object(GameHandler, "enter_scene", pause_enter),
                      patch.object(GameHandler, "deliver_addressed_chat", observe_request)):
                    try:
                        b.send(11271, integer(1, alternate))
                        self.assertEqual(self.take(b, 12354), {1: 0, 2: alternate})
                        self.assertTrue(entered.wait(2))
                        send("After selection success", role_b)
                        self.assertTrue(attempted.wait(2))
                        receiver.reply(2, b"")
                        self.take(b, 2)
                    finally:
                        resume_enter.set()
                self.assertEqual(self.take(a, 10528), {1: role_b})
                self.assertEqual(self.take(b, 10528), {1: role_a})
                self.read_scene(b, alternate)
                b.send(10276, integer(1, 1))
                self.assertEqual(self.take(a, 12507)[4], alternate)
                self.assertEqual(self.take(b, 12507)[4], role_a)

                dequeued, resume_write = Event(), Event()
                blocks_private_chat = local_friends.blocks_private_chat

                def pause_validation(database, recipient_id, sender_id):
                    if recipient_id == alternate and current_thread() is receiver.scene_update_thread:
                        dequeued.set()
                        if not resume_write.wait(5):
                            raise AssertionError("Paused personal chat writer was never released")
                    return blocks_private_chat(database, recipient_id, sender_id)

                with patch.object(local_friends, "blocks_private_chat", pause_validation):
                    try:
                        send("Already dequeued", alternate)
                        self.assertTrue(dequeued.wait(2))
                        with receiver.scene_update_condition:
                            self.assertFalse(any(frame[0] == delivery_opcode for frame in receiver.scene_replies))
                        b.send(11271, integer(1, role_b))
                        self.assertEqual(self.take(a, 10528), {1: alternate})
                        resume_write.set()
                        self.assertEqual(self.take(b, 12354), {1: 0, 2: role_b})
                        self.assertEqual(self.take(b, 10528), {1: role_a})
                        self.read_scene(b, role_b)
                        self.flush_commands(a)
                        self.flush_commands(b)
                    finally:
                        resume_write.set()

    def test_tell_chat_reaches_only_its_two_ready_actors_and_echoes_after_write(self):
        third_key = "third-account-key-for-tell-chat-test"
        accounts = ACCOUNTS | {"third": third_key}
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(accounts=accounts, game_factory=factory, world_chat_cooldown=0) as (web, game):
            tickets = [self.ticket(web, key)[1] for key in (TEST_KEY, OTHER_KEY, third_key)]
            with (self.connect(game, tickets[0]) as a, self.connect(game, tickets[1]) as b,
                  self.connect(game, tickets[2]) as c):
                roles = []
                for client, name, profession in ((a, "TellA", 4), (b, "TellB", 1), (c, "TellObserver", 1)):
                    self.take(client, 10003)
                    roles.append(self.create(client, name, profession=profession))
                    self.read_scene(client, roles[-1], config={223: 1, 587: 0, 592: 0, 733: 0})
                role_a, role_b, role_c = roles

                def tell(content, recipient=role_b):
                    a.send(10879, text(1, content) + integer(2, 9) + integer(5, recipient) + text(6, "Untrusted"))

                a.send(10276, integer(1, 1))
                tell("Not ready")
                tell("No such role", role_c + 100)
                for client in (a, b, c):
                    self.flush_commands(client)
                for client in (b, c):
                    client.send(10276, integer(1, 1))
                for client, role in zip((a, b, c), roles):
                    self.assertEqual({self.take(client, 12507)[4] for _ in range(2)}, set(roles) - {role})

                receiver = game.active_handler(web.account_for_session("second"), role_b)
                writing, resume, rejected = Event(), Event(), Event()

                def write(connection, message, body):
                    if connection is receiver.request and message == 12560:
                        payload = dict(scalar_fields(xor_with_mask(body, SERVER_MASK)))
                        if payload[1] == b"Do not echo":
                            rejected.set()
                            raise OSError("test failed Tell write")
                        writing.set()
                        if not resume.wait(5):
                            raise AssertionError("Tell writer was never released")
                    send_frame(connection, message, body)

                with patch("global_game.send_frame", side_effect=write):
                    try:
                        tell("Привет")
                        self.assertTrue(writing.wait(2))
                        self.flush_commands(a)
                        self.flush_commands(c)
                        resume.set()
                        for client in (b, a):
                            delivery = self.take(client, 12560)
                            self.assertEqual(set(delivery), {1, 2, 5, 6})
                            self.assertEqual((delivery[1], delivery[2]), ("Привет".encode(), 9))
                            self.assertEqual(dict(scalar_fields(delivery[5])), {1: role_a, 2: b"TellA", 3: 4, 4: 0, 5: 1})
                            self.assertEqual(dict(scalar_fields(delivery[6])), {1: role_b, 2: b"TellB", 3: 1, 4: 0, 5: 1})
                        self.flush_commands(c)

                        tell("Do not echo")
                        self.assertTrue(rejected.wait(2))
                        self.assertIsNone(b.receive())
                        for client in (a, c):
                            self.assertEqual(self.take(client, 10528), {1: role_b})
                            self.flush_commands(client)
                    finally:
                        resume.set()

    def test_tell_delivered_before_sender_disconnect_is_delivered_again_on_explicit_repeat(self):
        """Lose the first echo after delivering the text, then retry from the same role."""
        marker = b"LabTellEchoLoss7"
        config = {223: 1, 587: 0, 592: 0, 733: 0}
        events = []
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(game_factory=factory, world_chat_cooldown=0) as (web, game):
            self.assertEqual((web.server_address[0], game.server_address[0]), ("127.0.0.1", "127.0.0.1"))
            _, sender_ticket = self.ticket(web, TEST_KEY)
            _, recipient_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, sender_ticket) as sender, self.connect(game, recipient_ticket) as recipient:
                self.take(sender, 10003)
                sender_id = self.create(sender, "Tell Echo Sender")
                self.read_scene(sender, sender_id, config=config)
                sender.send(10276, integer(1, 1))
                self.flush_commands(sender)
                self.take(recipient, 10003)
                recipient_id = self.create(recipient, "Tell Echo Receiver")
                self.read_scene(recipient, recipient_id, config=config)
                recipient.send(10276, integer(1, 1))
                self.assertEqual(self.take(sender, 12507)[4], recipient_id)
                self.assertEqual(self.take(recipient, 12507)[4], sender_id)
                sender_socket = game.active_handler(web.account_for_session("local"), sender_id).request
                recipient_socket = game.active_handler(web.account_for_session("second"), recipient_id).request
                attempt = (text(1, marker.decode()) + integer(2, 9) + integer(5, recipient_id)
                           + text(6, "Tell Echo Receiver"))

                def receive_tell(client):
                    reply = self.take(client, 12560)
                    self.assertEqual((reply[1], reply[2]), (marker, 9))
                    self.assertEqual(dict(scalar_fields(reply[5]))[1], sender_id)
                    self.assertEqual(dict(scalar_fields(reply[6]))[1], recipient_id)

                def write(connection, message, body):
                    send_frame(connection, message, body)
                    if message != 12560 or dict(scalar_fields(xor_with_mask(body, SERVER_MASK)))[1] != marker:
                        return
                    if connection is recipient_socket:
                        events.append("recipient_delivery")
                        if len(events) == 1:
                            sender_socket.shutdown(socket.SHUT_RDWR)
                            events.append("sender_disconnect")
                    else:
                        events.append("sender_echo")

                first_delivery = ["recipient_delivery", "sender_disconnect"]
                with patch("global_game.send_frame", side_effect=write):
                    sender.send(10879, attempt)
                    receive_tell(recipient)
                    self.assertIsNone(sender.receive_before_disconnect())
                    self.assertEqual(self.take(recipient, 10528), {1: sender_id})
                    self.assertEqual(events, first_delivery)

                    _, replacement_ticket = self.ticket(web, TEST_KEY)
                    with self.connect(game, replacement_ticket) as replacement:
                        self.take(replacement, 10003)
                        replacement.send(11271, integer(1, sender_id))
                        self.take(replacement, 12354)
                        self.read_scene(replacement, sender_id, config=config)
                        replacement.send(10276, integer(1, 1))
                        self.assertEqual(self.take(replacement, 12507)[4], recipient_id)
                        self.assertEqual(self.take(recipient, 12507)[4], sender_id)
                        self.flush_commands(replacement)
                        self.flush_commands(recipient)
                        self.assertEqual(events, first_delivery)
                        replacement.send(10879, attempt)
                        receive_tell(recipient)
                        receive_tell(replacement)
                        self.flush_commands(replacement)
                        self.flush_commands(recipient)
                        self.assertEqual(events, first_delivery + ["recipient_delivery", "sender_echo"])

    def test_friend_and_tell_keep_routes_separate_and_stop_on_disconnect(self):
        """Reject absent recipients and deliver a new send after the same role returns."""
        third_key = "third-account-key-for-addressed-chat-close"
        accounts = ACCOUNTS | {"third": third_key}
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(accounts=accounts, game_factory=factory, world_chat_cooldown=0) as (web, game):
            tickets = [self.ticket(web, key)[1] for key in (TEST_KEY, OTHER_KEY, third_key)]
            with (self.connect(game, tickets[0]) as a, self.connect(game, tickets[1]) as b,
                  self.connect(game, tickets[2]) as c):
                roles = []
                for client, name in ((a, "ChatSender"), (b, "ChatRecipient"), (c, "ChatObserver")):
                    self.take(client, 10003)
                    roles.append(self.create(client, name))
                    self.read_scene(client, roles[-1], config={223: 1, 587: 0, 592: 0, 733: 0})
                    client.send(10276, integer(1, 1))
                for client, role in zip((a, b, c), roles):
                    self.assertEqual({self.take(client, 12507)[4] for _ in range(2)}, set(roles) - {role})
                role_a, role_b, role_c = roles

                def send_both(content, recipient=role_b, name="ChatRecipient"):
                    """Send the same text through both locally supported private chats.

                    Args:
                        content: Text to send from the ready sender.
                        recipient: Identifier selected for the two messages.
                        name: Recipient label supplied by the sender.
                    """
                    a.send(10371, text(1, content) + integer(2, recipient))
                    a.send(10879, text(1, content) + integer(2, 9) + integer(5, recipient) + text(6, name))

                def receive_both(client, content):
                    """Verify distinct deliveries carrying the same server identities.

                    Args:
                        client: The recipient or the original sender waiting for an echo.
                        content: Expected text in both messages.
                    """
                    self.assertEqual(self.take(client, 10557), {
                        1: role_a, 2: b"ChatSender", 4: 1, 5: 0,
                        11: role_b, 12: b"ChatRecipient", 21: content.encode(),
                    })
                    tell = self.take(client, 12560)
                    self.assertEqual(set(tell), {1, 2, 5, 6})
                    self.assertEqual((tell[1], tell[2]), (content.encode(), 9))
                    self.assertEqual(dict(scalar_fields(tell[5])), {1: role_a, 2: b"ChatSender", 3: 1, 4: 0, 5: 1})
                    self.assertEqual(dict(scalar_fields(tell[6])), {1: role_b, 2: b"ChatRecipient", 3: 1, 4: 0, 5: 1})

                send_both("No such recipient", role_c + 100, "UnknownContact")
                for client in (a, b, c):
                    self.flush_commands(client)
                send_both("Same recipient")
                for client in (b, a):
                    receive_both(client, "Same recipient")
                for client in (a, b, c):
                    self.flush_commands(client)

                b.socket.shutdown(socket.SHUT_RDWR)
                for client in (a, c):
                    self.assertEqual(self.take(client, 10528), {1: role_b})
                offline_text = "After disconnect"
                send_both(offline_text)
                self.flush_commands(a)
                self.flush_commands(c)

                _, replacement_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, replacement_ticket) as replacement:
                    self.take(replacement, 10003)
                    replacement.send(11271, integer(1, role_b))
                    self.assertEqual(self.take(replacement, 12354), {1: 0, 2: role_b})
                    self.read_scene(replacement, role_b, config={223: 1, 587: 0, 592: 0, 733: 0})
                    replacement.send(10276, integer(1, 1))
                    self.assertEqual({self.take(replacement, 12507)[4] for _ in range(2)}, {role_a, role_c})
                    for client in (a, c):
                        self.assertEqual(self.take(client, 12507)[4], role_b)
                    self.flush_commands(replacement)

                    send_both(offline_text)
                    for client in (replacement, a):
                        receive_both(client, offline_text)
                    for client in (a, replacement, c):
                        self.flush_commands(client)

    def test_native_add_friend_persists_a_pending_request_and_notifies_only_its_recipient(self):
        """Keep an ordinary application pending and private across queued delivery."""
        third_key = "private-local-friend-application-test-key"
        accounts = ACCOUNTS | {"third": third_key}
        route = "/world/friends"

        def relationships(web, token, role):
            status, state = request(web.server_port, "POST", "/world/enter", token,
                                    {"character_id": role, "locale": "EN"})
            self.assertEqual(status, 200, state)
            status, state = request(web.server_port, "GET", route, token)
            self.assertEqual(status, 200, state)
            return state

        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(accounts=accounts, game_factory=factory) as (web, game), ExitStack() as stack:
            sessions = []
            for key, name, profession in zip((TEST_KEY, OTHER_KEY, third_key),
                                             ("InviteAuthor", "InviteRecipient", "InviteOther"), (4, 9, 1)):
                token, ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, name, profession=profession)
                self.read_scene(client, role)
                sessions.append((client, token, {"id": role, "name": name}))

            (a, owner, author), (b, recipient, contact), (c, other, outsider) = sessions
            empty = {"friends": [], "incoming": [], "outgoing": [], "blocked": []}
            ordinary = integer(1, contact["id"]) + integer(2, 0) + text(4, "") + integer(5, 1)
            a.send(12433, ordinary)
            self.flush_commands(a)
            a.send(10276, integer(1, 1))
            self.flush_commands(a)
            a.send(12433, ordinary)
            self.flush_commands(a)
            self.assertEqual(relationships(web, owner, author["id"]), empty)
            for index, (client, _, entry) in enumerate(sessions[1:], 1):
                client.send(10276, integer(1, 1))
                for peer, _, other_entry in sessions[:index]:
                    self.assertEqual(self.take(client, 12507)[4], other_entry["id"])
                    self.assertEqual(self.take(peer, 12507)[4], entry["id"])
                self.flush_commands(client)

            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_friend_request BEFORE INSERT ON local_friendships
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            a.send(12433, ordinary)
            self.flush_commands(a)
            self.flush_commands(b)
            self.assertEqual(relationships(web, recipient, contact["id"]), empty)
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_friend_request")

            a.send(12433, ordinary)
            self.flush_commands(a)
            b.send(1)
            (tag, info), = self.take(b, 10149).items()
            self.assertEqual(self.take(b, 2), {})
            self.assertEqual(tag, 1)
            self.assertEqual(dict(scalar_fields(info)),
                             {1: author["id"], 2: b"InviteAuthor", 3: 1, 4: 4, 12: 0, 18: integer(1, 0)})
            pending_in = empty | {"incoming": [author]}
            pending_out = empty | {"outgoing": [contact]}
            self.assertEqual(relationships(web, owner, author["id"]), pending_out)
            self.assertEqual(relationships(web, recipient, contact["id"]), pending_in)
            self.assertEqual(relationships(web, other, outsider["id"]), empty)

            for payload in (ordinary, ordinary + integer(2, 0), integer(1, outsider["id"]) + integer(2, 1),
                            integer(1, outsider["id"]) + integer(2, 0) + text(4, "custom message"),
                            integer(1, author["id"]) + integer(2, 0)):
                a.send(12433, payload)
            for client in (a, b, c):
                self.flush_commands(client)
            self.assertEqual(relationships(web, other, outsider["id"]), empty)

        with self.serve(accounts=accounts) as (web, _):
            for key, role, expected in ((TEST_KEY, author, pending_out), (OTHER_KEY, contact, pending_in)):
                token, _ = self.ticket(web, key)
                self.assertEqual(relationships(web, token, role["id"]), expected)

    def test_native_accept_friend_commits_once_and_updates_both_ready_roles(self):
        third_key = "third-account-key-for-friend-acceptance"
        accounts = ACCOUNTS | {"third": third_key}
        factory = partial(GlobalGameServer, scene_players=True)

        def verify_relationships(web, key, character_id, friend):
            token, _ = self.ticket(web, key)
            status, state = request(web.server_port, "POST", "/world/enter", token,
                                    {"character_id": character_id, "locale": "EN"})
            self.assertEqual(status, 200, state)
            status, state = request(web.server_port, "GET", "/world/friends", token)
            self.assertEqual(status, 200, state)
            self.assertEqual(state, {"friends": [friend], "incoming": [], "outgoing": [], "blocked": []})

        with self.serve(accounts=accounts, game_factory=factory) as (web, game), ExitStack() as stack:
            sessions = []
            for key, name in ((TEST_KEY, "AcceptSender"), (OTHER_KEY, "AcceptRecipient"),
                              (third_key, "AcceptOutsider")):
                _, ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, name, profession=4)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                for peer, entry in sessions:
                    self.assertEqual(self.take(client, 12507)[4], entry["id"])
                    self.assertEqual(self.take(peer, 12507)[4], role)
                self.flush_commands(client)
                sessions.append((client, {"id": role, "name": name}))

            (a, sender), (b, recipient), (c, _) = sessions
            a.send(12433, integer(1, recipient["id"]) + integer(2, 0))
            self.flush_commands(a)
            self.take(b, 10149)

            accept = integer(1, sender["id"]) + integer(2, 1) + text(4, "") + integer(5, 1)
            a.send(12433, integer(1, recipient["id"]) + integer(2, 1))
            c.send(12433, accept)
            for client in (a, b, c):
                self.flush_commands(client)

            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_friend_accept BEFORE UPDATE ON local_friendships
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            b.send(12433, accept)
            self.flush_commands(b)
            self.flush_commands(a)
            with closing(web.connect()) as database, database:
                (link,) = database.execute("SELECT sender_id, accepted FROM local_friendships").fetchall()
                self.assertEqual(tuple(link), (sender["id"], 0))
                database.execute("DROP TRIGGER skip_friend_accept")

            b.send(12433, accept)
            self.assertEqual(self.take(b, 11407), {1: sender["id"]})
            for client, mode, friend in ((b, 1, sender), (a, 3, recipient)):
                packet = self.take(client, 12714)
                self.assertEqual(packet[1], mode)
                self.assertEqual(dict(scalar_fields(packet[2])),
                                 {1: friend["id"], 2: friend["name"].encode(), 3: 1, 4: 4, 6: 1, 12: 0,
                                  18: integer(1, 0)})
            b.send(12433, accept)
            for client in (a, b, c):
                self.flush_commands(client)
            with closing(web.connect()) as database:
                (link,) = database.execute("SELECT sender_id, accepted FROM local_friendships").fetchall()
                self.assertEqual(tuple(link), (sender["id"], 1))

        with self.serve(accounts=accounts) as (web, _):
            verify_relationships(web, TEST_KEY, sender["id"], recipient)
            verify_relationships(web, OTHER_KEY, recipient["id"], sender)

    def test_native_friend_acceptance_skips_queued_updates_after_role_switch(self):
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(game_factory=factory) as (web, game):
            _, ticket_a = self.ticket(web, TEST_KEY)
            _, ticket_b = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                self.take(a, 10003)
                self.take(b, 10003)
                role_a = self.create(a, "QueuedInvite")
                role_b = self.create(b, "QueuedAccept")
                self.read_scene(a, role_a)
                self.read_scene(b, role_b)
                for client in (a, b):
                    client.send(10276, integer(1, 1))
                self.assertEqual(self.take(a, 12507)[4], role_b)
                self.assertEqual(self.take(b, 12507)[4], role_a)
                a.send(12433, integer(1, role_b) + integer(2, 0))
                self.take(b, 10149)

                receiver = game.active_handler(web.account_for_session("second"), role_b)
                paused, resume = Event(), Event()

                def pause_receiver(connection, message, body):
                    if connection is receiver.request and message == 2 and not paused.is_set():
                        paused.set()
                        if not resume.wait(5):
                            raise AssertionError("Paused friend update writer was never released")
                    send_frame(connection, message, body)

                with patch("global_game.send_frame", side_effect=pause_receiver):
                    try:
                        b.send(1)
                        self.assertTrue(paused.wait(2))
                        b.send(12433, integer(1, role_a) + integer(2, 1))
                        self.assertEqual(self.take(a, 12714)[1], 3)
                        b.send(10004, text(1, "QueuedAlternate") + integer(2, 0) + integer(3, 1)
                               + integer(4, 17) + integer(5, 23) + integer(6, 31) + integer(7, 42) + integer(7, 131))
                        update = self.take(a, 10889)
                        departed = dict(scalar_fields(update[2]))
                        self.assertEqual((update[1], departed[1], departed[6]), (0, role_b, 0))
                        self.assertEqual(self.take(a, 10528), {1: role_b})
                        resume.set()
                        self.take(b, 2)
                        alternate = self.take(b, 10005)[5]
                        self.assertEqual(self.take(b, 10528), {1: role_a})
                        self.read_scene(b, alternate)
                        self.flush_commands(b)
                    finally:
                        resume.set()

                with closing(web.connect()) as database:
                    (link,) = database.execute("SELECT first_id, second_id, accepted FROM local_friendships").fetchall()
                    self.assertEqual(tuple(link), (role_a, role_b, 1))

    def test_native_decline_friend_removes_only_the_recipients_pending_application(self):
        """Clear the addressed application after commit and preserve accepted friends."""
        third_key = "third-account-key-for-friend-decline"
        accounts = ACCOUNTS | {"third": third_key}
        factory = partial(GlobalGameServer, scene_players=True)

        def verify_links(web, expected):
            """Assert that the stored relationship rows match the expected pairs.

            Args:
                web: Local HTTP server providing the shared database connection.
                expected: Ordered pairs, sender IDs, and acceptance flags.
            """
            with closing(web.connect()) as database:
                rows = database.execute("""
                    SELECT first_id, second_id, sender_id, accepted FROM local_friendships
                    ORDER BY first_id, second_id
                """)
                self.assertEqual(list(map(tuple, rows)), expected)

        with self.serve(accounts=accounts, game_factory=factory) as (web, game), ExitStack() as stack:
            sessions = []
            for key, name in ((TEST_KEY, "DeclineSender"), (OTHER_KEY, "DeclineRecipient"),
                              (third_key, "DeclineOther")):
                _, ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, name, profession=4)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                for peer, peer_role in sessions:
                    self.assertEqual(self.take(client, 12507)[4], peer_role)
                    self.assertEqual(self.take(peer, 12507)[4], role)
                self.flush_commands(client)
                sessions.append((client, role))

            (a, sender), (b, recipient), (c, other) = sessions
            friend = (*sorted((sender, other)), sender, 1)
            pending = (*sorted((sender, recipient)), sender, 0)
            before = sorted([friend, pending])
            with closing(web.connect()) as database, database:
                database.execute("INSERT INTO local_friendships VALUES (?, ?, ?, ?)", friend)
            a.send(12433, integer(1, recipient) + integer(2, 0))
            self.take(b, 10149)

            decline = integer(1, sender) + integer(2, 2) + text(4, "") + integer(5, 1)
            a.send(12433, integer(1, recipient) + integer(2, 2))
            c.send(12433, integer(1, recipient) + integer(2, 2))
            c.send(12433, decline)
            for client in (a, b, c):
                self.flush_commands(client)
            verify_links(web, before)

            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_friend_decline BEFORE DELETE ON local_friendships
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            b.send(12433, decline)
            self.flush_commands(b)
            verify_links(web, before)
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_friend_decline")

            b.send(12433, decline)
            b.send(1)
            self.assertEqual(self.take_body(b, 11407), integer(1, sender))
            self.assertEqual(self.take_body(b, 2), b"")
            b.send(12433, decline)
            for client in (a, b, c):
                self.flush_commands(client)
            verify_links(web, [friend])

        with self.serve(accounts=accounts) as (web, _):
            verify_links(web, [friend])

    def test_native_friend_list_restores_the_selected_roles_confirmed_friends(self):
        """Send the role's complete friend list before acknowledging its scene."""
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                selected = self.create(client, "FriendListViewer", profession=4)
                self.read_scene(client, selected)
                client.send(1)
                self.assertEqual(self.take_body(client, 10615), b"")
                self.assertEqual(client.receive(), (2, b""))
                alternate = self.create(client, "FriendListEmpty", profession=4)
                self.read_scene(client, alternate)
            token, ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                accepted = self.create(client, "FriendListKnown", profession=4)
                self.read_scene(client, accepted)
                pending = self.create(client, "FriendListPending", profession=4)
                self.read_scene(client, pending)
            status, web_friend = request(web.server_port, "POST", "/characters", token, {"name": "FriendListWeb"})
            self.assertEqual(status, 201, web_friend)
            with closing(web.connect()) as database, database:
                database.executemany("INSERT INTO local_friendships VALUES (?, ?, ?, ?)",
                                     [(selected, accepted, selected, 1), (selected, pending, selected, 0),
                                      (selected, web_friend["id"], web_friend["id"], 1)])

        with self.serve(game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, selected))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: selected})
                self.read_scene(client, selected)
                client.send(1)
                friends = self.take(client, 10615, repeated=True)
                self.assertEqual([(tag, dict(scalar_fields(entry))) for tag, entry in friends], [
                    (1, {1: accepted, 2: b"FriendListKnown", 3: 1, 4: 4, 6: 0, 12: 0, 18: integer(1, 0)}),
                    (1, {1: web_friend["id"], 2: b"FriendListWeb", 6: 0, 18: integer(1, 0)}),
                ])
                self.assertEqual(client.receive(), (2, b""))
                client.send(10276, integer(1, 1))
                self.flush_commands(client)

                client.send(11271, integer(1, alternate))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: alternate})
                self.read_scene(client, alternate)
                self.assertEqual(self.take_body(client, 10615), b"")
                client.send(10276, integer(1, 1))
                client.send(1)
                self.assertEqual(client.receive(), (2, b""))

    def test_native_friend_list_reconciles_acceptance_during_scene_entry(self):
        """Deliver a friendship whose acceptance crosses the inviter's scene entry."""
        factory = partial(GlobalGameServer, scene_players=True)
        for commit_before_ack in (True, False):
            self.database = self.directory / f"friend-entry-{commit_before_ack}.sqlite3"
            with self.subTest(commit_before_ack=commit_before_ack), self.serve(game_factory=factory) as (web, game):
                _, ticket_a = self.ticket(web, TEST_KEY)
                _, ticket_b = self.ticket(web, OTHER_KEY)
                with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                    self.take(a, 10003)
                    self.take(b, 10003)
                    inviter = self.create(a, "EnteringInviter")
                    self.read_scene(a, inviter)
                    self.assertEqual(self.take_body(a, 10615), b"")
                    recipient = self.create(b, "ReadyRecipient")
                    self.read_scene(b, recipient)
                    b.send(10276, integer(1, 1))
                    self.flush_commands(b)
                    with closing(web.connect()) as database, database:
                        database.execute("INSERT INTO local_friendships VALUES (?, ?, ?, 0)",
                                         (*sorted((inviter, recipient)), inviter))

                    a.send(11271, integer(1, inviter))
                    self.assertEqual(self.take(a, 12354), {1: 0, 2: inviter})
                    self.read_scene(a, inviter)
                    self.assertEqual(self.take_body(a, 10615), b"")
                    accept = integer(1, inviter) + integer(2, 1)
                    if commit_before_ack:
                        b.send(12433, accept)
                        self.assertEqual(self.take(b, 11407), {1: inviter})
                        update = self.take(b, 12714)
                        self.assertEqual(update[1], 1)
                        self.assertEqual(dict(scalar_fields(update[2]))[6], 0)
                        self.flush_commands(b)
                        a.send(10276, integer(1, 1))
                        self.assertEqual(self.take(a, 12507)[4], recipient)
                        (tag, friend), = self.take(a, 10615, repeated=True)
                        fields = dict(scalar_fields(friend))
                        self.assertEqual((tag, fields[1], fields[6]), (1, recipient, 1))
                    else:
                        opened, resume = Event(), Event()
                        apply = local_friends.apply

                        def wait_before_write(*args):
                            """Pause the open acceptance transaction before committing its change.

                            Args:
                                *args: Arguments for the underlying relationship action.
                            """
                            opened.set()
                            self.assertTrue(resume.wait(3))
                            apply(*args)

                        with patch.object(local_friends, "apply", side_effect=wait_before_write):
                            b.send(12433, accept)
                            try:
                                self.assertTrue(opened.wait(3))
                                a.send(10276, integer(1, 1))
                                self.assertEqual(self.take(a, 12507)[4], recipient)
                                self.assertEqual(self.take(b, 12507)[4], inviter)
                                self.flush_commands(a)
                            finally:
                                resume.set()
                            self.assertEqual(self.take(b, 11407), {1: inviter})
                            self.assertEqual(self.take(b, 12714)[1], 1)
                            update = self.take(a, 12714)
                            self.assertEqual((update[1], dict(scalar_fields(update[2]))[1]), (3, recipient))
                    with closing(web.connect()) as database:
                        stored = database.execute("SELECT sender_id, accepted FROM local_friendships").fetchall()
                        self.assertEqual([tuple(link) for link in stored], [(inviter, 1)])
                    a.send(1)
                    self.assertEqual(a.receive(), (2, b""))

    def test_native_friend_presence_updates_observer_as_entry_refresh_completes(self):
        """Keep the last entry snapshot current while another friend enters."""
        factory = partial(GlobalGameServer, scene_players=True)
        paused, resume = Event(), Event()
        refresh = GameHandler.refresh_entry_friend_list

        def pause_after_refresh(handler):
            refresh(handler)
            if handler.role_id == observer_role:
                paused.set()
                self.assertTrue(resume.wait(5))

        with self.serve(game_factory=factory) as (web, game), ExitStack() as stack:
            game.next_heartbeat = float("inf")
            peers = []
            for key, name in ((TEST_KEY, "PresenceEntryObserver"), (OTHER_KEY, "PresenceEntryFriend")):
                _, ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, name)
                self.read_scene(client, role)
                self.assertEqual(self.take_body(client, 10615), b"")
                peers.append((client, role))
            (observer, observer_role), (friend, friend_role) = peers
            with closing(web.connect()) as database, database:
                database.execute("INSERT INTO local_friendships VALUES (?, ?, ?, 1)",
                                 (*sorted((observer_role, friend_role)), observer_role))

            with patch.object(GameHandler, "refresh_entry_friend_list", pause_after_refresh):
                observer.send(10276, integer(1, 1))
                try:
                    self.assertTrue(paused.wait(5))
                    snapshot = self.take(observer, 10615)
                    self.assertEqual(dict(scalar_fields(snapshot[1]))[6], 0)
                    friend.send(10276, integer(1, 1))
                    friend.send(1)
                    self.assertEqual({friend.receive()[0] for _ in range(3)}, {2, 10615, 12507})
                    self.assertIsNotNone(game.friend_presence_handler(friend_role))
                finally:
                    resume.set()
                observer.send(1)
                received = dict(observer.receive() for _ in range(2))
                self.assertEqual(set(received), {10889, 12507})
                update = dict(scalar_fields(received[10889]))
                self.assertEqual(dict(scalar_fields(update[2]))[6], 1)

    def test_native_friend_presence_notifies_connected_role_on_entry_and_disconnect(self):
        """Publish the current friend's presence without reconnecting the observer."""
        factory = partial(GlobalGameServer, scene_players=True)

        def verify_update(client, actor_message, role, online):
            """Check both the presence update and its accompanying scene notification.

            Args:
                client: Connected TCP client for the observing friend.
                actor_message: Scene packet for the appearance or departure.
                role: Character ID of the friend whose status changes.
                online: Expected wire value for the friend's presence.
            """
            frames = dict(client.receive() for _ in range(2))
            self.assertEqual(set(frames), {actor_message, 10889})
            update = dict(scalar_fields(frames[10889]))
            self.assertEqual(update[1], 0)
            friend = dict(scalar_fields(update[2]))
            self.assertEqual((friend[1], friend[2], friend[6]), (role, b"PresencePeer", online))

        with self.serve(game_factory=factory) as (web, game):
            game.next_heartbeat = float("inf")
            _, observer_ticket = self.ticket(web, TEST_KEY)
            _, friend_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, observer_ticket) as observer:
                self.take(observer, 10003)
                observer_role = self.create(observer, "PresenceObserver")
                self.read_scene(observer, observer_role)
                self.assertEqual(self.take_body(observer, 10615), b"")
                with self.connect(game, friend_ticket) as friend:
                    self.take(friend, 10003)
                    friend_role = self.create(friend, "PresencePeer")
                    self.read_scene(friend, friend_role)
                    self.assertEqual(self.take_body(friend, 10615), b"")
                    with closing(web.connect()) as database, database:
                        database.execute("INSERT INTO local_friendships VALUES (?, ?, ?, 1)",
                                         (*sorted((observer_role, friend_role)), observer_role))
                    observer.send(10276, integer(1, 1))
                    snapshot = self.take(observer, 10615)
                    self.assertEqual(dict(scalar_fields(snapshot[1]))[6], 0)
                    self.flush_commands(observer)

                    friend.send(10276, integer(1, 1))
                    self.assertEqual(self.take(friend, 12507)[4], observer_role)
                    snapshot = self.take(friend, 10615)
                    self.assertEqual(dict(scalar_fields(snapshot[1]))[6], 1)
                    verify_update(observer, 12507, friend_role, 1)
                verify_update(observer, 10528, friend_role, 0)

    def test_native_friend_acceptance_does_not_restore_stale_presence(self):
        """Keep the departure state when an inviter leaves during acceptance."""
        from global_game import friend_info

        factory = partial(GlobalGameServer, scene_players=True)
        selection_encoded, departure_started, resume = Event(), Event(), Event()
        original_presence = GameHandler.send_presence_update

        def pause_encoded_inviter(role, *, online=None):
            info = friend_info(role, online=online)
            if role["id"] == inviter_role and online:
                selection_encoded.set()
                self.assertTrue(resume.wait(5))
            return info

        def observe_departure(handler, observer_id, friend):
            if observer_id == acceptor_role and friend["id"] == inviter_role:
                departure_started.set()
            return original_presence(handler, observer_id, friend)

        with self.serve(game_factory=factory) as (web, game):
            game.next_heartbeat = float("inf")
            _, acceptor_ticket = self.ticket(web, TEST_KEY)
            _, inviter_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, acceptor_ticket) as acceptor:
                self.take(acceptor, 10003)
                acceptor_role = self.create(acceptor, "PresenceAcceptor")
                self.read_scene(acceptor, acceptor_role)
                self.assertEqual(self.take_body(acceptor, 10615), b"")
                acceptor.send(10276, integer(1, 1))
                self.flush_commands(acceptor)
                with patch("global_game.friend_info", pause_encoded_inviter), patch.object(
                    GameHandler, "send_presence_update", observe_departure,
                ):
                    try:
                        with self.connect(game, inviter_ticket) as inviter:
                            self.take(inviter, 10003)
                            inviter_role = self.create(inviter, "PresenceInviter")
                            self.read_scene(inviter, inviter_role)
                            self.assertEqual(self.take_body(inviter, 10615), b"")
                            inviter.send(10276, integer(1, 1))
                            self.take(inviter, 12507)
                            self.take(acceptor, 12507)
                            self.flush_commands(inviter)
                            inviter.send(12433, integer(1, acceptor_role) + integer(2, 0))
                            self.take(acceptor, 10149)
                            acceptor.send(12433, integer(1, inviter_role) + integer(2, 1))
                            self.assertTrue(selection_encoded.wait(5))
                        self.assertTrue(departure_started.wait(5))
                    finally:
                        resume.set()
                    acceptor.send(1)
                    frames = [acceptor.receive() for _ in range(5)]
                    self.assertEqual({message for message, _ in frames}, {2, 10528, 10889, 11407, 12714})
                    updates = [(message, dict(scalar_fields(dict(scalar_fields(body))[2]))[6])
                               for message, body in frames if message in (10889, 12714)]
                    self.assertEqual(updates[-1][1], 0, updates)

    def test_native_friend_removal_updates_both_scene_sessions_without_clearing_a_newer_friendship(self):
        """Deliver removal through the scene writer and preserve a restored friendship."""
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(game_factory=factory) as (web, game):
            game.next_heartbeat = float("inf")
            _, ticket_a = self.ticket(web, TEST_KEY)
            _, ticket_b = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                self.take(a, 10003)
                role_a = self.create(a, "RemovalSceneA")
                self.read_scene(a, role_a)
                self.assertEqual(self.take_body(a, 10615), b"")
                a.send(10276, integer(1, 1))
                self.flush_commands(a)
                self.take(b, 10003)
                role_b = self.create(b, "RemovalSceneB")
                self.read_scene(b, role_b)
                self.assertEqual(self.take_body(b, 10615), b"")
                b.send(10276, integer(1, 1))
                self.assertEqual(self.take(b, 12507)[4], role_a)
                self.assertEqual(self.take(a, 12507)[4], role_b)
                self.flush_commands(b)

                def restore_friendship():
                    with closing(web.connect()) as database, database:
                        database.execute("INSERT INTO local_friendships VALUES (?, ?, ?, 1)",
                                         (*sorted((role_a, role_b)), role_a))

                send_removal = GameHandler.send_friend_removal

                def restore_before_recipient_notice(handler, observer_id, friend_id):
                    if observer_id == role_b:
                        restore_friendship()
                    send_removal(handler, observer_id, friend_id)

                restore_friendship()
                with patch.object(GameHandler, "send_friend_removal", restore_before_recipient_notice):
                    a.send(12920, integer(1, role_b))
                    self.assertEqual(self.take(a, 10800), {1: role_b})
                    self.flush_commands(a)
                    self.flush_commands(b)

                a.send(12920, integer(1, role_b))
                self.assertEqual(self.take(a, 10800), {1: role_b})
                self.assertEqual(self.take(b, 10800), {1: role_a})
                self.flush_commands(a)
                self.flush_commands(b)

    def test_native_remove_friend_deletes_only_confirmed_relationship_and_survives_restart(self):
        """Verify native removal, rollback, and durable relationship state.

        Use the HTTP relationship view as an independent check of both roles.
        Exercise an unconfirmed request and a third role before committing the
        valid removal through the normal TCP session.
        """
        third_key = "third-account-key-for-friend-removal"
        accounts = ACCOUNTS | {"third": third_key}
        route = "/world/friends"

        def enter(web, token, role):
            status, state = request(web.server_port, "POST", "/world/enter", token,
                                    {"character_id": role, "locale": "EN"})
            self.assertEqual(status, 200, state)

        def relationships(web, token):
            status, state = request(web.server_port, "GET", route, token)
            self.assertEqual(status, 200, state)
            return state

        with self.serve(accounts=accounts) as (web, game):
            (owner, owner_ticket), (friend, friend_ticket), (third, third_ticket) = (
                self.ticket(web, key) for key in (TEST_KEY, OTHER_KEY, third_key)
            )
            with (self.connect(game, owner_ticket) as a, self.connect(game, friend_ticket) as b,
                  self.connect(game, third_ticket) as c):
                for client in (a, b, c):
                    self.take(client, 10003)
                role_a = self.create(a, "RemovalOwner")
                role_b = self.create(b, "RemovalFriend")
                role_c = self.create(c, "RemovalOther")
                for client, token, role in ((a, owner, role_a), (b, friend, role_b), (c, third, role_c)):
                    self.read_scene(client, role)
                    enter(web, token, role)
                    if client is not a:
                        client.send(10276, integer(1, 1))
                        self.flush_commands(client)

                for token, action, target in ((owner, "invite", role_b), (friend, "accept", role_a),
                                              (owner, "invite", role_c)):
                    status, state = request(web.server_port, "POST", route, token,
                                            {"action": action, "target": target})
                    self.assertEqual(status, 200, state)
                before = relationships(web, owner)

                a.send(12920, integer(1, role_b))
                self.flush_commands(a)
                a.send(10276, integer(1, 1))
                (tag, entry), = self.take(a, 10615, repeated=True)
                self.assertEqual((tag, dict(scalar_fields(entry))[1]), (1, role_b))
                self.flush_commands(a)
                update = self.take(b, 10889)
                arrived = dict(scalar_fields(update[2]))
                self.assertEqual((update[1], arrived[1], arrived[6]), (0, role_a, 1))

                c.send(12920, integer(1, role_b))
                self.flush_commands(c)
                for payload in (b"", b"\x08", integer(1, role_b) * 2, integer(1, 0), integer(1, 2**63),
                                integer(1, role_a), integer(1, role_c)):
                    with self.subTest(payload=payload):
                        a.send(12920, payload)
                        self.flush_commands(a)
                self.assertEqual(relationships(web, owner), before)

                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER reject_friend_removal BEFORE DELETE ON local_friendships
                        BEGIN SELECT RAISE(ABORT, 'test removal failure'); END
                    """)
                a.send(12920, integer(1, role_b))
                self.flush_commands(a)
                self.assertEqual(relationships(web, owner), before)
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER reject_friend_removal")

                a.send(12920, integer(1, role_b))
                a.send(1)
                self.assertEqual(self.take(a, 10800), {1: role_b})
                self.assertEqual(self.take(a, 2), {})
                b.send(1)
                self.assertEqual(self.take(b, 10800), {1: role_a})
                self.assertEqual(self.take(b, 2), {})
                a.send(12920, integer(1, role_b))
                self.flush_commands(a)
                after = before | {"friends": []}
                self.assertEqual(relationships(web, owner), after)
                self.assertEqual(relationships(web, friend)["friends"], [])

        with self.serve(accounts=accounts) as (web, game):
            for key, role in ((TEST_KEY, role_a), (OTHER_KEY, role_b)):
                token, ticket = self.ticket(web, key)
                enter(web, token, role)
                state = relationships(web, token)
                self.assertEqual(state["friends"], [])
                if role == role_a:
                    self.assertEqual(state, after)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, role))
                        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                        self.read_scene(client, role)
                        client.send(10276, integer(1, 1))
                        client.send(12920, integer(1, role_b))
                        self.flush_commands(client)

    def test_private_chat_block_persists_and_preserves_friendship(self):
        """Filter both private chat routes while keeping friendship and third-party chat."""
        third_key = "third-account-key-for-blocked-chat"
        accounts = ACCOUNTS | {"third": third_key}
        factory = partial(GlobalGameServer, scene_players=True)
        route = "/world/friends"
        names = ("ChatOwner", "BlockedContact", "OtherContact")
        roles = []

        def send_both(client, recipient, name, content):
            """Send a synthetic message through FriendChat and Tell.

            Args:
                client: Connected TCP client of the sender.
                recipient: Identifier of the addressed role.
                name: Name of the addressed role.
                content: Text to deliver through both channels.
            """
            client.send(10371, text(1, content) + integer(2, recipient))
            client.send(10879, text(1, content) + integer(2, 9) + integer(5, recipient) + text(6, name))

        def receive_both(client, sender, recipient, content):
            """Check identity and content for both addressed messages.

            Args:
                client: Connected TCP client expecting both messages.
                sender: Expected ID of the sending role.
                recipient: Expected ID of the addressed role.
                content: Expected text in each delivered message.
            """
            friend_chat = self.take(client, 10557)
            self.assertEqual((friend_chat[1], friend_chat[11], friend_chat[21]),
                             (sender, recipient, content.encode()))
            tell = self.take(client, 12560)
            self.assertEqual((dict(scalar_fields(tell[5]))[1], dict(scalar_fields(tell[6]))[1], tell[1]),
                             (sender, recipient, content.encode()))

        for restart in (False, True):
            with self.serve(accounts=accounts, game_factory=factory, world_chat_cooldown=0) as (web, game):
                (token_a, ticket_a), (token_b, ticket_b), (token_c, ticket_c) = (
                    self.ticket(web, key) for key in (TEST_KEY, OTHER_KEY, third_key)
                )
                with (self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b,
                      self.connect(game, ticket_c) as c):
                    for index, (client, token, name) in enumerate(zip((a, b, c), (token_a, token_b, token_c), names)):
                        self.take(client, 10003)
                        if restart:
                            client.send(11271, integer(1, roles[index]))
                            self.assertEqual(self.take(client, 12354), {1: 0, 2: roles[index]})
                        else:
                            roles.append(self.create(client, name))
                        self.read_scene(client, roles[index], config={223: 1, 587: 0, 592: 0, 733: 0})
                        snapshot = self.take(client, 10615, repeated=True)
                        friends = []
                        for tag, entry in snapshot:
                            fields = dict(scalar_fields(entry))
                            friends.append((tag, fields[1], fields[6]))
                        expected_friends = [(1, roles[1 - index], index)] if restart and index < 2 else []
                        self.assertEqual(friends, expected_friends)
                        status, _ = request(web.server_port, "POST", "/world/enter", token,
                                            {"character_id": roles[index], "locale": "EN"})
                        self.assertEqual(status, 200)
                        client.send(10276, integer(1, 1))
                        self.assertEqual({self.take(client, 12507)[4] for _ in range(index)}, set(roles[:index]))
                        self.flush_commands(client)
                        for previous in (a, b, c)[:index]:
                            self.assertEqual(self.take(previous, 12507)[4], roles[index])
                            if restart and index == 1:
                                update = self.take(previous, 10889)
                                arrived = dict(scalar_fields(update[2]))
                                self.assertEqual((update[1], arrived[1], arrived[6]), (0, roles[index], 1))

                    role_a, role_b, role_c = roles
                    owner, contact = {"id": role_a, "name": names[0]}, {"id": role_b, "name": names[1]}
                    if not restart:
                        for token, action, target in ((token_a, "invite", role_b), (token_b, "accept", role_a),
                                                      (token_a, "block", role_b), (token_a, "block", role_b)):
                            status, result = request(web.server_port, "POST", route, token,
                                                     {"action": action, "target": target})
                            self.assertEqual(status, 200, result)
                    for token, friend, blocked in ((token_a, contact, [contact]), (token_b, owner, [])):
                        status, result = request(web.server_port, "GET", route, token)
                        self.assertEqual(status, 200)
                        self.assertEqual((result["friends"], result["blocked"]), ([friend], blocked))

                    send_both(b, role_a, names[0], "Filtered")
                    self.flush_commands(b)
                    send_both(c, role_a, names[0], "Allowed to owner")
                    receive_both(a, role_c, role_a, "Allowed to owner")
                    receive_both(c, role_c, role_a, "Allowed to owner")
                    send_both(c, role_b, names[1], "Allowed to contact")
                    receive_both(b, role_c, role_b, "Allowed to contact")
                    receive_both(c, role_c, role_b, "Allowed to contact")

                    if restart:
                        for _ in range(2):
                            status, result = request(web.server_port, "POST", route, token_a,
                                                     {"action": "unblock", "target": role_b})
                            self.assertEqual(status, 200)
                            self.assertEqual((result["friends"], result["blocked"]), ([contact], []))
                        send_both(b, role_a, names[0], "Restored")
                        receive_both(a, role_b, role_a, "Restored")
                        receive_both(b, role_b, role_a, "Restored")

    def test_personal_chat_stays_disabled_without_the_opt_in_writer(self):
        with self.serve() as (web, game):
            _, ticket_a = self.ticket(web, TEST_KEY)
            _, ticket_b = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                self.take(a, 10003)
                self.take(b, 10003)
                role_a = self.create(a, "QuietA")
                role_b = self.create(b, "QuietB")
                self.read_scene(a, role_a)
                self.read_scene(b, role_b)
                for client in (a, b):
                    client.send(10276, integer(1, 1))
                    self.flush_commands(client)
                a.send(10371, text(1, "Disabled") + integer(2, role_b))
                self.flush_commands(a)
                self.flush_commands(b)

    def test_native_duel_invites_require_consent_and_prepare_only_the_two_peers(self):
        third_key = "third-account-key-for-native-duel"
        accounts = ACCOUNTS | {"third": third_key}
        options = {"confirm_seconds": 12, "prepare_seconds": 3}
        profile = self.directory / "duel-scene.json"
        profile.write_text(json.dumps({"class_id": 11, "spawn": SPAWN, "duel": options}), encoding="utf-8")
        scene = load_scene(profile)
        remote = Scene(11, SPAWN, instance=2, duel=options)
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(scene, starting_stats=LAB_STARTING_STATS, game_factory=factory, accounts=accounts) as (web, game):
            clock = Mock(return_value=1000)
            web.clock = clock
            tickets = [self.ticket(web, key)[1] for key in (TEST_KEY, OTHER_KEY, third_key)]
            with (self.connect(game, tickets[0]) as challenger, self.connect(game, tickets[1]) as recipient,
                  self.connect(game, tickets[2]) as observer):
                peers = (challenger, recipient, observer)
                roles = []
                for client, name in zip(peers, ("Challenger", "Recipient", "Observer")):
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role, config={587: 0, 1492: 1, 1495: 15})
                    roles.append(role)
                first, second, third = roles

                def set_level(role, level):
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (level, role))

                for client in peers:
                    client.send(10276, integer(1, 1))
                    self.take(client, 12432)
                for client, role in zip(peers, roles):
                    self.assertEqual({self.take(client, 12507)[4] for _ in range(2)}, set(roles) - {role})

                def no_duel_update():
                    for client in peers:
                        self.flush_commands(client)

                ask = integer(1, second)
                accept = integer(1, 0)
                for role in roles:
                    set_level(role, 15)
                for role in (first, second):
                    set_level(role, 14)
                    challenger.send(10117, ask)
                    no_duel_update()
                    set_level(role, 15)
                for invalid in (b"", integer(1, first), integer(1, 9999), ask + ask):
                    challenger.send(10117, invalid)
                    no_duel_update()

                def invite(sender=challenger, inviter=first, name=b"Challenger"):
                    sender.send(10117, ask)
                    self.assertEqual(self.take(recipient, 11844), {1: inviter, 2: name, 3: 12})
                    no_duel_update()

                invite()
                observer.send(10117, ask)
                observer.send(12117, accept)
                challenger.send(12117, accept)
                recipient.send(12117, accept + integer(2, first))
                no_duel_update()
                recipient.send(12117, integer(1, 1))
                no_duel_update()

                with self.subTest("explicit refusal allows an immediate repeat"):
                    invite()
                    recipient.send(12117, integer(1, 1))
                    no_duel_update()

                with self.subTest("the expired dialog's timeout only clears its own slot"):
                    invite()
                    clock.return_value += options["confirm_seconds"]
                    observer.send(10117, ask)
                    self.flush_commands(observer)
                    no_duel_update()
                    recipient.send(12117, integer(1, 1))
                    no_duel_update()
                    invite(observer, third, b"Observer")
                    recipient.send(12117, accept)
                    for client, opponent in ((observer, second), (recipient, third)):
                        self.assertEqual(self.take(client, 10351), {1: 0, 2: opponent, 3: clock.return_value + 3})
                    clock.return_value += options["prepare_seconds"]

                with self.subTest("a missing timeout reply does not keep the slot busy"):
                    invite()
                    clock.return_value += options["confirm_seconds"]
                    observer.send(10117, ask)
                    self.flush_commands(observer)
                    no_duel_update()
                    clock.return_value += 2
                    invite(observer, third, b"Observer")
                    recipient.send(12117, integer(1, 1))
                    no_duel_update()

                invite()
                clock.return_value += options["confirm_seconds"]
                recipient.send(12117, accept)
                no_duel_update()

                invite()
                recipient.send(12117, accept)
                for client, opponent in ((challenger, second), (recipient, first)):
                    self.assertEqual(self.take(client, 10351), {1: 0, 2: opponent, 3: clock.return_value + 3})
                observer.send(10117, ask)
                recipient.send(12117, accept)
                no_duel_update()

                clock.return_value += options["prepare_seconds"]
                invite()
                owner = web.account_for_session("local")
                with owner.lock:
                    handler = game.active_handler(owner, first)
                    handler.enter_scene(game.role(owner.id, first), destination=remote)
                for client in (recipient, observer):
                    self.assertEqual(self.take(client, 10528), {1: first})
                self.assertEqual({self.take(challenger, 10528)[1] for _ in range(2)}, {second, third})
                self.read_scene(challenger, first, 15, include_config=False)
                challenger.send(10276, integer(1, 1))
                self.take(challenger, 12432)
                observer.send(10117, ask)
                self.flush_commands(observer)
                no_duel_update()
                recipient.send(12117, accept)
                challenger.send(10117, ask)
                recipient.send(10117, integer(1, first))
                no_duel_update()
                invite(observer, third, b"Observer")
                recipient.send(12117, integer(1, 1))
                no_duel_update()
                recipient.send(10117, integer(1, third))
                self.assertEqual(self.take(observer, 11844), {1: second, 2: b"Recipient", 3: 12})
                observer.send(12117, integer(1, 1))
                no_duel_update()
                with closing(web.connect()) as database:
                    for role in roles:
                        self.assertEqual(tuple(database.execute("""
                            SELECT hp, experience FROM global_role_stats WHERE character_id = ?
                        """, (role,)).fetchone()), (49, 0))

    def test_native_team_invites_are_role_bound_and_refresh_both_rosters(self):
        """Verify role-bound invites and restore a rejoin whose reply was lost."""
        accounts = ACCOUNTS | {"observer": "third-account-test-key-for-native-protocol"}
        with self.serve(accounts=accounts, game_factory=partial(GlobalGameServer, scene_players=True)) as (web, game):
            now = 1000
            web.clock = lambda: now
            _, invitee_ticket = self.ticket(web, TEST_KEY)
            _, leader_ticket = self.ticket(web, OTHER_KEY)
            _, observer_ticket = self.ticket(web, accounts["observer"])
            with (self.connect(game, invitee_ticket) as invitee, self.connect(game, leader_ticket) as leader,
                  self.connect(game, observer_ticket) as observer):
                participants = (invitee, leader, observer)
                roles = []
                for index, (client, name) in enumerate(zip(participants, ("North", "West", "South"))):
                    self.take(client, 10003)
                    roles.append(self.create(client, name))
                    self.read_scene(client, roles[-1])
                    client.send(10276, integer(1, 1))
                    for peer, peer_id in zip(participants[:index], roles[:index]):
                        existing = self.take(client, 12507)
                        newcomer = self.take(peer, 12507)
                        self.assertEqual((existing[4], existing[35], existing[52]), (peer_id, 2**64 - 1, 2**64 - 1))
                        self.assertEqual((newcomer[4], newcomer[35], newcomer[52]),
                                         (roles[-1], 2**64 - 1, 2**64 - 1))
                    self.flush_commands(client)
                invitee_id, leader_id, _ = roles
                create_request = integer(1, 2**64 - 1) + integer(2, 2**64 - 1) + integer(3, 1) + integer(4, 60)
                leader.send(11649, create_request)
                solo = self.take(leader, 11665, repeated=True)
                self.assertEqual([value for field, value in solo if field == 5], [leader_id])
                leader.send(11649, create_request)
                self.assertEqual(self.take(leader, 11665, repeated=True), solo)
                invite_request = (integer(1, invitee_id) + integer(2, 2**64 - 1)
                                  + integer(3, 1) + integer(4, 60))

                def invite():
                    leader.send(11649, invite_request)
                    fields = self.take(invitee, 11422)
                    self.assertEqual((fields[1], fields[2], fields[4], fields[5]), (leader_id, b"West", 11, 1))
                    self.assertEqual((fields[8], fields[9]), (leader_id, b"West"))
                    self.flush_commands(leader)
                    self.flush_commands(observer)
                    return fields[3]

                def respond(client, sign, *, accept=True):
                    payload = (integer(1, int(accept)) + integer(2, 0) + integer(3, leader_id)
                               + text(4, "West") + integer(5, sign) + integer(6, 2**64 - 1) + integer(7, 0))
                    client.send(12720, payload)

                expired = invite()
                now += 30
                respond(invitee, expired)
                self.flush_commands(invitee)
                self.flush_commands(leader)

                declined = invite()
                respond(invitee, declined, accept=False)
                self.flush_commands(invitee)

                valid = invite()
                self.assertEqual(len({expired, declined, valid}), 3)
                respond(observer, valid)
                respond(invitee, declined)
                for client in participants:
                    self.flush_commands(client)

                respond(invitee, valid)
                roster = self.take(invitee, 11665, repeated=True)
                self.assertEqual(self.take(leader, 11665, repeated=True), roster)
                party_id = dict(roster)[1]
                self.assertEqual(party_id, dict(solo)[1])
                self.assertGreater(party_id, 0)
                self.assertEqual([value for field, value in roster if field == 5], [leader_id, invitee_id])
                self.assertEqual([value for field, value in roster if field == 6], [b"West", b"North"])
                self.assertEqual([value for field, value in roster if field == 16], [0, 0])
                self.assertEqual([value for field, value in roster if field == 20], [0, 0])
                for field in (21, 22):
                    self.assertEqual([value for tag, value in roster if tag == field], [0] * 6)
                self.assertEqual(self.take(invitee, 10936), {1: invitee_id, 2: party_id})
                self.flush_commands(observer)
                respond(invitee, valid)
                self.flush_commands(invitee)

                invitee.send(10775, integer(1, party_id))
                self.flush_commands(invitee)
                self.flush_commands(leader)
                invitee.send(10775)
                cleared = self.take(invitee, 11665, repeated=True)
                self.assertEqual(dict(cleared)[1], 2**64 - 1)
                for field in (21, 22):
                    self.assertEqual([value for tag, value in cleared if tag == field], [0] * 6)
                remaining = self.take(leader, 11665, repeated=True)
                self.assertEqual([value for field, value in remaining if field == 5], [leader_id])
                self.flush_commands(observer)
                with closing(web.connect()) as database:
                    self.assertEqual([row[0] for row in database.execute(
                        "SELECT character_id FROM party_members WHERE party_id = ?", (party_id,)
                    )], [leader_id])

                renewed_sign = invite()
                self.assertNotEqual(renewed_sign, valid)
                receiver = game.active_handler(web.account_for_session("local"), invitee_id)
                sending, resume = Event(), Event()
                write_frame = GameHandler.write_wire_frame

                def pause_rejoin_roster(handler, message, body):
                    if handler is receiver and message == 11665:
                        sending.set()
                        self.assertTrue(resume.wait(5))
                    write_frame(handler, message, body)

                with patch.object(GameHandler, "write_wire_frame", pause_rejoin_roster):
                    try:
                        respond(invitee, renewed_sign)
                        self.assertTrue(sending.wait(2))
                        self.assertEqual(self.take(leader, 11665, repeated=True), roster)
                        invitee.socket.shutdown(socket.SHUT_RDWR)
                        for client in (leader, observer):
                            self.assertEqual(self.take(client, 10528), {1: invitee_id})
                    finally:
                        resume.set()
                self.flush_commands(observer)

        with self.serve(accounts=accounts, game_factory=partial(GlobalGameServer, scene_players=True)) as (web, game):
            web.clock = lambda: now
            _, invitee_ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, invitee_ticket) as reconnected:
                self.take(reconnected, 10003)
                reconnected.send(11271, integer(1, invitee_id))
                self.assertEqual(self.take(reconnected, 12354)[1], 0)
                self.read_scene(reconnected, invitee_id)
                reconnected.send(10276, integer(1, 1))
                restored = self.take(reconnected, 11665, repeated=True)
                self.assertEqual(dict(restored)[1], party_id)
                self.assertEqual([value for field, value in restored if field == 5], [leader_id, invitee_id])
                self.assertEqual([value for field, value in restored if field == 16], [2, 0])
                respond(reconnected, renewed_sign)
                self.flush_commands(reconnected)
                with closing(web.connect()) as database:
                    self.assertEqual([tuple(row) for row in database.execute(
                        "SELECT character_id, party_id FROM party_members ORDER BY character_id"
                    )], [(invitee_id, party_id), (leader_id, party_id)])
                    self.assertEqual(database.execute(
                        "SELECT COUNT(*) FROM party_invites WHERE invitee_id = ?", (invitee_id,)
                    ).fetchone()[0], 0)

    def test_party_presence_refreshes_when_a_member_disconnects_and_reconnects(self):
        """Refresh party presence after closing a scene or reconnecting."""
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(game_factory=factory) as (web, game):
            _, leader_ticket = self.ticket(web, TEST_KEY)
            _, member_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, leader_ticket) as leader:
                self.take(leader, 10003)
                leader_id = self.create(leader, "PresenceLeader")
                self.read_scene(leader, leader_id)
                leader.send(10276, integer(1, 1))

                def check_roster(roster, states):
                    """Check the saved team ID, ordered roles, and their presence.

                    Args:
                        roster: Decoded fields of the team roster.
                        states: Expected presence values in roster order.
                    """
                    self.assertEqual(dict(roster)[1], party_id)
                    self.assertEqual([value for tag, value in roster if tag == 5], [leader_id, member_id])
                    self.assertEqual([value for tag, value in roster if tag == 16], states)

                def select_member(client):
                    """Reenter the member's scene and verify the restored party.

                    Args:
                        client: The connection selecting the party member.
                    """
                    client.send(11271, integer(1, member_id))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: member_id})
                    self.read_scene(client, member_id)
                    client.send(10276, integer(1, 1))
                    self.assertEqual(self.take(client, 12507)[4], leader_id)
                    check_roster(self.take(client, 11665, repeated=True), [0, 0])
                    check_roster(self.take_team_and_scene_update(leader, 12507, member_id), [0, 0])

                with self.connect(game, member_ticket) as member:
                    self.take(member, 10003)
                    member_id = self.create(member, "PresenceMember")
                    self.read_scene(member, member_id)
                    member.send(10276, integer(1, 1))
                    self.assertEqual(self.take(leader, 12507)[4], member_id)
                    self.assertEqual(self.take(member, 12507)[4], leader_id)

                    leader.send(11649, integer(1, member_id))
                    invitation = self.take(member, 11422)
                    member.send(12720, integer(1, 1) + integer(3, leader_id) + integer(5, invitation[3]))
                    roster = self.take(leader, 11665, repeated=True)
                    party_id = dict(roster)[1]
                    check_roster(roster, [0, 0])
                    self.assertEqual(self.take(member, 11665, repeated=True), roster)
                    self.assertEqual(self.take(member, 10936), {1: member_id, 2: party_id})

                    member.send(11386, integer(1, 2))
                    self.assertEqual(self.take(member, 12737), {1: 2})
                    check_roster(self.take_team_and_scene_update(leader, 10528, member_id), [0, 2])
                    select_member(member)

                check_roster(self.take_team_and_scene_update(leader, 10528, member_id), [0, 2])
                _, renewed_ticket = self.ticket(web, OTHER_KEY)
                with self.connect(game, renewed_ticket) as member:
                    self.take(member, 10003)
                    select_member(member)

    def test_leader_leave_rolls_back_if_successor_write_is_skipped(self):
        """Preserve the roster and pending invite until leadership can be transferred.

        Publish the unchanged roster with the departed leader marked offline.
        """
        accounts = ACCOUNTS | {"candidate": "third-account-test-key-for-leader-transfer"}
        serve = partial(self.serve, accounts=accounts, game_factory=partial(GlobalGameServer, scene_players=True))

        def invite(leader, candidate, candidate_id):
            """Send a native invitation and return its correlation fields."""
            leader.send(11649, integer(1, candidate_id) + integer(2, 2**64 - 1))
            return self.take(candidate, 11422)

        def roster(client):
            """Read the party and its ordered member IDs from the roster."""
            fields = self.take(client, 11665, repeated=True)
            return dict(fields)[1], [value for tag, value in fields if tag == 5]

        def saved(web, party_id):
            """Read the party, members and pending invites from SQLite."""
            with closing(web.connect()) as database:
                leader_id = database.execute("SELECT leader_id FROM parties WHERE id = ?", (party_id,)).fetchone()[0]
                member_ids = [row[0] for row in database.execute("""
                    SELECT character_id FROM party_members WHERE party_id = ? ORDER BY character_id
                """, (party_id,))]
                invites = [tuple(row) for row in database.execute("""
                    SELECT id, invitee_id, expires_at FROM party_invites WHERE party_id = ? ORDER BY id
                """, (party_id,))]
                return leader_id, member_ids, invites

        def select(client, role):
            """Enter the scene with a saved role."""
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role)
            client.send(10276, integer(1, 1))

        with serve() as (web, game):
            web.clock = lambda: 1000
            with (self.connect(game, self.ticket(web, TEST_KEY)[1]) as leader,
                  self.connect(game, self.ticket(web, OTHER_KEY)[1]) as member,
                  self.connect(game, self.ticket(web, accounts["candidate"])[1]) as candidate):
                participants = (leader, member, candidate)
                roles = []
                for index, (client, name) in enumerate(zip(participants, ("Captain", "Wing", "Candidate"))):
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.read_scene(client, role)
                    client.send(10276, integer(1, 1))
                    for peer, peer_id in zip(participants[:index], roles):
                        self.assertEqual(self.take(client, 12507)[4], peer_id)
                        self.assertEqual(self.take(peer, 12507)[4], role)
                    roles.append(role)
                    self.flush_commands(client)
                leader_id, member_id, candidate_id = roles
                offered = invite(leader, member, member_id)
                member.send(12720, integer(1, 1) + integer(3, leader_id) + integer(5, offered[3]))
                party_id, members = roster(member)
                self.assertEqual(members, [leader_id, member_id])
                self.assertEqual(roster(leader), (party_id, members))
                self.assertEqual(self.take(member, 10936), {1: member_id, 2: party_id})
                pending = invite(leader, candidate, candidate_id)
                original = (leader_id, members, [(pending[3], candidate_id, 1030)])
                self.assertEqual(saved(web, party_id), original)

                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER skip_party_leader BEFORE UPDATE OF leader_id ON parties
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                leader.send(10775)
                response = leader.receive()
                self.assertEqual((response[0] if response is not None else None, saved(web, party_id)),
                                 (None, original))
                departure = self.take_team_and_scene_update(member, 10528, leader_id)
                self.assertEqual(dict(departure)[1], party_id)
                self.assertEqual([value for field, value in departure if field == 5], members)
                self.assertEqual([value for field, value in departure if field == 16], [2, 0])
                self.flush_commands(member)
                with closing(web.connect()) as database:
                    database.execute("DROP TRIGGER skip_party_leader")

        with serve() as (web, game):
            web.clock = lambda: 1000
            with self.connect(game, self.ticket(web, TEST_KEY)[1]) as leader:
                select(leader, leader_id)
                self.assertEqual(roster(leader), (party_id, [leader_id, member_id]))
                self.assertEqual(saved(web, party_id), original)
                leader.send(10775)
                self.assertEqual(roster(leader), (2**64 - 1, []))
                leader.send(10775)
                self.flush_commands(leader)
            with self.connect(game, self.ticket(web, OTHER_KEY)[1]) as member:
                select(member, member_id)
                self.assertEqual(roster(member), (party_id, [member_id]))
            self.assertEqual(saved(web, party_id), (member_id, [member_id], []))

    def test_competing_team_invitations_settle_once_and_preserve_the_surviving_team(self):
        accounts = ACCOUNTS | {"third": "third-account-test-key-for-native-protocol"}
        run = partial(self.serve, accounts=accounts, game_factory=partial(GlobalGameServer, scene_players=True))
        no_team = 2**64 - 1

        def invite(client, target):
            client.send(11649, integer(1, target) + integer(2, no_team) + integer(3, 1) + integer(4, 60))

        def roster(client, members):
            fields = self.take(client, 11665, repeated=True)
            self.assertEqual([value for field, value in fields if field == 5], members)
            return dict(fields)[1]

        with run() as (web, game):
            web.clock = lambda: 1000
            _, invitee_ticket = self.ticket(web, TEST_KEY)
            _, first_ticket = self.ticket(web, OTHER_KEY)
            _, second_ticket = self.ticket(web, accounts["third"])
            with (self.connect(game, invitee_ticket) as invitee, self.connect(game, first_ticket) as first,
                  self.connect(game, second_ticket) as second):
                participants = (invitee, first, second)
                names = ("RaceTarget", "RaceNorth", "RaceSouth")
                roles = []
                for index, (client, name) in enumerate(zip(participants, names)):
                    self.take(client, 10003)
                    role = self.create(client, name)
                    roles.append(role)
                    self.read_scene(client, role)
                    client.send(10276, integer(1, 1))
                    for peer, peer_id in zip(participants[:index], roles[:index]):
                        self.assertEqual(self.take(client, 12507)[4], peer_id)
                        self.assertEqual(self.take(peer, 12507)[4], role)
                    self.flush_commands(client)
                target_id, first_id, second_id = roles
                names_by_role = dict(zip(roles, names))
                invite(first, no_team)
                winning_team = roster(first, [first_id])
                invite(second, no_team)
                losing_team = roster(second, [second_id])
                self.assertNotEqual(winning_team, losing_team)

                barrier = Barrier(2)

                def send_invite(client):
                    barrier.wait(timeout=3)
                    invite(client, target_id)

                with ThreadPoolExecutor(max_workers=2) as workers:
                    sends = [workers.submit(send_invite, client) for client in (first, second)]
                    for send in sends:
                        send.result(timeout=3)
                invitations = [self.take(invitee, 11422) for _ in range(2)]
                signs = {fields[1]: fields[3] for fields in invitations}
                self.assertEqual(set(signs), {first_id, second_id})
                self.assertNotEqual(signs[first_id], signs[second_id])

                def accept(inviter_id, sign):
                    invitee.send(12720, integer(1, 1) + integer(2, 0) + integer(3, inviter_id)
                                 + text(4, names_by_role[inviter_id]) + integer(5, sign)
                                 + integer(6, no_team) + integer(7, 0))

                accept(first_id, signs[second_id])
                for client in participants:
                    self.flush_commands(client)

                accept(first_id, signs[first_id])
                accept(first_id, signs[first_id])
                accept(second_id, signs[second_id])
                self.assertEqual(roster(invitee, [first_id, target_id]), winning_team)
                self.assertEqual(self.take(invitee, 10936), {1: target_id, 2: winning_team})
                self.assertEqual(roster(first, [first_id, target_id]), winning_team)
                for client in participants:
                    self.flush_commands(client)

                invitee.send(10775)
                self.assertEqual(roster(invitee, []), no_team)
                self.assertEqual(roster(first, [first_id]), winning_team)
                accept(second_id, signs[second_id])
                for client in participants:
                    self.flush_commands(client)

                invite(first, target_id)
                renewed = self.take(invitee, 11422)
                self.assertEqual(renewed[1], first_id)
                self.assertNotIn(renewed[3], signs.values())
                accept(first_id, renewed[3])
                self.assertEqual(roster(invitee, [first_id, target_id]), winning_team)
                self.assertEqual(self.take(invitee, 10936), {1: target_id, 2: winning_team})
                self.assertEqual(roster(first, [first_id, target_id]), winning_team)
                accept(first_id, signs[first_id])
                self.flush_commands(invitee)

                first.send(10775)
                self.assertEqual(roster(first, []), no_team)
                self.assertEqual(roster(invitee, [target_id]), winning_team)
                second.send(10775)
                self.assertEqual(roster(second, []), no_team)
                for client in participants:
                    self.flush_commands(client)

        with run() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as reconnected:
                self.take(reconnected, 10003)
                reconnected.send(11271, integer(1, target_id))
                self.assertEqual(self.take(reconnected, 12354), {1: 0, 2: target_id})
                self.read_scene(reconnected, target_id)
                reconnected.send(10276, integer(1, 1))
                self.assertEqual(roster(reconnected, [target_id]), winning_team)
                self.flush_commands(reconnected)
            with closing(web.connect()) as database:
                self.assertEqual([tuple(row) for row in database.execute("SELECT id, leader_id FROM parties")],
                                 [(winning_team, target_id)])
                self.assertEqual([tuple(row) for row in database.execute(
                    "SELECT party_id, character_id FROM party_members"
                )], [(winning_team, target_id)])

    def test_native_guild_chat_follows_local_membership_after_leaving_and_rejoining(self):
        """Use HTTP guild membership and exchange only ordinary Guild text over TCP."""
        third_key = "third-account-key-for-native-guild-chat"
        accounts = ACCOUNTS | {"third": third_key}
        factory = partial(GlobalGameServer, scene_players=True)
        channel = integer(2, 3)

        def guild_action(web, token, action, **fields):
            status, state = request(web.server_port, "POST", "/world/guild", token, {"action": action} | fields)
            self.assertEqual(status, 200, state)
            return state

        def exchange(client, content, actor, recipients):
            client.send(10879, text(1, content) + channel + integer(9, 41))
            client.send(1)
            for recipient in recipients:
                received = self.take(recipient, 12560)
                self.assertEqual(set(received), {1, 2, 5})
                self.assertEqual((received[1], received[2]), (content.encode(), 3))
                self.assertEqual(dict(scalar_fields(received[5])), actor)
            self.take(client, 2)

        with self.serve(accounts=accounts, game_factory=factory) as (web, game):
            (owner, ticket_a), (member, ticket_b), (other, ticket_c) = (
                self.ticket(web, key) for key in (TEST_KEY, OTHER_KEY, third_key)
            )
            with (self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b,
                  self.connect(game, ticket_c) as c):
                peers = (a, b, c)
                roles = []
                for index, (client, token, name) in enumerate(zip(
                        peers, (owner, member, other), ("GuildOwner", "GuildMember", "GuildOutsider"))):
                    self.take(client, 10003)
                    role = self.create(client, name, profession=4)
                    self.read_scene(client, role)
                    status, state = request(web.server_port, "POST", "/world/enter", token,
                                            {"character_id": role, "locale": "EN"})
                    self.assertEqual(status, 200, state)
                    client.send(10276, integer(1, 1))
                    for peer, peer_id in zip(peers[:index], roles):
                        self.assertEqual(self.take(client, 12507)[4], peer_id)
                        self.assertEqual(self.take(peer, 12507)[4], role)
                    self.flush_commands(client)
                    roles.append(role)
                owner_id, member_id, _ = roles
                owner_actor = {1: owner_id, 2: b"GuildOwner", 3: 4, 4: 0, 5: 1}
                member_actor = {1: member_id, 2: b"GuildMember", 3: 4, 4: 0, 5: 1}

                guild = guild_action(web, owner, "create", name="Guild Chat")["guild"]
                guild_id = guild["id"]
                guild_action(web, owner, "invite", target=member_id)
                b.send(10879, text(1, "Pending invitation") + channel)
                self.flush_commands(b)
                self.flush_commands(a)
                guild_action(web, member, "accept", guild_id=guild_id)

                exchange(a, "Привет гильдии", owner_actor, (a, b))
                exchange(b, "Reply to guild", member_actor, (b, a))
                self.flush_commands(c)
                c.send(10879, text(1, "Outsider") + channel)
                for payload in (text(1, "Spoofed address") + channel + integer(5, roles[2]),
                                text(1, "Spoofed guild") + channel + integer(7, guild_id),
                                text(1, "Voice") + channel + text(3, "recording"),
                                text(1, " ") + channel,
                                text(1, "x" * 513) + channel):
                    a.send(10879, payload)
                for client in (c, a, b):
                    self.flush_commands(client)

                delivery_waiting, release_delivery = Event(), Event()
                has_membership = game.has_guild_membership

                def pause_member_delivery(role_id, current_guild_id):
                    if role_id == member_id:
                        delivery_waiting.set()
                        release_delivery.wait(3)
                    return has_membership(role_id, current_guild_id)

                with patch.object(game, "has_guild_membership", pause_member_delivery):
                    try:
                        exchange(a, "Leave while queued", owner_actor, (a,))
                        self.assertTrue(delivery_waiting.wait(2))
                        guild_action(web, member, "leave")
                    finally:
                        release_delivery.set()
                    self.flush_commands(b)
                exchange(a, "Only the owner remains", owner_actor, (a,))
                self.flush_commands(b)
                b.send(10879, text(1, "Former member") + channel)
                for client in (b, a, c):
                    self.flush_commands(client)

                guild_action(web, owner, "invite", target=member_id)
                guild_action(web, member, "accept", guild_id=guild_id)
                exchange(b, "Back in the guild", member_actor, (b, a))
                self.flush_commands(c)

    def test_team_chat_follows_membership_through_leave_and_reentry(self):
        """Keep chat scoped to the roster through party leave and reconnect.

        Check that the retained member sees the roster's presence change before
        testing chat after the peer reconnects to the same party.
        """
        accounts = ACCOUNTS | {"third": "third-account-test-key-for-native-protocol"}
        factory = partial(GlobalGameServer, scene_players=True)
        no_team = 2**64 - 1
        party_channel = integer(2, 2)

        def roster(client, members):
            fields = self.take(client, 11665, repeated=True)
            self.assertEqual([value for field, value in fields if field == 5], members)
            return dict(fields)[1]

        def join(leader, member, leader_id, member_id):
            leader.send(11649, integer(1, member_id) + integer(2, no_team) + integer(3, 1) + integer(4, 60))
            invitation = self.take(member, 11422)
            self.assertEqual(invitation[1], leader_id)
            member.send(12720, integer(1, 1) + integer(3, leader_id) + integer(5, invitation[3]))
            team_id = roster(member, [leader_id, member_id])
            self.assertEqual(self.take(member, 10936), {1: member_id, 2: team_id})
            self.assertEqual(roster(leader, [leader_id, member_id]), team_id)
            return team_id

        def exchange(sender, actor, content, listeners, *, parameter=no_team):
            sender.send(10879, text(1, content) + party_channel + integer(7, parameter) + integer(9, 41))
            for listener in listeners:
                delivered = self.take(listener, 12560)
                self.assertEqual(set(delivered), {1, 2, 5})
                self.assertEqual((delivered[1], delivered[2]), (content.encode(), 2))
                self.assertEqual(dict(scalar_fields(delivered[5])), actor)
            for client in (*listeners, observer):
                self.flush_commands(client)

        with self.serve(accounts=accounts, game_factory=factory) as (web, game):
            _, east_ticket = self.ticket(web, TEST_KEY)
            _, west_ticket = self.ticket(web, OTHER_KEY)
            _, observer_ticket = self.ticket(web, accounts["third"])
            with self.connect(game, west_ticket) as west, self.connect(game, observer_ticket) as observer:
                with self.connect(game, east_ticket) as east:
                    participants = (east, west, observer)
                    roles = []
                    for index, (client, name, profession) in enumerate(zip(
                            participants, ("TeamEast", "TeamWest", "TeamObserver"), (4, 9, 1))):
                        self.take(client, 10003)
                        role = self.create(client, name, profession=profession)
                        roles.append(role)
                        self.read_scene(client, role)
                        client.send(10276, integer(1, 1))
                        for peer, peer_id in zip(participants[:index], roles[:index]):
                            self.assertEqual(self.take(client, 12507)[4], peer_id)
                            self.assertEqual(self.take(peer, 12507)[4], role)
                        self.flush_commands(client)
                    east_id, west_id, observer_id = roles
                    east_actor = {1: east_id, 2: b"TeamEast", 3: 4, 4: 0, 5: 1}
                    west_actor = {1: west_id, 2: b"TeamWest", 3: 9, 4: 0, 5: 1}

                    east.send(10879, text(1, "Before joining") + party_channel)
                    for client in participants:
                        self.flush_commands(client)
                    team_id = join(east, west, east_id, west_id)
                    exchange(east, east_actor, "Привет группе", (east, west), parameter=observer_id)
                    exchange(west, west_actor, "Принял", (west, east))

                    observer.send(10879, text(1, "Outsider") + party_channel + integer(7, team_id))
                    east.send(10879, text(1, "Addressed") + party_channel + integer(5, observer_id))
                    for client in participants:
                        self.flush_commands(client)

                    east.send(10775)
                    self.assertEqual(roster(east, []), no_team)
                    self.assertEqual(roster(west, [west_id]), team_id)
                    exchange(west, west_actor, "Solo leader", (west,))
                    east.send(10879, text(1, "After leaving") + party_channel + integer(7, team_id))
                    for client in participants:
                        self.flush_commands(client)
                    self.assertEqual(join(west, east, west_id, east_id), team_id)
                    exchange(west, west_actor, "Together again", (west, east))
                self.assertEqual(self.take(observer, 10528), {1: east_id})
                departure = self.take_team_and_scene_update(west, 10528, east_id)
                self.assertEqual(dict(departure)[1], team_id)
                self.assertEqual([value for field, value in departure if field == 5], [west_id, east_id])
                self.assertEqual([value for field, value in departure if field == 16], [0, 2])

                _, renewed_ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, renewed_ticket) as reconnected:
                    self.take(reconnected, 10003)
                    reconnected.send(11271, integer(1, east_id))
                    self.assertEqual(self.take(reconnected, 12354), {1: 0, 2: east_id})
                    self.read_scene(reconnected, east_id)
                    reconnected.send(10276, integer(1, 1))
                    for client, role in ((reconnected, west_id), (reconnected, observer_id), (observer, east_id)):
                        self.assertEqual(self.take(client, 12507)[4], role)
                    self.assertEqual(roster(reconnected, [west_id, east_id]), team_id)
                    arrival = self.take_team_and_scene_update(west, 12507, east_id)
                    self.assertEqual(dict(arrival)[1], team_id)
                    self.assertEqual([value for field, value in arrival if field == 5], [west_id, east_id])
                    self.assertEqual([value for field, value in arrival if field == 16], [0, 0])
                    exchange(reconnected, east_actor, "After reconnect", (reconnected, west))

    def test_chat_frame_entitlement_is_owned_timed_and_restored_per_role(self):
        """Use a real backpack item and validate the role's frame over TCP and SQLite."""
        bag = {"slots": 2, "items": {"142201": {"max_stack": 5, "bound": True}}, "chat_frame": True}
        config = {223: 1, 396: 1, 587: 0, 592: 0, 733: 0}
        now = 1_800_000_000
        expires = now + 604_800

        def snapshot(style=1, expiry=0, *, unlocked=False):
            fields = [(1, 0), (2, style), (3, 2**64 - 1), (3, 0), (3, expiry)] + [(3, 0)] * 61
            return fields + [(4, 1)] if unlocked else fields

        def enter(client, role, expected):
            self.read_scene(client, role, config=config)
            self.assertEqual(self.take(client, 10767, repeated=True), expected)
            client.send(10276, integer(1, 1))
            self.take(client, 11606)

        def speak(client, style, *listeners):
            client.send(10879, text(1, "Hello") + integer(2, 1) + integer(9, 3))
            for listener in (client, *listeners):
                self.assertEqual(self.take(listener, 12560)[9], style)

        with self.serve(bag=bag, world_chat_cooldown=0) as (web, game):
            _, ticket_a = self.ticket(web, TEST_KEY)
            _, ticket_b = self.ticket(web, OTHER_KEY)
            web.clock = lambda: now
            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                self.take(a, 10003)
                self.take(b, 10003)
                role_a = self.create(a, "FrameOwner")
                role_b = self.create(b, "OtherRole")
                enter(a, role_a, snapshot())
                enter(b, role_b, snapshot())
                for bad_choice in (integer(1, 0), integer(1, 2), integer(1, 3), integer(1, 4),
                                   integer(1, 3) + integer(1, 1), text(1, "3")):
                    a.send(11124, bad_choice)
                    self.flush_commands(a)
                speak(a, 1, b)

                self.assertTrue(game.grant_item("local", role_a, 142201, 2))
                guid = dict(scalar_fields(self.take(a, 10408)[3]))[2]
                item_request = integer(1, 0) + integer(2, guid)
                use = item_request + integer(3, 1)
                b.send(10894, use)
                self.flush_commands(b)
                a.send(10894, item_request + integer(3, 2))
                self.flush_commands(a)

                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER skip_frame_grant BEFORE INSERT ON global_chat_frames
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                    a.send(10894, use)
                    self.flush_commands(a)
                    self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid = ?",
                                                      (guid,)).fetchone()[0], 2)
                    database.execute("DROP TRIGGER skip_frame_grant")
                    database.execute("""
                        CREATE TRIGGER skip_frame_item BEFORE UPDATE OF quantity ON global_bag
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                    a.send(10894, use)
                    self.flush_commands(a)
                    self.assertIsNone(database.execute("SELECT 1 FROM global_chat_frames").fetchone())
                    database.execute("DROP TRIGGER skip_frame_item")

                a.send(10894, use)
                self.assertEqual(dict(scalar_fields(self.take(a, 10408)[3])), {1: 142201, 2: guid, 3: 1, 4: 1})
                self.assertEqual(self.take(a, 10767, repeated=True), snapshot(expiry=expires, unlocked=True))
                self.flush_commands(a)
                now += 1
                a.send(10894, use)
                self.flush_commands(a)
                with closing(web.connect()) as database:
                    self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid = ?",
                                                      (guid,)).fetchone()[0], 1)

                a.send(11124, integer(1, 3))
                self.assertEqual(self.take(a, 10767), {1: 1, 2: 3})
                speak(a, 3, b)
                b.send(11124, integer(1, 3))
                self.flush_commands(b)
                speak(b, 1, a)

                alternate = self.create(a, "FrameAlternate")
                enter(a, alternate, snapshot())
                self.assertEqual(dict(scalar_fields(self.take(a, 10408)[3]))[2], 0)
                speak(a, 1, b)

            _, ticket_a = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket_a) as a:
                self.take(a, 10003)
                a.send(11271, integer(1, role_a))
                self.assertEqual(self.take(a, 12354), {1: 0, 2: role_a})
                enter(a, role_a, snapshot(3, expires))
                self.assertEqual(dict(scalar_fields(self.take(a, 10408)[3]))[2], guid)
                a.send(11124, integer(1, 1))
                self.assertEqual(self.take(a, 10767), {1: 1, 2: 1})
                a.send(11124, integer(1, 3))
                self.assertEqual(self.take(a, 10767), {1: 1, 2: 3})
                now = expires
                speak(a, 1)

            _, ticket_a = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket_a) as a:
                self.take(a, 10003)
                a.send(11271, integer(1, role_a))
                self.assertEqual(self.take(a, 12354), {1: 0, 2: role_a})
                enter(a, role_a, snapshot(expiry=2**64 - 2))
                self.take(a, 10408)
                a.send(11124, integer(1, 3))
                self.flush_commands(a)
                speak(a, 1)
                a.send(10894, use)
                self.assertEqual(dict(scalar_fields(self.take(a, 10408)[3]))[2], 0)
                self.assertEqual(self.take(a, 10767, repeated=True), snapshot(expiry=expires + 604_800, unlocked=True))
                speak(a, 1)

    def test_table_backpack_checks_the_authored_chat_frame_item(self):
        """Use local table metadata for the frame effect's eligibility and level limits."""
        from global_item_data import backpack_from_tables

        selection = {"slots": 2, "items": {"142201": {"bound": True}}}
        (self.directory / "CommonItem_JD.txt").write_text(
            "Id\tMaxStackSize\tBindType\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
            "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\tIsCanBatchUse\n"
            "142201\t5\t1\t1\t2\t9\t-1\t0\t-1\t-1\t0\n", encoding="utf-8",
        )
        uses = self.directory / "UsableItem_JD.txt"
        header = "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
        uses.write_text(header + "142201\t352\t0\t1\t3\t604800\t-1\n", encoding="utf-8")
        bag = backpack_from_tables(self.directory, selection | {"chat_frame": True})
        self.assertTrue(bag.chat_frame)
        self.assertEqual((bag.items[142201].min_level, bag.items[142201].max_level), (2, 9))

        for style, duration, cooldown in ((4, 604_800, -1), (3, 10, -1), (3, 604_800, 42)):
            with self.subTest(style=style, duration=duration, cooldown=cooldown):
                uses.write_text(header + f"142201\t352\t0\t1\t{style}\t{duration}\t{cooldown}\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "chat frame unlock item"):
                    backpack_from_tables(self.directory, selection | {"chat_frame": True})
        self.assertFalse(backpack_from_tables(self.directory, selection).chat_frame)

    def test_world_chat_ignores_frame_actions_without_an_opted_in_backpack(self):
        """Keep the generic item and plain World behavior for an existing profile."""
        bag = {"slots": 2, "items": {"142201": {"max_stack": 5, "bound": True}}}
        with self.serve(bag=bag, world_chat_cooldown=0) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "PlainWorld")
                self.read_scene(client, role, config={223: 1, 587: 0, 592: 0, 733: 0})
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertTrue(game.grant_item("local", role, 142201, 1))
                guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                client.send(11124, integer(1, 3))
                client.send(10879, text(1, "Plain World") + integer(2, 1))
                self.assertNotIn(9, self.take(client, 12560))
                with closing(web.connect()) as database:
                    self.assertEqual(database.execute("SELECT quantity FROM global_bag WHERE guid = ?",
                                                      (guid,)).fetchone()[0], 1)
                    self.assertIsNone(database.execute(
                        "SELECT 1 FROM sqlite_schema WHERE name = 'global_chat_frames'",
                    ).fetchone())

    def test_world_chat_delivers_author_identity_to_ready_roles_without_peer_account_lock(self):
        config = {223: 1, 587: 0, 592: 0, 733: 0}
        world = integer(2, 1)
        with self.serve(world_chat_cooldown=0) as (web, game):
            _, ticket_a = self.ticket(web, TEST_KEY)
            _, ticket_b = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                self.take(a, 10003)
                self.take(b, 10003)
                role_a = self.create(a, "CourierA")
                role_b = self.create(b, "CourierB")
                self.read_scene(a, role_a, config=config)
                self.read_scene(b, role_b, config=config)
                a.send(10276, integer(1, 1))
                self.flush_commands(a)
                b.send(10879, text(1, "Not ready") + world)
                self.flush_commands(b)
                self.flush_commands(a)
                a.send(10879, text(1, "Ready") + world)
                self.assertEqual(self.take(a, 12560)[1], b"Ready")
                self.flush_commands(a)
                self.flush_commands(b)
                b.send(10276, integer(1, 1))
                self.flush_commands(b)

                alpha = "Условный сигнал"
                with web.account_for_session("second").lock:
                    a.send(10879, text(1, alpha) + world + integer(9, 41))
                    for client in (a, b):
                        message = self.take(client, 12560)
                        self.assertEqual((message[1], message[2], message[9]), (alpha.encode(), 1, 41))
                        actor = dict(scalar_fields(message[5]))
                        self.assertEqual(actor, {1: role_a, 2: b"CourierA", 3: 1, 4: 0, 5: 1})

                barrier = Barrier(2)

                def send(client, content):
                    barrier.wait(timeout=3)
                    client.send(10879, text(1, content) + world)

                with ThreadPoolExecutor(max_workers=2) as workers:
                    sends = (workers.submit(send, a, "Alpha"), workers.submit(send, b, "Bravo"))
                    for future in sends:
                        future.result()
                for client in (a, b):
                    received = {}
                    for _ in range(2):
                        message = self.take(client, 12560)
                        self.assertEqual(message[2], 1)
                        self.assertNotIn(9, message)
                        actor = dict(scalar_fields(message[5]))
                        received[message[1]] = (actor[1], actor[2])
                    self.assertEqual(received, {b"Alpha": (role_a, b"CourierA"), b"Bravo": (role_b, b"CourierB")})
                    self.flush_commands(client)

    def test_world_chat_waits_for_scene_ack_after_role_selection(self):
        """Keep the newly selected role out of World until it confirms the scene."""
        config = {223: 1, 587: 0, 592: 0, 733: 0}
        for scene_players in (False, True):
            with self.subTest(scene_players=scene_players):
                self.database = self.directory / f"world-role-switch-{scene_players}.sqlite3"
                factory = partial(GlobalGameServer, scene_players=scene_players)
                with self.serve(world_chat_cooldown=0, game_factory=factory) as (web, game):
                    _, sender_ticket = self.ticket(web, TEST_KEY)
                    _, reader_ticket = self.ticket(web, OTHER_KEY)
                    with self.connect(game, sender_ticket) as sender, self.connect(game, reader_ticket) as reader:
                        for client in (sender, reader):
                            self.take(client, 10003)
                        author = self.create(sender, "WorldSender")
                        known = self.create(reader, "OldWorldReader")
                        self.read_scene(sender, author, config=config)
                        self.read_scene(reader, known, config=config)
                        alternate = self.create(reader, "NewWorldReader")
                        self.read_scene(reader, alternate, config=config)
                        reader.send(11271, integer(1, known))
                        self.assertEqual(self.take(reader, 12354), {1: 0, 2: known})
                        self.read_scene(reader, known, config=config)
                        sender.send(10276, integer(1, 1))
                        self.flush_commands(sender)
                        reader.send(10276, integer(1, 1))
                        if scene_players:
                            self.assertEqual(self.take(sender, 12507)[4], known)
                            self.assertEqual(self.take(reader, 12507)[4], author)
                        self.flush_commands(reader)
                        reader.send(10879, text(1, "Known World author") + integer(2, 1))
                        for client in (sender, reader):
                            self.assertEqual(self.take(client, 12560)[1], b"Known World author")

                        for rejected in (0, author):
                            reader.send(11271, integer(1, rejected))
                            self.assertEqual(self.take(reader, 12354), {1: 1})
                        sender.send(11926, integer(1, known))
                        self.assertEqual(self.take(sender, 11820)[1], known)
                        sender.send(10879, text(1, "After rejected selection") + integer(2, 1))
                        for client in (sender, reader):
                            self.assertEqual(self.take(client, 12560)[1], b"After rejected selection")

                        handler = game.active_handler(web.account_for_session("second"), known)
                        entering, resume = Event(), Event()
                        enter_scene = GameHandler.enter_scene

                        def pause_entry(peer, role, **options):
                            if peer is handler and role["id"] == alternate:
                                entering.set()
                                self.assertTrue(resume.wait(5))
                            return enter_scene(peer, role, **options)

                        with patch.object(GameHandler, "enter_scene", pause_entry):
                            try:
                                reader.send(11271, integer(1, alternate))
                                self.assertEqual(self.take(reader, 12354), {1: 0, 2: alternate})
                                self.assertTrue(entering.wait(2))
                                if scene_players:
                                    self.assertEqual(self.take(sender, 10528), {1: known})
                                sender.send(11926, integer(1, known))
                                self.flush_commands(sender)
                                sender.send(10879, text(1, "During role selection") + integer(2, 1))
                                self.assertEqual(self.take(sender, 12560)[1], b"During role selection")
                                self.flush_commands(sender)
                                handler.reply(2, b"")
                                self.assertEqual(self.take(reader, 2), {})
                            finally:
                                resume.set()

                        if scene_players:
                            self.assertEqual(self.take(reader, 10528), {1: author})
                        self.read_scene(reader, alternate, config=config)
                        reader.send(10276, integer(1, 1))
                        if scene_players:
                            self.assertEqual(self.take(sender, 12507)[4], alternate)
                            self.assertEqual(self.take(reader, 12507)[4], author)
                        self.flush_commands(reader)
                        sender.send(11926, integer(1, alternate))
                        self.flush_commands(sender)
                        sender.send(10879, text(1, "After scene ack") + integer(2, 1))
                        for client in (sender, reader):
                            self.assertEqual(self.take(client, 12560)[1], b"After scene ack")
                        reader.send(10879, text(1, "New World author") + integer(2, 1))
                        for client in (sender, reader):
                            self.assertEqual(self.take(client, 12560)[1], b"New World author")
                        sender.send(11926, integer(1, alternate))
                        self.assertEqual(self.take(sender, 11820)[1], alternate)

    def test_chat_player_info_requires_ready_sessions_and_a_public_world_author(self):
        config = {223: 1, 587: 0, 592: 0, 733: 0}
        with self.serve(world_chat_cooldown=0) as (web, game):
            token_a, ticket_a = self.ticket(web, TEST_KEY)
            _, ticket_b = self.ticket(web, OTHER_KEY)
            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                self.take(a, 10003)
                self.take(b, 10003)
                author = self.create(a, "PublicAuthor")
                reader = self.create(b, "QuietReader")
                self.read_scene(a, author, config=config)
                self.read_scene(b, reader, config=config)

                a.send(10276, integer(1, 1))
                self.flush_commands(a)
                a.send(10879, text(1, "First message") + integer(2, 1))
                self.take(a, 12560)
                b.send(11926, integer(1, author))
                self.flush_commands(b)

                b.send(10276, integer(1, 1))
                self.flush_commands(b)
                a.send(10879, text(1, "Visible to both") + integer(2, 1))
                for client in (a, b):
                    message = self.take(client, 12560)
                    self.assertEqual(dict(scalar_fields(message[5]))[1], author)

                with web.account_for_session("local").lock:
                    b.send(11926, integer(1, author))
                    b.send(1)
                    no_group = 2**64 - 1
                    self.assertEqual(self.take(b, 11820), {
                        1: author, 2: no_group, 3: no_group, 4: 1,
                        13: no_group, 16: 1, 17: 1, 18: 1,
                    })
                    self.take(b, 2)

                for client, payload in (
                    (a, integer(1, reader)),
                    (b, integer(1, 10000)),
                    (b, integer(1, author) + integer(1, author)),
                    (b, text(1, str(author))),
                ):
                    with self.subTest(payload=payload):
                        client.send(11926, payload)
                        self.flush_commands(client)

                status, _ = request(web.server_port, "DELETE", "/session", token_a)
                self.assertEqual(status, 200)
                b.send(11926, integer(1, author))
                self.flush_commands(b)

    def test_world_chat_author_menu_reports_current_team_membership(self):
        """Use the author's current team when opening an earlier World message."""
        config = {223: 1, 587: 0, 592: 0, 733: 0}
        factory = partial(GlobalGameServer, scene_players=True)
        no_team = 2**64 - 1
        with self.serve(world_chat_cooldown=0, game_factory=factory) as (web, game):
            _, author_ticket = self.ticket(web, TEST_KEY)
            _, reader_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, author_ticket) as author, self.connect(game, reader_ticket) as reader:
                self.take(author, 10003)
                self.take(reader, 10003)
                author_id = self.create(author, "PartyAuthor")
                reader_id = self.create(reader, "PartyReader")
                for client, role_id in ((author, author_id), (reader, reader_id)):
                    self.read_scene(client, role_id, config=config)
                author.send(10276, integer(1, 1))
                self.flush_commands(author)
                reader.send(10276, integer(1, 1))
                self.assertEqual(self.take(author, 12507)[4], reader_id)
                self.assertEqual(self.take(reader, 12507)[4], author_id)

                author.send(10879, text(1, "World message") + integer(2, 1))
                for client in (author, reader):
                    self.assertEqual(self.take(client, 12560)[1], b"World message")
                reader.send(11926, integer(1, author_id))
                self.assertEqual(self.take(reader, 11820)[2], no_team)

                reader.send(11649, integer(1, author_id) + integer(2, no_team) + integer(3, 1) + integer(4, 60))
                invitation = self.take(author, 11422)
                self.assertEqual(invitation[1], reader_id)
                author.send(12720, integer(1, 1) + integer(3, reader_id) + integer(5, invitation[3]))
                roster = self.take(author, 11665, repeated=True)
                team_id = dict(roster)[1]
                self.assertGreater(team_id, 0)
                self.assertEqual([value for field, value in roster if field == 5], [reader_id, author_id])
                self.assertEqual(self.take(author, 10936), {1: author_id, 2: team_id})
                self.assertEqual(self.take(reader, 11665)[1], team_id)

                reader.send(11926, integer(1, author_id))
                self.assertEqual(self.take(reader, 11820)[2], team_id)

                author.send(10775)
                self.assertEqual(self.take(author, 11665)[1], no_team)
                self.assertEqual(self.take(reader, 11665)[1], team_id)
                reader.send(11926, integer(1, author_id))
                self.assertEqual(self.take(reader, 11820)[2], no_team)

    def test_world_chat_author_menu_drops_response_if_author_disconnects_during_team_lookup(self):
        """Keep or discard pending menu data based on the author's connection."""
        config = {223: 1, 587: 0, 592: 0, 733: 0}
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(world_chat_cooldown=0, game_factory=factory) as (web, game):
            _, author_ticket = self.ticket(web, TEST_KEY)
            _, reader_ticket = self.ticket(web, OTHER_KEY)
            with self.connect(game, author_ticket) as author, self.connect(game, reader_ticket) as reader:
                self.take(author, 10003)
                self.take(reader, 10003)
                author_id = self.create(author, "DepartingAuthor")
                reader_id = self.create(reader, "WorldReader")
                for client, role_id in ((author, author_id), (reader, reader_id)):
                    self.read_scene(client, role_id, config=config)
                    client.send(10276, integer(1, 1))
                self.assertEqual(self.take(author, 12507)[4], reader_id)
                self.assertEqual(self.take(reader, 12507)[4], author_id)

                no_team = 2**64 - 1
                author.send(11649, integer(1, no_team))
                team_id = self.take(author, 11665)[1]
                self.assertGreater(team_id, 0)
                author.send(10879, text(1, "Earlier World message") + integer(2, 1))
                for client in (author, reader):
                    self.assertEqual(self.take(client, 12560)[1], b"Earlier World message")

                lookup, resume = Event(), Event()
                party_for = local_party.party_for

                def pause_team_lookup(database, role_id):
                    self.assertEqual(role_id, author_id)
                    lookup.set()
                    self.assertTrue(resume.wait(5))
                    return party_for(database, role_id)

                with patch("global_game.local_party.party_for", side_effect=pause_team_lookup):
                    for disconnect in (False, True):
                        with self.subTest(disconnect=disconnect):
                            lookup.clear()
                            resume.clear()
                            try:
                                reader.send(11926, integer(1, author_id))
                                self.assertTrue(lookup.wait(2))
                                if disconnect:
                                    author.socket.shutdown(socket.SHUT_RDWR)
                                    self.assertEqual(self.take(reader, 10528), {1: author_id})
                            finally:
                                resume.set()
                            if disconnect:
                                self.flush_commands(reader)
                            else:
                                self.assertEqual(self.take(reader, 11820), {
                                    1: author_id, 2: team_id, 3: no_team, 4: 1,
                                    13: no_team, 16: 1, 17: 1, 18: 1,
                                })

    def test_world_chat_rejects_malformed_input_and_keeps_cooldown_on_reconnect(self):
        config = {223: 1, 587: 0, 592: 0, 733: 10}
        world = integer(2, 1)
        valid = text(1, "Probe") + world
        elapsed = 0
        with patch("global_game.monotonic", lambda: monotonic() + elapsed), self.serve(
            world_chat_cooldown=10,
        ) as (web, game):
            with socket.create_connection(("127.0.0.1", game.server_address[1]), timeout=3) as connection:
                with connection.makefile("rb") as stream:
                    unauthenticated = Client(connection, stream)
                    unauthenticated.send(10879, valid)
                    self.assertIsNone(unauthenticated.receive())
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "Courier")
                self.read_scene(client, role, config=config)
                client.send(10276, integer(1, 1))
                self.flush_commands(client)
                for invalid in (
                    world, text(1, "") + world, text(1, "   ") + world, text(1, "x" * 513) + world,
                    b"\x0a\x01\xff" + world, b"\x0dABCD" + world, b"\x0a",
                    text(1, "Nearby") + integer(2, 0), text(1, "BigWorld") + integer(2, 22),
                    valid + integer(2, 1), valid + text(5, "Another author"), valid + integer(9, 2**31),
                ):
                    with self.subTest(payload=invalid[:24]):
                        client.send(10879, invalid)
                        self.flush_commands(client)
                client.send(10879, valid)
                self.assertEqual(self.take(client, 12560)[1], b"Probe")
                client.send(10879, valid)
                self.flush_commands(client)

            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, config=config)
                client.send(10276, integer(1, 1))
                client.send(10879, valid)
                self.flush_commands(client)
                elapsed = 11
                client.send(10879, valid)
                self.assertEqual(self.take(client, 12560)[1], b"Probe")


if __name__ == "__main__":
    unittest.main()
