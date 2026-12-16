"""Verify an authored guild alliance response over the local TCP service."""

import unittest
from contextlib import ExitStack, closing
from functools import partial
from itertools import product

import test_global_game as game_tests

from pwm.game.global_game import GlobalGameServer, Scene
from pwm.protocol.global_wire import blob, integer

SCENE = Scene(739590, (8.0, 17.0, 23.0))
GUILD_ROUTE = "/world/guild"
MEMBER_KEY = "synthetic-guild-alliance-member-key"
OBSERVER_KEY = "synthetic-guild-alliance-observer-key"


class AuthoredGuildAllianceTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take
    flush_commands = game_tests.GlobalGameTest.flush_commands

    def test_authored_guild_list_shows_public_fields_only_to_an_accepted_member(self):
        """List saved guilds with aligned public fields and current membership."""
        accounts = game_tests.ACCOUNTS | {"member": MEMBER_KEY, "observer": OBSERVER_KEY}
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY, MEMBER_KEY, OBSERVER_KEY
        names = "MossClerk", "InletChief", "ReedMender", "ClayScout"
        factory = partial(GlobalGameServer, guild_alliance_accept=True, guild_alliance_propose=True)
        with self.serve(SCENE, accounts=accounts, game_factory=factory) as (web, game), ExitStack() as stack:
            roles = [
                game.create_role(account_id, name, {2: 0, 3: profession}, ())["id"]
                for account_id, name, profession in zip(accounts, names, (1, 2, 1, 1))
            ]
            identities = [self.ticket(web, key) for key in keys]
            for (token, _), role in zip(identities, roles):
                self.select_role(web, token, role)
            source = self.guild(web, identities[0][0], "create", name="Moss Bank")["id"]
            recipient = self.guild(web, identities[1][0], "create", name="Reed Inlet")["id"]
            self.guild(web, identities[0][0], "invite", target=roles[2])
            self.guild(web, identities[2][0], "accept", guild_id=source)
            self.guild(web, identities[0][0], "invite", target=roles[3])
            member, observer = [stack.enter_context(self.connect(game, ticket)) for _, ticket in identities[2:]]
            self.enter(member, roles[2])
            self.enter(observer, roles[3])

            observer.send(12474)
            self.flush_commands(observer)
            member.send(12474, integer(1, 1))
            self.flush_commands(member)
            member.send(12474)
            fields = self.take(member, 11883, repeated=True)
            self.assertEqual(
                {tag: [value for field, value in fields if field == tag] for tag, _ in fields},
                {
                    2: [source, recipient],
                    3: [b"Moss Bank", b"Reed Inlet"],
                    4: [b"MossClerk", b"InletChief"],
                    5: roles[:2],
                    6: [1, 2],
                    7: [1, 1],
                    8: [2, 1],
                },
            )
            self.flush_commands(member)
            self.assertIsNone(self.guild(web, identities[2][0], "leave"))
            member.send(12474)
            self.flush_commands(member)

        accept_only = partial(GlobalGameServer, guild_alliance_accept=True)
        with self.serve(SCENE, accounts=accounts, game_factory=accept_only) as (web, game):
            _, ticket = self.ticket(web, keys[0])
            with self.connect(game, ticket) as chief:
                self.enter(chief, roles[0])
                chief.send(12474)
                self.flush_commands(chief)

    def select_role(self, web, token, role):
        """Select the guild actor for the existing HTTP API.

        Args:
            web: Running local world service.
            token: Test account session token.
            role: Authenticated account's selected character.
        """
        status, body = game_tests.request(
            web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
        )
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
            status, state = game_tests.request(web.server_port, "POST", GUILD_ROUTE, token, {"action": action} | fields)
        self.assertEqual(status, 200, state)
        return state["guild"]

    def enter(self, client, role, *, snapshot=None):
        """Confirm the selected role for the ordinary TCP handler.

        Args:
            client: Authenticated loopback game client.
            role: Selected role GUID.
            snapshot: Expected pending-alliance list, when enabled for the actor.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.take(client, 12035)
        self.assertEqual(self.take(client, 10954)[1], SCENE.class_id)
        self.take(client, 12507)
        client.send(10276, integer(1, 1))
        if snapshot is not None:
            self.assertEqual(self.take_body(client, 10817), snapshot)
        self.flush_commands(client)

    def test_only_the_recipient_leader_can_accept_a_pending_alliance_over_tcp(self):
        """Persist one accepted alliance and keep both existing guild views consistent."""
        accounts = game_tests.ACCOUNTS | {"member": MEMBER_KEY}
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY, MEMBER_KEY
        factory = partial(GlobalGameServer, guild_alliance_accept=True)
        serve = partial(self.serve, SCENE, accounts=accounts, game_factory=factory)
        with serve() as (web, game), ExitStack() as stack:
            roles = [
                game.create_role(account_id, name, {2: 0, 3: 1}, ())["id"]
                for account_id, name in zip(accounts, ("GraniteScribe", "FenFerry", "LinenAtlas"))
            ]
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
            clients[0].send(12064, blob(1, integer(1, recipient) + integer(2, 1)) + integer(2, 0))
            self.flush_commands(clients[0])
            self.assertNotIn("pacts", self.guild(web, tokens[0]))
            (pending,) = self.guild(web, tokens[0], "propose_pact", target=recipient)["pacts"]
            active = pending | {"status": "active"}
            response = integer(1, source) + integer(2, 0)
            decline = integer(1, source) + integer(2, 1)
            for client, payload in (
                (clients[0], integer(1, recipient) + integer(2, 0)),
                (clients[2], response),
                (clients[2], decline),
                (clients[1], integer(1, source) + integer(2, 2)),
                (clients[1], response + integer(2, 0)),
                (clients[1], response[:-1]),
            ):
                with self.subTest(payload=payload.hex(), origin=client.nonce):
                    client.send(12136, payload)
                    self.flush_commands(client)
                    self.assertEqual(self.guild(web, tokens[1])["pacts"], [pending])

            for _ in range(2):
                clients[1].send(12136, response)
                self.flush_commands(clients[1])
                for token in tokens[:2]:
                    self.assertEqual(self.guild(web, token)["pacts"], [active])
            clients[1].send(12136, decline)
            self.flush_commands(clients[1])
            for token in tokens[:2]:
                self.assertEqual(self.guild(web, token)["pacts"], [active])

        with serve() as (web, game):
            for key, role in zip(keys[:2], roles):
                token, _ = self.ticket(web, key)
                self.select_role(web, token, role)
                self.assertEqual(self.guild(web, token)["pacts"], [active])

    def test_submit_decline_and_accept_alliance_with_the_two_leaders_over_tcp(self):
        """Refresh both leaders after declining or accepting an incoming proposal."""
        accounts = game_tests.ACCOUNTS | {"member": MEMBER_KEY, "observer": OBSERVER_KEY}
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY, MEMBER_KEY, OBSERVER_KEY
        factory = partial(GlobalGameServer, guild_alliance_accept=True, guild_alliance_propose=True)
        serve = partial(self.serve, SCENE, accounts=accounts, game_factory=factory)
        with serve() as (web, game), ExitStack() as stack:
            roles = [
                game.create_role(account_id, name, {2: 0, 3: 1}, ())["id"]
                for account_id, name in zip(accounts, ("SlateWeaver", "SedgeSailor", "AshMender", "ClayRook"))
            ]
            clients = []
            tokens = []
            for key, role in zip(keys, roles):
                token, ticket = self.ticket(web, key)
                self.select_role(web, token, role)
                client = stack.enter_context(self.connect(game, ticket))
                self.enter(client, role)
                clients.append(client)
                tokens.append(token)

            source = self.guild(web, tokens[0], "create", name="Slate Embankment")["id"]
            recipient = self.guild(web, tokens[1], "create", name="Sedge Moorings")["id"]
            self.guild(web, tokens[3], "create", name="Clay Landing")
            self.guild(web, tokens[0], "invite", target=roles[2])
            self.guild(web, tokens[2], "accept", guild_id=source)
            self.guild(web, tokens[0], "set_withdraw_permission", target=roles[2], allowed=True)

            target = blob(1, integer(1, recipient) + integer(2, 1))
            proposal = target + integer(2, 0)
            for client, payload in (
                (clients[2], proposal),
                (clients[0], target + integer(2, 1)),
                (clients[0], target),
                (clients[0], proposal + integer(2, 0)),
                (clients[0], blob(1, integer(1, recipient) + integer(2, 2)) + integer(2, 0)),
                (clients[0], blob(1, integer(1, source) + integer(2, 1)) + integer(2, 0)),
            ):
                client.send(12064, payload)
                self.flush_commands(client)
                self.assertNotIn("pacts", self.guild(web, tokens[0]))
                self.assertNotIn("pacts", self.guild(web, tokens[1]))

            clients[0].send(12064, proposal)
            outgoing = blob(1, integer(1, recipient) + integer(2, 1))
            incoming = blob(2, integer(1, source) + integer(2, 1))
            self.assertEqual(self.take_body(clients[0], 10817), outgoing)
            self.assertEqual(self.take_body(clients[1], 10817), incoming)
            for client in clients:
                self.flush_commands(client)
            pacts = self.guild(web, tokens[0]).get("pacts", [])
            self.assertEqual(len(pacts), 1)
            (pending,) = pacts
            self.assertEqual(
                pending,
                {"id": pending["id"], "guild_ids": [source, recipient], "status": "pending", "proposed_by": source},
            )
            for client, payload in (
                (clients[0], proposal),
                (clients[1], blob(1, integer(1, source) + integer(2, 1)) + integer(2, 0)),
            ):
                client.send(12064, payload)
                self.flush_commands(client)
                for token in tokens[:2]:
                    self.assertEqual(self.guild(web, token)["pacts"], [pending])

            response = integer(1, source) + integer(2, 0)
            decline = integer(1, source) + integer(2, 1)
            clients[3].send(12136, response)
            self.flush_commands(clients[3])
            self.assertNotIn("pacts", self.guild(web, tokens[3]))
            clients[3].send(12136, decline)
            self.flush_commands(clients[3])
            clients[0].send(12136, integer(1, recipient) + integer(2, 1))
            self.flush_commands(clients[0])
            self.assertEqual(self.guild(web, tokens[1])["pacts"], [pending])

        with serve() as (web, game), ExitStack() as stack:
            leaders = []
            leader_tokens = []
            for key, role, snapshot in zip(keys[:2], roles[:2], (outgoing, incoming)):
                token, ticket = self.ticket(web, key)
                self.select_role(web, token, role)
                self.assertEqual(self.guild(web, token)["pacts"], [pending])
                client = stack.enter_context(self.connect(game, ticket))
                self.enter(client, role, snapshot=snapshot)
                leaders.append(client)
                leader_tokens.append(token)
            leaders[1].send(12136, decline)
            self.assertEqual(self.take_body(leaders[0], 10817), b"")
            self.assertEqual(self.take_body(leaders[1], 10817), b"")
            leaders[1].send(12136, decline)
            for client, token in zip(leaders, leader_tokens):
                self.flush_commands(client)
                self.assertNotIn("pacts", self.guild(web, token))

        with serve() as (web, game), ExitStack() as stack:
            leaders = []
            for key, role in zip(keys[:2], roles[:2]):
                token, ticket = self.ticket(web, key)
                self.select_role(web, token, role)
                self.assertNotIn("pacts", self.guild(web, token))
                client = stack.enter_context(self.connect(game, ticket))
                self.enter(client, role, snapshot=b"")
                leaders.append(client)
            leaders[0].send(12064, proposal)
            self.assertEqual(self.take_body(leaders[0], 10817), outgoing)
            self.assertEqual(self.take_body(leaders[1], 10817), incoming)
            (replacement,) = self.guild(web, token)["pacts"]
            self.assertNotEqual(replacement["id"], pending["id"])
            pending = replacement
            leaders[1].send(12136, response)
            self.assertEqual(self.take_body(leaders[0], 10817), b"")
            self.assertEqual(self.take_body(leaders[1], 10817), b"")
            self.flush_commands(leaders[1])

        with serve() as (web, game), ExitStack() as stack:
            for key, role in zip(keys[:2], roles[:2]):
                token, ticket = self.ticket(web, key)
                self.select_role(web, token, role)
                client = stack.enter_context(self.connect(game, ticket))
                self.enter(client, role, snapshot=b"")

        with serve() as (web, game), closing(game.world.connect()) as database:
            active = pending | {"status": "active"}
            self.assertEqual(
                [
                    tuple(row)
                    for row in database.execute("""
                SELECT id, first_guild_id, second_guild_id, proposed_by, status FROM local_guild_pacts
            """)
                ],
                [(pending["id"], source, recipient, source, "active")],
            )
            for key, role in zip(keys[:2], roles):
                token, _ = self.ticket(web, key)
                self.select_role(web, token, role)
                self.assertEqual(self.guild(web, token)["pacts"], [active])

    def test_only_a_current_leader_can_dissolve_an_active_alliance(self):
        """Dissolve either side's active pact and preserve the result across entry."""
        accounts = game_tests.ACCOUNTS | {"member": MEMBER_KEY}
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY, MEMBER_KEY
        factory = partial(GlobalGameServer, guild_alliance_accept=True, guild_alliance_propose=True)
        with self.serve(SCENE, accounts=accounts, game_factory=factory) as (web, game), ExitStack() as stack:
            tokens, clients, roles = [], [], []
            for account, key, name in zip(accounts, keys, ("CedarHarbor", "OakCove", "TansyGrove")):
                role = game.create_role(account, name, {2: 0, 3: 1}, ())["id"]
                token, ticket = self.ticket(web, key)
                self.select_role(web, token, role)
                client = stack.enter_context(self.connect(game, ticket))
                self.enter(client, role)
                tokens.append(token)
                clients.append(client)
                roles.append(role)
            source_client, recipient_client, member = clients
            source = self.guild(web, tokens[0], "create", name="Cedar Harbor")["id"]
            recipient = self.guild(web, tokens[1], "create", name="Oak Cove")["id"]
            self.guild(web, tokens[0], "invite", target=roles[2])
            self.guild(web, tokens[2], "accept", guild_id=source)

            for leader, other, leader_guild, other_guild in (
                (source_client, recipient_client, source, recipient),
                (recipient_client, source_client, recipient, source),
            ):
                source_client.send(12064, blob(1, integer(1, recipient) + integer(2, 1)) + integer(2, 0))
                for chief in (source_client, recipient_client):
                    self.take(chief, 10817)
                    self.flush_commands(chief)

                dissolve = integer(1, other_guild) + integer(2, 2)
                leader.send(12136, dissolve)
                self.flush_commands(leader)
                self.assertEqual(self.guild(web, tokens[0])["pacts"][0]["status"], "pending")
                recipient_client.send(12136, integer(1, source) + integer(2, 0))
                for chief in (source_client, recipient_client):
                    self.take(chief, 10817)
                    self.flush_commands(chief)

                for client, body in (
                    (member, integer(1, recipient) + integer(2, 2)),
                    (leader, integer(1, leader_guild) + integer(2, 2)),
                    (leader, dissolve + integer(2, 2)),
                ):
                    client.send(12136, body)
                    self.flush_commands(client)
                self.assertEqual(self.guild(web, tokens[0])["pacts"][0]["status"], "active")
                for client, ally in ((leader, other_guild), (other, leader_guild)):
                    client.send(11369)
                    self.assertEqual(self.take(client, 11279)[44], ally)

                leader.send(12136, dissolve)
                leader.send(12136, dissolve)
                self.flush_commands(leader)
                for client, own in ((source_client, source), (recipient_client, recipient), (member, source)):
                    client.send(11369)
                    self.assertEqual(self.take(client, 11279), {1: own})
                for token in tokens:
                    self.assertNotIn("pacts", self.guild(web, token))

            recipient_token, ticket = self.ticket(web, keys[1])
            with self.connect(game, ticket) as rejoined:
                self.enter(rejoined, roles[1], snapshot=b"")
                rejoined.send(11369)
                self.assertEqual(self.take(rejoined, 11279), {1: recipient})

            proposal = self.guild(web, tokens[0], "propose_pact", target=recipient)["pacts"][0]
            self.select_role(web, recipient_token, roles[1])
            self.guild(web, recipient_token, "accept_pact", target=proposal["id"])

        accept_only = partial(GlobalGameServer, guild_alliance_accept=True)
        with self.serve(SCENE, accounts=accounts, game_factory=accept_only) as (web, game):
            token, ticket = self.ticket(web, keys[1])
            self.select_role(web, token, roles[1])
            with self.connect(game, ticket) as chief:
                self.enter(chief, roles[1])
                chief.send(12136, integer(1, source) + integer(2, 2))
                self.flush_commands(chief)
                self.assertEqual(self.guild(web, token)["pacts"][0]["status"], "active")

    def test_guild_info_reports_only_one_active_alliance_to_its_members(self):
        """Refresh a single confirmed alliance and omit ambiguous or unowned data."""
        accounts = game_tests.ACCOUNTS | {"member": MEMBER_KEY, "observer": OBSERVER_KEY}
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY, MEMBER_KEY, OBSERVER_KEY
        factory = partial(GlobalGameServer, guild_alliance_accept=True, guild_alliance_propose=True)
        with self.serve(SCENE, accounts=accounts, game_factory=factory) as (web, game), ExitStack() as stack:
            roles = [
                game.create_role(account_id, name, {2: 0, 3: 1}, ())["id"]
                for account_id, name in zip(accounts, ("JuniperReed", "PineFerry", "LinenGrove", "OakAtlas"))
            ]
            clients, tokens = [], []
            for key, role in zip(keys, roles):
                token, ticket = self.ticket(web, key)
                self.select_role(web, token, role)
                client = stack.enter_context(self.connect(game, ticket))
                self.enter(client, role)
                clients.append(client)
                tokens.append(token)
            source_client, recipient_client, member, observer = clients

            source = self.guild(web, tokens[0], "create", name="Juniper Bank")["id"]
            recipient = self.guild(web, tokens[1], "create", name="Caf\u00e9 Fern")["id"]
            self.guild(web, tokens[0], "invite", target=roles[2])
            self.guild(web, tokens[2], "accept", guild_id=source)

            source_client.send(12064, blob(1, integer(1, recipient) + integer(2, 1)) + integer(2, 0))
            self.take(source_client, 10817)
            self.take(recipient_client, 10817)
            recipient_client.send(12136, integer(1, source) + integer(2, 0))
            for client in (source_client, recipient_client):
                self.assertEqual(self.take_body(client, 10817), b"")
                self.flush_commands(client)

            source_info = {1: source, 44: recipient, 46: "Caf\u00e9 Fern".encode()}
            recipient_info = {1: recipient, 44: source, 46: b"Juniper Bank"}
            for client, expected in (
                (source_client, source_info),
                (member, source_info),
                (recipient_client, recipient_info),
            ):
                client.send(11369)
                self.assertEqual(self.take(client, 11279), expected)

            observer.send(11369)
            self.flush_commands(observer)
            third = self.guild(web, tokens[3], "create", name="Oak Landing")["id"]
            observer.send(11369)
            self.assertEqual(self.take(observer, 11279), {1: third})

            source_client.send(12064, blob(1, integer(1, third) + integer(2, 1)) + integer(2, 0))
            self.take(source_client, 10817)
            self.take(observer, 10817)
            source_client.send(11369)
            self.assertEqual(self.take(source_client, 11279), source_info)
            observer.send(12136, integer(1, source) + integer(2, 0))
            for client in (source_client, observer):
                self.assertEqual(self.take_body(client, 10817), b"")
                self.flush_commands(client)
            for client in (source_client, member):
                client.send(11369)
                self.assertEqual(self.take(client, 11279), {1: source})
            recipient_client.send(11369)
            self.assertEqual(self.take(recipient_client, 11279), recipient_info)

            member.send(11369, integer(1, recipient))
            self.flush_commands(member)
            self.assertIsNone(self.guild(web, tokens[2], "leave"))
            member.send(11369)
            self.assertEqual(self.take(member, 11279), {1: 2**64 - 1})

    def test_authority_view_keeps_its_roster_when_alliance_is_enabled(self):
        """Keep both the authored authority details and the requested alliance in one reply."""
        from guild_authority_fixture import GuildAuthorityServer

        accounts = game_tests.ACCOUNTS | {"member": MEMBER_KEY}
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY, MEMBER_KEY
        factory = partial(
            GuildAuthorityServer,
            scene_players=True,
            guild_menu=True,
            guild_alliance_accept=True,
            guild_alliance_propose=True,
        )
        with self.serve(SCENE, accounts=accounts, game_factory=factory) as (web, game):
            roles = [
                game.create_role(account_id, name, {2: 0, 3: 1}, ())["id"]
                for account_id, name in zip(accounts, ("UnionChief", "UnionAlly", "UnionMember"))
            ]
            identities = [self.ticket(web, key) for key in keys]
            tokens = [token for token, _ in identities]
            for token, role in zip(tokens, roles):
                self.select_role(web, token, role)
            source = self.guild(web, tokens[0], "create", name="Juniper Bank")["id"]
            recipient = self.guild(web, tokens[1], "create", name="Pine Landing")["id"]
            self.guild(web, tokens[0], "invite", target=roles[2])
            self.guild(web, tokens[2], "accept", guild_id=source)
            (pact,) = self.guild(web, tokens[0], "propose_pact", target=recipient)["pacts"]
            self.guild(web, tokens[1], "accept_pact", target=pact["id"])

            with self.connect(game, identities[0][1]) as leader:
                self.take(leader, 10003)
                leader.send(11271, integer(1, roles[0]))
                self.assertEqual(self.take(leader, 12354), {1: 0, 2: roles[0]})
                config = self.take(leader, 12035, repeated=True)
                self.assertEqual([field for field in config if field[0] == 40], [(40, 1)])
                self.take(leader, 10954)
                self.take(leader, 12507)
                leader.send(10276, integer(1, 1))
                initial = self.take(leader, 11279, repeated=True)
                self.assertEqual(dict(initial)[1], source)
                self.assertNotIn(44, dict(initial))
                self.assertEqual(self.take_body(leader, 10817), b"")

                leader.send(11369)
                latest = self.take(leader, 11279, repeated=True)
                alliance = [(tag, value) for tag, value in latest if tag in (44, 45, 46)]
                self.assertEqual(alliance, [(44, recipient), (46, b"Pine Landing")])
                self.assertEqual([field for field in latest if field[0] not in (44, 45, 46)], initial)
                self.flush_commands(leader)

    def test_login_advertises_guild_menu_for_training_or_complete_alliance(self):
        """Open the parent menu once and preserve each independently enabled feature."""
        from test_authored_guild_training import PROFILE

        with self.serve(SCENE) as (_, game):
            role = game.create_role("local", "UnionConfig", {2: 0, 3: 1}, ())["id"]
        for propose, accept, training in product((False, True), repeat=3):
            factory = partial(
                GlobalGameServer,
                guild_alliance_propose=propose,
                guild_alliance_accept=accept,
                guild_training=PROFILE if training else None,
            )
            with (
                self.subTest(propose=propose, accept=accept, training=training),
                self.serve(
                    SCENE,
                    game_factory=factory,
                ) as (web, game),
            ):
                _, ticket = self.ticket(web, game_tests.TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                    config = self.take(client, 12035, repeated=True)
                    effective = sorted(field for field in config if field[0] in (40, 319, 930))
                    alliance = propose and accept
                    expected = [
                        (tag, 1)
                        for tag, enabled in ((40, training or alliance), (319, training), (930, alliance))
                        if enabled
                    ]
                    self.assertEqual(effective, expected)
