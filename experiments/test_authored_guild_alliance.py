"""Verify an authored guild alliance response over the local TCP service."""

from contextlib import ExitStack
from functools import partial
import unittest

from global_game import GlobalGameServer, Scene
from global_wire import integer
import test_global_game as game_tests


SCENE = Scene(739590, (8.0, 17.0, 23.0))
GUILD_ROUTE = "/world/guild"
MEMBER_KEY = "synthetic-guild-alliance-member-key"


class AuthoredGuildAllianceTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take
    flush_commands = game_tests.GlobalGameTest.flush_commands

    def select_role(self, web, token, role):
        """Select the guild actor for the existing HTTP API.

        Args:
            web: Running local world service.
            token: Test account session token.
            role: Authenticated account's selected character.
        """
        status, body = game_tests.request(web.server_port, "POST", "/world/enter", token,
                                          {"character_id": role, "locale": "EN"})
        self.assertEqual(status, 200, body)

    def guild(self, web, token, action=None, **fields):
        """Read or act on the present actor's guild through the existing API.

        Args:
            web: Running local world service.
            token: Test account session token.
            action: Optional existing guild command.
            **fields: Additional command parameters.

        Returns:
            Guild response for the test actor.
        """
        if action is None:
            status, state = game_tests.request(web.server_port, "GET", GUILD_ROUTE, token)
        else:
            status, state = game_tests.request(web.server_port, "POST", GUILD_ROUTE, token,
                                               {"action": action} | fields)
        self.assertEqual(status, 200, state)
        return state["guild"]

    def enter(self, client, role):
        """Confirm the selected role for the ordinary TCP handler.

        Args:
            client: Authenticated loopback game client.
            role: Selected role GUID.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.take(client, 12035)
        self.assertEqual(self.take(client, 10954)[1], SCENE.class_id)
        self.take(client, 12507)
        client.send(10276, integer(1, 1))
        self.flush_commands(client)

    def test_only_the_recipient_leader_can_accept_a_pending_alliance_over_tcp(self):
        """Persist one accepted alliance and keep both existing guild views consistent."""
        accounts = game_tests.ACCOUNTS | {"member": MEMBER_KEY}
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY, MEMBER_KEY
        factory = partial(GlobalGameServer, guild_alliance_accept=True)
        serve = partial(self.serve, SCENE, accounts=accounts, game_factory=factory)
        with serve() as (web, game), ExitStack() as stack:
            roles = [game.create_role(account_id, name, {2: 0, 3: 1}, ())["id"]
                     for account_id, name in zip(accounts, ("GraniteScribe", "FenFerry", "LinenAtlas"))]
            clients = []
            tokens = []
            for key, role in zip(keys, roles):
                token, ticket = self.ticket(web, key)
                self.select_role(web, token, role)
                client = stack.enter_context(self.connect(game, ticket))
                self.enter(client, role)
                clients.append(client)
                tokens.append(token)

            source = self.guild(web, tokens[0], "create", name="Winter Creek")["id"]
            recipient = self.guild(web, tokens[1], "create", name="Fern Basin")["id"]
            self.guild(web, tokens[1], "invite", target=roles[2])
            self.guild(web, tokens[2], "accept", guild_id=recipient)
            self.guild(web, tokens[1], "set_withdraw_permission", target=roles[2], allowed=True)
            pending, = self.guild(web, tokens[0], "propose_pact", target=recipient)["pacts"]
            active = pending | {"status": "active"}
            response = integer(1, source) + integer(2, 0)
            for client, payload in ((clients[0], integer(1, recipient) + integer(2, 0)), (clients[2], response),
                                    (clients[1], integer(1, source) + integer(2, 1)),
                                    (clients[1], response + integer(2, 0)), (clients[1], response[:-1])):
                with self.subTest(payload=payload.hex(), origin=client.nonce):
                    client.send(12136, payload)
                    self.flush_commands(client)
                    self.assertEqual(self.guild(web, tokens[1])["pacts"], [pending])

            for _ in range(2):
                clients[1].send(12136, response)
                self.flush_commands(clients[1])
                for token in tokens[:2]:
                    self.assertEqual(self.guild(web, token)["pacts"], [active])

        with serve() as (web, game):
            for key, role in zip(keys[:2], roles):
                token, _ = self.ticket(web, key)
                self.select_role(web, token, role)
                self.assertEqual(self.guild(web, token)["pacts"], [active])
