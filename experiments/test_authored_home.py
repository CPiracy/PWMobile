"""Verify an authored personal home over the local TCP service."""

from contextlib import closing
from functools import partial
import unittest

from global_game import GlobalGameServer, Scene
from global_wire import integer
import test_global_game as game_tests


START = Scene(732401, (21.0, 5.0, 36.0))
HOME = Scene(732402, (11.0, 7.0, 81.0), exit_to=START.class_id)
MIN_LEVEL = 6
CONFIG = {587: 0, 824: 1, 825: MIN_LEVEL}


class AuthoredHomeTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take
    create = game_tests.GlobalGameTest.create
    flush_commands = game_tests.GlobalGameTest.flush_commands

    def select(self, client, role):
        """Select an existing role after the loopback login succeeds.

        Args:
            client: Loopback TCP client.
            role: Character GUID owned by the authenticated account.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.assertEqual(self.take(client, 12035), CONFIG)

    def assigned_home(self, client, role):
        """Read the exact self-home binding from the role entry.

        Args:
            client: Loopback TCP client.
            role: Character GUID that should be the assigned master.

        Returns:
            The assigned positive home GUID.
        """
        fields = self.take(client, 12510, repeated=True)
        self.assertEqual(len(fields), 3)
        self.assertEqual(fields[0], (1, 1))
        self.assertEqual(fields[2], (3, role))
        tag, guid = fields[1]
        self.assertEqual(tag, 2)
        self.assertTrue(0 < guid < 2**64 - 1)
        return guid

    def expect_scene(self, client, role, scene, *, instance=1):
        """Check the target scene, its isolated instance, and the player's role.

        Args:
            client: Loopback TCP client.
            role: Expected role GUID.
            scene: Expected authored scene.
            instance: Expected identifier of the assigned scene instance.
        """
        packet = self.take(client, 10954)
        self.assertEqual((packet[1], packet[2], packet[5]), (scene.class_id, instance, role))
        player = self.take(client, 12507)
        self.assertEqual((player[3], player[4]), (scene.class_id, role))

    def acknowledge(self, client):
        """Acknowledge the assigned scene and drain pre-heartbeat messages.

        Args:
            client: Loopback TCP client.
        """
        client.send(10276, integer(1, 1))
        client.send(1)
        while (packet := client.receive()) != (2, b""):
            self.assertIsNotNone(packet)
            if packet == (1, b""):
                client.send(2)

    def test_owner_gets_a_private_home_and_reenters_after_restart(self):
        """Assign once, gate early requests, and keep the two owners separate."""
        factory = partial(GlobalGameServer, home_scene=HOME, home_min_level=MIN_LEVEL)
        serve = partial(self.serve, START, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY
        owners = []
        with serve() as (web, game):
            for key, name in zip(keys, ("BirchCartographer", "LinenGardener")):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.assertEqual(self.take(client, 12035), CONFIG)
                    self.expect_scene(client, role, START)
                    self.acknowledge(client)
                    client.send(11866, integer(1, role))
                    self.flush_commands(client)
                    owners.append(role)
            with closing(game.world.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_personal_homes").fetchone()[0], 0)
                database.executemany("UPDATE global_role_stats SET level = ? WHERE character_id = ?",
                                     ((MIN_LEVEL, role) for role in owners))

            _, first_ticket = self.ticket(web, keys[0])
            _, second_ticket = self.ticket(web, keys[1])
            with self.connect(game, first_ticket) as first, self.connect(game, second_ticket) as second:
                clients = first, second
                home_guids = []
                for client, role in zip(clients, owners):
                    self.select(client, role)
                    guid = self.assigned_home(client, role)
                    home_guids.append(guid)
                    self.expect_scene(client, role, START)
                    client.send(11866, integer(1, guid))
                    self.flush_commands(client)
                    self.acknowledge(client)
                self.assertNotEqual(*home_guids)
                for index, (client, role, guid) in enumerate(zip(clients, owners, home_guids)):
                    for target in (integer(1, home_guids[1 - index]), integer(1, guid) * 2, b"\x08"):
                        client.send(11866, target)
                        self.flush_commands(client)
                    client.send(11866, integer(1, guid))
                    self.expect_scene(client, role, HOME, instance=role)
                    self.acknowledge(client)

        with serve() as (web, game):
            for key, role, guid in zip(keys, owners, home_guids):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.select(client, role)
                    self.assertEqual(self.assigned_home(client, role), guid)
                    self.expect_scene(client, role, HOME, instance=role)
                    self.acknowledge(client)
                    client.send(11866, integer(1, guid))
                    self.flush_commands(client)
                    client.send(10449)
                    self.expect_scene(client, role, START)
                    self.acknowledge(client)
                    client.send(11866, integer(1, guid))
                    self.expect_scene(client, role, HOME, instance=role)
                    self.acknowledge(client)

            with closing(game.world.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_personal_homes").fetchone()[0], 2)
