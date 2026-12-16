"""Keep the native Cuju board aligned when a participant leaves a round."""

import socket
import unittest
from contextlib import ExitStack, closing, contextmanager
from functools import partial
from time import sleep

import test_global_game as fixture
import test_global_practice as practice_fixture

from pwm.game.global_game import GlobalGameServer, Scene
from pwm.protocol.global_wire import integer, scalar_fields


class CujuRoundExitTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    @contextmanager
    def active_match(self, *, target_score=None, use_active_round=False):
        """Set up two accepted Cuju participants with live TCP scene entries."""
        lobby_id, arena_id = 9630, 464
        admission = {"use_active_round": True} if use_active_round else {"role_ids": [1, 2]}
        lobby = Scene(lobby_id, (0, 0, 0), practice_admission={"scene_class": arena_id, **admission})
        arena = Scene(arena_id, (2, 0, 0), instance=37, exit_to=lobby_id, ball_round_id=None if use_active_round else 1)
        serve = partial(
            self.serve, lobby, extra_scenes=(arena,), game_factory=partial(GlobalGameServer, scene_players=True)
        )

        with serve() as (web, game), ExitStack() as stack:
            clock = [1_000]
            web.clock = lambda: clock[0]
            tokens, clients = [], []
            for role, key in enumerate((fixture.TEST_KEY, fixture.OTHER_KEY), start=1):
                token, ticket = self.ticket(web, key)
                tokens.append(token)
                client = stack.enter_context(self.connect(game, ticket))
                clients.append(client)
                self.take(client, 10003)
                self.assertEqual(self.create(client, f"CujuRound{role}"), role)
                self.read_scene(client, role, class_id=lobby_id)
                client.send(10276, integer(1, 1))
                self.replies(client)
                status, _ = fixture.request(
                    web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
                )
                self.assertEqual(status, 200)
            body = {"action": "invite", "target": 2, "mode": "ball"}
            if target_score is not None:
                body["target_score"] = target_score
            status, invitation = fixture.request(web.server_port, "POST", "/world/round", tokens[0], body)
            self.assertEqual(status, 201)
            round_id = invitation["round"]["id"]
            status, accepted = fixture.request(
                web.server_port, "POST", "/world/round", tokens[1], {"action": "accept", "round_id": round_id}
            )
            self.assertEqual(status, 200)
            for role, client in enumerate(clients, start=1):
                client.send(10120)
                assignment = dict(scalar_fields(dict(self.replies(client))[10954]))
                self.assertEqual((assignment[1], assignment[5]), (arena_id, role))
                client.send(10276, integer(1, 1))
                board = self.replies(client)
                self.assertEqual(len([packet for packet in board if packet[0] == 13041]), 2)
            yield web, game, tokens, clients, round_id, accepted, clock, lobby_id, arena_id

    def test_http_leave_with_an_uneven_score_has_no_native_forfeit_representation(self):
        with self.active_match(target_score=2) as (web, _, tokens, clients, round_id, accepted, _, _, _):
            self.assertEqual(accepted["round"]["ball"], {"position": 0, "version": 0, "turn_id": 1})
            for version, role in enumerate((1, 2, 1)):
                status, updated = fixture.request(
                    web.server_port,
                    "POST",
                    "/world/round",
                    tokens[role - 1],
                    {
                        "action": "move_ball",
                        "round_id": round_id,
                        "direction": 1,
                        "version": version,
                    },
                )
                self.assertEqual(status, 200, updated)
            for client in clients:
                packets = self.replies(client)
                scores = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 13041]
                self.assertEqual([(entry[1], entry[4]) for entry in scores], [(1, 1)])

            status, left = fixture.request(
                web.server_port, "POST", "/world/round", tokens[0], {"action": "leave", "round_id": round_id}
            )
            self.assertEqual(status, 200)
            self.assertEqual(
                left["round"]["result"],
                {
                    "winner_id": 2,
                    "draw": False,
                    "left_by": 1,
                },
            )

            for client in clients:
                self.assertNotIn(10068, dict(self.replies(client)))

    def test_native_leave_finalizes_the_cuju_round_using_existing_forfeit_rules(self):
        with self.active_match() as (web, _, tokens, clients, round_id, _, _, lobby_id, _):
            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_cuju_leave BEFORE UPDATE OF finished ON local_rounds
                    WHEN NEW.left_by IS NOT NULL BEGIN SELECT RAISE(IGNORE); END
                """)
            clients[1].send(10449)
            self.assertNotIn(10954, dict(self.replies(clients[1])))
            with closing(web.connect()) as database:
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT finished, left_by FROM local_rounds WHERE id = ?",
                            (round_id,),
                        ).fetchone()
                    ),
                    (0, None),
                )
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT round_id FROM global_cuju_entries WHERE character_id = 2",
                        ).fetchone()
                    ),
                    (round_id,),
                )
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_cuju_leave")
            clients[1].send(10449)
            self.assertEqual(dict(scalar_fields(dict(self.replies(clients[1]))[10954]))[1], lobby_id)

            with closing(web.connect()) as database:
                finished, left_by = database.execute(
                    "SELECT finished, left_by FROM local_rounds WHERE id = ?",
                    (round_id,),
                ).fetchone()
            self.assertEqual((finished, left_by), (1, 2))
            status, repeated = fixture.request(
                web.server_port, "POST", "/world/round", tokens[1], {"action": "leave", "round_id": round_id}
            )
            self.assertEqual((status, repeated), (409, {"error": "round_finished"}))
            status, next_match = fixture.request(
                web.server_port, "POST", "/world/round", tokens[1], {"action": "invite", "target": 1, "mode": "ball"}
            )
            self.assertEqual(status, 201)
            next_id = next_match["round"]["id"]
            status, waiting = fixture.request(
                web.server_port,
                "POST",
                "/world/round",
                tokens[0],
                {
                    "action": "move_ball",
                    "round_id": next_id,
                    "direction": 1,
                    "version": 0,
                },
            )
            self.assertEqual((status, waiting), (409, {"error": "round_not_started"}))
            status, accepted = fixture.request(
                web.server_port,
                "POST",
                "/world/round",
                tokens[0],
                {
                    "action": "accept",
                    "round_id": next_id,
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(accepted["round"]["ball"], {"position": 0, "version": 0, "turn_id": 2})

    def test_native_leave_rolls_back_if_cuju_entry_remains(self):
        """Keep the live match and its position until native Leave can commit."""
        with self.active_match(use_active_round=True) as (web, _, tokens, clients, round_id, _, _, lobby_id, _):

            def saved_leave_state(database):
                """Read the three records that have to change together."""
                row = database.execute("""
                    SELECT e.round_id, r.finished, r.left_by, p.scene_class, p.scene_instance, p.x, p.y, p.z
                    FROM global_cuju_entries e JOIN local_rounds r ON r.id = e.round_id
                    JOIN global_roles p ON p.character_id = e.character_id WHERE e.character_id = 1
                """).fetchone()
                return tuple(row)

            with closing(web.connect()) as database:
                before = saved_leave_state(database)
                with database:
                    database.execute("""
                        CREATE TRIGGER skip_cuju_entry_delete BEFORE DELETE ON global_cuju_entries
                        WHEN OLD.character_id = 1 BEGIN SELECT RAISE(IGNORE); END
                    """)
                clients[0].send(10449)
                packets = dict(self.replies(clients[0]))
                self.assertEqual((10954 in packets, saved_leave_state(database)), (False, before))
                with database:
                    database.execute("DROP TRIGGER skip_cuju_entry_delete")
                clients[0].send(10449)
                self.assertEqual(dict(scalar_fields(dict(self.replies(clients[0]))[10954]))[1], lobby_id)
                self.assertIsNone(
                    database.execute(
                        "SELECT round_id FROM global_cuju_entries WHERE character_id = 1",
                    ).fetchone()
                )

            status, state = fixture.request(web.server_port, "GET", "/world/round", tokens[1])
            self.assertEqual(status, 200, state)
            (match,) = state["rounds"]
            self.assertEqual(
                (match["id"], match["result"]),
                (
                    round_id,
                    {
                        "winner_id": 2,
                        "draw": False,
                        "left_by": 1,
                    },
                ),
            )

    def test_disconnect_does_not_count_as_an_explicit_round_leave(self):
        with self.active_match() as (web, game, tokens, clients, round_id, _, _, lobby_id, arena_id):
            clients[1].socket.shutdown(socket.SHUT_RDWR)
            clients[1].stream.close()
            clients[1].socket.close()
            account = game.world.account_for_session("second")
            for _ in range(100):
                if account.game_socket is None:
                    break
                sleep(0.01)
            self.assertIsNone(account.game_socket)
            with closing(web.connect()) as database:
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT finished, left_by FROM local_rounds WHERE id = ?",
                            (round_id,),
                        ).fetchone()
                    ),
                    (0, None),
                )

            _, ticket = self.ticket(web, fixture.OTHER_KEY)
            with self.connect(game, ticket) as reconnected:
                self.take(reconnected, 10003)
                reconnected.send(11271, integer(1, 2))
                self.take(reconnected, 12354)
                self.read_scene(reconnected, 2, class_id=arena_id)
                reconnected.send(10276, integer(1, 1))
                self.replies(reconnected)
                with closing(web.connect()) as database:
                    self.assertEqual(
                        tuple(
                            database.execute(
                                "SELECT finished, left_by FROM local_rounds WHERE id = ?",
                                (round_id,),
                            ).fetchone()
                        ),
                        (0, None),
                    )
                reconnected.send(10449)
                self.assertEqual(dict(scalar_fields(dict(self.replies(reconnected))[10954]))[1], lobby_id)
                with closing(web.connect()) as database:
                    self.assertEqual(
                        tuple(
                            database.execute(
                                "SELECT finished, left_by FROM local_rounds WHERE id = ?",
                                (round_id,),
                            ).fetchone()
                        ),
                        (1, 2),
                    )

    def test_deadline_result_takes_precedence_over_native_leave(self):
        with self.active_match() as (web, _, _, clients, round_id, accepted, clock, lobby_id, _):
            clock[0] = accepted["round"]["deadline"]
            clients[1].send(10449)
            self.assertEqual(dict(scalar_fields(dict(self.replies(clients[1]))[10954]))[1], lobby_id)
            with closing(web.connect()) as database:
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT finished, left_by FROM local_rounds WHERE id = ?",
                            (round_id,),
                        ).fetchone()
                    ),
                    (1, None),
                )


if __name__ == "__main__":
    unittest.main()
