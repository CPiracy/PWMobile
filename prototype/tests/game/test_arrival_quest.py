"""Exercise arrival-gated quest rewards and private scene assignment."""

import struct
import unittest

import test_global_game as fixture
from loopback_client import pending_packets
from protocol.fixture_fields import integer, scalar_fields

from pwm.db import missions as mission_store
from pwm.game.global_game import LEAVE_COPY_SCENE, Scene
from pwm.game.global_missions import ACCEPTED, TURNED_IN, WAIT_ENTER_COPY_SCENE
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid


class ArrivalQuestTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry

    def test_arrival_is_private_and_rewards_once_after_acknowledgment(self):
        """Keep two independent arrivals unpaid until their own confirmed scene entry."""
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + floor * 2)
        source = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        other = Scene(185, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=11, arrival_only=True)
        npc = {"data_id": 602, "position": list(source.spawn), "radius": 0.2}
        prior = {"scene_class": 11, "mission_id": 7621, "npc": npc, "action": {"complete_on_accept": True}}
        arrival = {
            "scene_class": 11,
            "mission_id": 7622,
            "npc": npc,
            "action": {"arrival_scene": 185},
            "experience": 7,
            "silver": 11,
        }
        request = integer(1, 7622)
        options = {"extra_scenes": (other,), "quest": [prior, arrival], "starting_stats": fixture.LAB_STARTING_STATS}
        roles = []

        def reply(client, expected):
            """Drain unrelated updates until the required response arrives."""
            for opcode, payload in pending_packets(client, expected):
                if opcode == expected:
                    return dict(scalar_fields(payload))
            self.fail(f"Missing response {expected}")

        with self.serve(source, **options) as (web, game):
            for key, name in ((fixture.TEST_KEY, "ArrivalOne"), (fixture.OTHER_KEY, "ArrivalTwo")):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, name, profession=1)
                    self.read_scene(client, role)
                    client.send(10276, integer(1, 1))
                    client.send(1)
                    reply(client, 2)
                    client.send(11257, request)
                    self.assertEqual(reply(client, 10482), {2: 0})
                    client.send(11385, request)
                    client.send(1)
                    reply(client, 2)
                    self.assertFalse(game.transfer_role(("local" if key == fixture.TEST_KEY else "second"), role, 185))
                    client.send(11257, integer(1, 7621))
                    reply(client, 10482)
                    client.send(12895, integer(1, 7621))
                    reply(client, 12550)
                    client.send(11257, request)
                    self.assert_mission_entry(reply(client, 10482)[1], 7622, WAIT_ENTER_COPY_SCENE)
                    client.send(12895, request)
                    self.assertEqual(reply(client, 12550), {1: 7622, 2: 0})
                    client.send(11385, request)
                    self.assertEqual(reply(client, 11827), {1: 7622, 2: 0, 3: ACCEPTED})
                    self.assertEqual(self.read_scene(client, role, class_id=185, include_config=False), other.spawn)
                    with web.transaction() as database:
                        self.assertEqual(mission_store.mission_stage(database, role, 7622), ACCEPTED)
                        self.assertEqual(mission_store.mission_arrival(database, role, 7622), 185)
                        self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 0)
                    roles.append((key, role))
        with self.serve(source, **options) as (web, game):
            for key, role in roles:
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.assertEqual(self.read_scene(client, role, class_id=185), other.spawn)
                    client.send(10276, integer(1, 1))
                    self.assertEqual(reply(client, 12550), {1: 7622, 2: 1})
                    client.send(10276, integer(1, 1))
                    client.send(12895, request)
                    self.assertEqual(reply(client, 12550), {1: 7622, 2: 0})
                    account = "local" if key == fixture.TEST_KEY else "second"
                    recorded = game.role(account, role)
                    self.assertEqual(recorded["scene_instance"], role)
                    self.assertEqual(recorded["experience"], 7)
                    with web.transaction() as database:
                        self.assertEqual(mission_store.mission_stage(database, role, 7622), TURNED_IN)
                        self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 11)
                    client.send(11385, request)
                    client.send(1)
                    reply(client, 2)
                    if key == fixture.OTHER_KEY:
                        client.send(LEAVE_COPY_SCENE)
                        assignment = reply(client, 10954)
                        self.assertEqual((assignment[1], assignment[2]), (11, source.instance))
                        client.send(10276, integer(1, 1))
                        client.send(1)
                        reply(client, 2)
                        self.assertFalse(game.transfer_role(account, role, 185))
                        client.send(11385, request)
                        client.send(1)
                        reply(client, 2)
                        with web.transaction() as database:
                            self.assertIsNone(mission_store.mission_arrival(database, role, 7622))
        self.assertNotEqual(roles[0][1], roles[1][1])

        with self.serve(source, **(options | {"quest": [prior]})) as (web, game):
            key, role = roles[0]
            with self.connect(game, self.ticket(web, key)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role), source.spawn)
                client.send(10276, integer(1, 1))
                client.send(1)
                reply(client, 2)
                self.assertFalse(game.transfer_role("local", role, 185))
                recorded = game.role("local", role)
                self.assertEqual((recorded["scene_class"], recorded["scene_instance"]), (11, source.instance))
                self.assertEqual(recorded["experience"], 7)
                with web.transaction() as database:
                    self.assertIsNone(mission_store.mission_arrival(database, role, 7622))
                    self.assertEqual(mission_store.mission_stage(database, role, 7622), TURNED_IN)
                    self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 11)
