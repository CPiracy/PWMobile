"""Verify an authored personal home over the local TCP service."""

from contextlib import closing
from functools import partial
import sqlite3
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

        with closing(sqlite3.connect(self.database)) as database, database:
            database.execute("ALTER TABLE global_roles DROP COLUMN scene_instance")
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

    def test_guest_enters_an_allowed_home_and_cannot_restore_a_revoked_visit(self):
        """Use the authored plot permission for entry and recheck it on login."""
        factory = partial(GlobalGameServer, home_scene=HOME, home_min_level=1)
        serve = partial(self.serve, START, game_factory=factory)
        guest_key, host_key = game_tests.OTHER_KEY, game_tests.TEST_KEY
        roles = []
        home_guids = []
        with serve() as (web, game):
            for key, name in ((guest_key, "ParcelVisitor"), (host_key, "PaintedHeron")):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.assertEqual(self.take(client, 12035), {587: 0, 824: 1, 825: 1})
                    roles.append(role)
                    home_guids.append(self.assigned_home(client, role))
                    self.expect_scene(client, role, START)
                    self.acknowledge(client)

        guest, host = roles
        guest_guid, host_guid = home_guids
        for stage, expected, instance in (("grant", START, START.instance), ("restore", HOME, host),
                                          ("revoked", START, START.instance)):
            with self.subTest(stage=stage), serve() as (web, game):
                host_token, _ = self.ticket(web, host_key)
                _, guest_ticket = self.ticket(web, guest_key)
                if stage == "revoked":
                    self.set_guest_access(web, host_token, host, guest, allowed=False)
                with self.connect(game, guest_ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, guest))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: guest})
                    self.assertEqual(self.take(client, 12035), {587: 0, 824: 1, 825: 1})
                    self.assertEqual(self.assigned_home(client, guest), guest_guid)
                    self.expect_scene(client, guest, expected, instance=instance)
                    self.acknowledge(client)
                    if expected is START:
                        for target in (host_guid, 2**64 - 2):
                            client.send(11866, integer(1, target))
                            self.flush_commands(client)
                    if stage == "grant":
                        self.set_guest_access(web, host_token, host, guest, allowed=True)
                        client.send(11866, integer(1, host_guid))
                        client.send(1)
                        self.expect_scene(client, guest, HOME, instance=host)
                        self.take(client, 2)
                        self.acknowledge(client)

    def set_guest_access(self, web, token, host, guest, *, allowed):
        """Change the guest permission through its authenticated HTTP entry point.

        Args:
            web: Running local HTTP service.
            token: Owner's HTTP login token.
            host: Character ID of the home owner.
            guest: Character ID of the guest.
            allowed: Whether the owner grants the permission.
        """
        body = {"character_id": host, "locale": "EN"}
        status, response = game_tests.request(web.server_port, "POST", "/world/enter", token, body)
        self.assertEqual(status, 200, response)
        body = {"character_id": host, "request_id": str(allowed), "action": "plot_guest",
                "target": {"role_id": guest, "allowed": allowed}}
        status, response = game_tests.request(web.server_port, "POST", "/world/action", token, body)
        self.assertEqual(status, 200, response)
