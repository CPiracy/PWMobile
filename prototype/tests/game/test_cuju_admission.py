"""Enter a configured Cuju round by the documented native signup request."""

import unittest
from contextlib import ExitStack, closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.examples import example_body

from pwm.game.global_game import GlobalGameServer, Scene
from pwm.protocol.global_wire import integer, real, scalar_fields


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

    def test_active_round_routing_requires_a_dedicated_return_to_the_lobby(self):
        """Reject conflicting sources of the arena assignment."""
        route = {"scene_class": 464, "use_active_round": True}
        lobby = Scene(9630, (0, 0, 0), practice_admission=route)
        for override in ({"scene_class": 147}, {"role_ids": [1, 2]}, {"use_active_round": 1}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                Scene(9630, (0, 0, 0), practice_admission=route | override)
        assisted = Scene(464, (2, 0, 0), exit_to=9630, shoot_at_opposing_goal=True)
        with self.serve(lobby, extra_scenes=(assisted,)) as (_, game):
            self.assertTrue(game.has_cuju_round)
        with self.assertRaises(ValueError):
            with self.serve(Scene(9630, (0, 0, 0)), extra_scenes=(assisted,)):
                self.fail("An arena cannot assist shots without a round source")
        for arena in (Scene(464, (2, 0, 0)), Scene(464, (2, 0, 0), exit_to=9630, ball_round_id=1)):
            with self.subTest(arena=arena), self.assertRaises(ValueError):
                with self.serve(lobby, extra_scenes=(arena,)):
                    self.fail("Conflicting assignment accepted")

    def test_native_signup_admits_only_the_accepted_round_and_keeps_its_initial_ball(self):
        lobby_id, arena_id, round_id = 9630, 464, 1
        now = 1000
        lobby = Scene(lobby_id, (0, 0, 0), practice_admission={"scene_class": arena_id, "role_ids": [1, 2]})
        arena = Scene(arena_id, (2, 0, 0), instance=37, exit_to=lobby_id, ball_round_id=round_id)
        accounts = fixture.ACCOUNTS | {"visitor": "synthetic-third-account-for-cuju-signup"}
        serve = partial(
            self.serve,
            lobby,
            accounts=accounts,
            extra_scenes=(arena,),
            game_factory=partial(GlobalGameServer, scene_players=True),
        )

        def verify_denied(client, command=10120, payload=b""):
            client.send(command, payload)
            self.assertTrue({10954, 13041, 10068}.isdisjoint(dict(self.replies(client))))

        def assert_initial_board(packets):
            board = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 13041]
            self.assertEqual(
                [(fields[1], fields[5], fields[4], fields[6], fields[7]) for fields in board],
                [(1, 1, 0, 0, 0), (2, 2, 0, 0, 0)],
            )

        def ball_for(token):
            status, state = fixture.request(web.server_port, "GET", "/world/round", token)
            self.assertEqual(status, 200, state)
            (match,) = state["rounds"]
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
                self.assertEqual(
                    fixture.request(
                        web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
                    )[0],
                    200,
                )
            first, second, visitor = clients
            verify_denied(first)
            verify_denied(first, 11449)
            status, proposed = fixture.request(
                web.server_port, "POST", "/world/round", tokens[0], {"action": "invite", "target": 2, "mode": "ball"}
            )
            self.assertEqual(status, 201, proposed)
            self.assertEqual(proposed["round"]["id"], round_id)
            verify_denied(first)
            verify_denied(second)
            status, accepted = fixture.request(
                web.server_port, "POST", "/world/round", tokens[1], {"action": "accept", "round_id": round_id}
            )
            self.assertEqual(status, 200, accepted)
            initial = {"position": 0, "version": 0, "turn_id": 1}
            self.assertEqual(accepted["round"]["ball"], initial)
            verify_denied(first, payload=integer(1, round_id))
            verify_denied(second, 11449)
            verify_denied(visitor)

            for role, client in enumerate((first, second), 1):
                client.send(10120, example_body(10120, "sign_up"))
                (assigned,) = [dict(scalar_fields(body)) for opcode, body in self.replies(client) if opcode == 10954]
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

    def test_reused_arena_requires_signup_for_the_next_round_with_reversed_sides(self):
        """Keep arena entry and its first scoreboard tied to the accepted round."""
        lobby = Scene(9630, (0, 0, 0), practice_admission={"scene_class": 464, "role_ids": [1, 2]})
        factory = partial(GlobalGameServer, scene_players=True)
        route = "/world/round"
        now = 1000

        def serve(round_id):
            """Reuse the arena class and instance while changing its round."""
            arena = Scene(464, (2, 0, 0), instance=37, exit_to=lobby.class_id, ball_round_id=round_id)
            return self.serve(lobby, extra_scenes=(arena,), game_factory=factory)

        def post(web, token, body, expected):
            """Send a private-round action and return its verified response."""
            status, state = fixture.request(web.server_port, "POST", route, token, body)
            self.assertEqual(status, expected, state)
            return state["round"]

        def launch(web, game, stack, role, key, scene, *, create=False):
            """Select the same role on HTTP and the game socket."""
            token, ticket = self.ticket(web, key)
            client = stack.enter_context(self.connect(game, ticket))
            self.take(client, 10003)
            if create:
                self.assertEqual(self.create(client, f"CujuRematch{role}"), role)
            else:
                client.send(11271, integer(1, role))
                self.take(client, 12354)
            self.read_scene(client, role, class_id=scene)
            client.send(10276, integer(1, 1))
            packets = self.replies(client)
            status, state = fixture.request(
                web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
            )
            self.assertEqual(status, 200, state)
            return token, client, packets

        def signup(client, role):
            """Acknowledge assignment to the Cuju arena and return its board."""
            client.send(10120, example_body(10120, "sign_up"))
            assignment = dict(scalar_fields(dict(self.replies(client))[10954]))
            self.assertEqual((assignment[1], assignment[2], assignment[5]), (464, 37, role))
            client.send(10276, integer(1, 1))
            return self.replies(client)

        def assert_board(packets, players):
            """Check all side assignments and both zero scores."""
            board = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 13041]
            self.assertEqual(
                [(fields[1], fields[5], fields[4], fields[6], fields[7]) for fields in board],
                [(players[0], 1, 0, 0, 0), (players[1], 2, 0, 0, 0)],
            )
            self.assertNotIn(10068, dict(packets))

        with serve(1) as (web, game), ExitStack() as stack:
            web.clock = lambda: now
            left, first, _ = launch(web, game, stack, 1, fixture.TEST_KEY, lobby.class_id, create=True)
            right, second, _ = launch(web, game, stack, 2, fixture.OTHER_KEY, lobby.class_id, create=True)
            match = post(web, left, {"action": "invite", "target": 2, "mode": "ball"}, 201)
            self.assertEqual(match["id"], 1)
            post(web, right, {"action": "accept", "round_id": match["id"]}, 200)
            for role, client in ((1, first), (2, second)):
                assert_board(signup(client, role), (1, 2))
            finished = post(web, right, {"action": "leave", "round_id": match["id"]}, 200)
            self.assertEqual(finished["result"]["winner_id"], 1)
            second.send(10449)
            self.assertEqual(dict(scalar_fields(dict(self.replies(second))[10954]))[1], lobby.class_id)
            with closing(web.connect()) as database:
                self.assertEqual(
                    [
                        tuple(row)
                        for row in database.execute("""
                    SELECT character_id, round_id FROM global_cuju_entries
                """)
                    ],
                    [(1, match["id"])],
                )
            next_match = post(web, right, {"action": "invite", "target": 1, "mode": "ball"}, 201)

        with serve(next_match["id"]) as (web, game), ExitStack() as stack:
            web.clock = lambda: now
            left, first, _ = launch(web, game, stack, 1, fixture.TEST_KEY, lobby.class_id)
            _, second, _ = launch(web, game, stack, 2, fixture.OTHER_KEY, lobby.class_id)
            first.send(10120)
            self.assertTrue({10954, 13041}.isdisjoint(dict(self.replies(first))))
            accepted = post(web, left, {"action": "accept", "round_id": next_match["id"]}, 200)
            self.assertEqual(accepted["ball"], {"position": 0, "version": 0, "turn_id": 2})
            for role, client in ((1, first), (2, second)):
                assert_board(signup(client, role), (2, 1))

        with serve(next_match["id"]) as (web, game), ExitStack() as stack:
            web.clock = lambda: now
            _, _, packets = launch(web, game, stack, 1, fixture.TEST_KEY, 464)
            assert_board(packets, (2, 1))
