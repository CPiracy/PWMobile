"""Enter a configured Cuju round by the documented native signup request."""

from contextlib import ExitStack
from functools import partial
import unittest

from global_game import GlobalGameServer, Scene
from global_wire import integer, real, scalar_fields
import test_global_game as fixture
import test_global_practice as practice_fixture


class CujuAdmissionTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_native_signup_admits_only_the_accepted_round_and_keeps_its_initial_ball(self):
        lobby_id, arena_id, round_id = 9630, 464, 1
        now = 1000
        lobby = Scene(lobby_id, (0, 0, 0), practice_admission={"scene_class": arena_id, "role_ids": [1, 2]})
        arena = Scene(arena_id, (2, 0, 0), instance=37, exit_to=lobby_id, ball_round_id=round_id)
        accounts = fixture.ACCOUNTS | {"visitor": "synthetic-third-account-for-cuju-signup"}
        serve = partial(self.serve, lobby, accounts=accounts, extra_scenes=(arena,),
                        game_factory=partial(GlobalGameServer, scene_players=True))

        def verify_denied(client, command=10120, payload=b""):
            client.send(command, payload)
            self.assertTrue({10954, 13041, 10068}.isdisjoint(dict(self.replies(client))))

        def assert_initial_board(packets):
            board = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 13041]
            self.assertEqual([(fields[1], fields[5], fields[4], fields[6], fields[7]) for fields in board],
                             [(1, 1, 0, 0, 0), (2, 2, 0, 0, 0)])

        def ball_for(token):
            status, state = fixture.request(web.server_port, "GET", "/world/round", token)
            self.assertEqual(status, 200, state)
            match, = state["rounds"]
            return match["ball"]

        with serve() as (web, game), ExitStack() as stack:
            web.clock = lambda: now
            tokens, clients = [], []
            for role, key in enumerate(accounts.values(), start=1):
                token, ticket = self.ticket(web, key)
                tokens.append(token)
                client = stack.enter_context(self.connect(game, ticket))
                clients.append(client)
                self.take(client, 10003)
                self.assertEqual(self.create(client, f"CujuSignup{role}"), role)
                self.read_scene(client, role, class_id=lobby_id)
                verify_denied(client)
                client.send(10276, integer(1, 1))
                self.replies(client)
                self.assertEqual(fixture.request(web.server_port, "POST", "/world/enter", token,
                                                 {"character_id": role, "locale": "EN"})[0], 200)
            first, second, visitor = clients
            verify_denied(first)
            verify_denied(first, 11449)
            status, proposed = fixture.request(web.server_port, "POST", "/world/round", tokens[0],
                                               {"action": "invite", "target": 2, "mode": "ball"})
            self.assertEqual(status, 201, proposed)
            self.assertEqual(proposed["round"]["id"], round_id)
            verify_denied(first)
            verify_denied(second)
            status, accepted = fixture.request(web.server_port, "POST", "/world/round", tokens[1],
                                               {"action": "accept", "round_id": round_id})
            self.assertEqual(status, 200, accepted)
            initial = {"position": 0, "version": 0, "turn_id": 1}
            self.assertEqual(accepted["round"]["ball"], initial)
            verify_denied(first, payload=integer(1, round_id))
            verify_denied(second, 11449)
            verify_denied(visitor)

            for role, client in enumerate((first, second), 1):
                client.send(10120)
                assigned, = [dict(scalar_fields(body)) for opcode, body in self.replies(client) if opcode == 10954]
                self.assertEqual((assigned[1], assigned[2], assigned[5]), (arena_id, arena.instance, role))
                client.send(10276, integer(1, 1))
                assert_initial_board(self.replies(client))
            self.assertEqual([ball_for(token) for token in tokens[:2]], [initial, initial])
            protect = integer(1, 912001) + b"".join(real(tag, 0.0) for tag in range(3, 13))
            second.send(12890, protect)
            self.replies(second)
            self.assertEqual(ball_for(tokens[0]), initial)
            first.send(12890, protect)
            self.replies(first)
            self.assertEqual(ball_for(tokens[1]), initial | {"protected_until": now + 5})

        with serve() as (web, game):
            web.clock = lambda: now
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, 2))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, 2, class_id=arena_id), arena.spawn)
                client.send(10276, integer(1, 1))
                assert_initial_board(self.replies(client))
                client.send(10449)
                returned = dict(scalar_fields(dict(self.replies(client))[10954]))
                self.assertEqual((returned[1], returned[5]), (lobby_id, 2))
                client.send(10276, integer(1, 1))
                self.replies(client)
                now = accepted["round"]["deadline"]
                verify_denied(client)
