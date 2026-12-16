from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import partial
from threading import Event
from unittest import TestCase, main
from unittest.mock import patch

import test_global_game as fixture
from test_global_game import ACCOUNTS, OTHER_KEY, SPAWN, TEST_KEY, request

from pwm.game.global_game import GameHandler, GlobalGameServer, Scene
from pwm.game.local_round import ROUND_SECONDS, move_ball
from pwm.protocol.global_wire import integer, real, scalar_fields


def collect(client):
    client.send(1)
    results = {}
    while (packet := client.receive()) != (2, b""):
        msg, body = packet
        if msg == 1:
            client.send(2)
        else:
            results.setdefault(msg, []).append(body)
    return results


class CujuBoardTest(TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take = fixture.GlobalGameTest.take
    take_body = fixture.GlobalGameTest.take_body

    def test_authored_shot_needs_possession_and_publishes_one_goal_to_both_roles(self):
        """Alternate target-free shots and tackles, including a rejected early shot."""
        arena = Scene(464, (51.25, 50.06, 32.16), ball_round_id=1, shoot_at_opposing_goal=True)
        now = 1_800_000_000
        route = "/world/round"
        with self.serve(arena, game_factory=partial(GlobalGameServer, scene_players=True)) as (web, game):
            web.clock = lambda: now
            red = game.create_role("local", "RedTeam", {2: 0, 3: 4}, ())["id"]
            blue = game.create_role("second", "BlueTeam", {2: 1, 3: 1}, ())["id"]
            token_a, ticket_a = self.ticket(web, TEST_KEY)
            token_b, ticket_b = self.ticket(web, OTHER_KEY)
            for token, role in ((token_a, red), (token_b, blue)):
                self.assertEqual(
                    request(web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"})[0],
                    200,
                )
            self.assertEqual(
                request(web.server_port, "POST", route, token_a, {"action": "invite", "target": blue, "mode": "ball"})[
                    0
                ],
                201,
            )
            self.assertEqual(
                request(web.server_port, "POST", route, token_b, {"action": "accept", "round_id": 1})[0], 200
            )

            def ball():
                return request(web.server_port, "GET", route, token_b)[1]["rounds"][0]["ball"]

            def cast(client, skill):
                client.send(12890, integer(1, skill) + b"".join(real(tag, 0.0) for tag in range(3, 13)))
                return collect(client)

            with self.connect(game, ticket_a) as a, self.connect(game, ticket_b) as b:
                for client, role in ((a, red), (b, blue)):
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    collect(client)
                    client.send(10276, integer(1, 1))
                    self.assertEqual(len(collect(client)[13041]), 2)
                shoot, snatch = 911901, 912101
                cast(b, shoot)
                self.assertEqual(ball()["version"], 0)
                cast(a, shoot)
                self.assertEqual(ball()["position"], 1)
                cast(b, shoot)
                self.assertEqual(ball()["position"], 0)
                cast(a, shoot)
                self.assertEqual(ball()["version"], 2)
                now += 1
                cast(a, shoot)
                cast(a, snatch)
                now += 1
                cast(a, shoot)
                self.assertEqual(ball()["position"], 2)
                now += 9
                cast(a, snatch)
                for frames in (cast(a, shoot), collect(b)):
                    self.assertEqual(len(frames[13041]), 1)
                    score = dict(scalar_fields(frames[13041][0]))
                    self.assertEqual((score[1], score[6], score[7]), (red, 1, 0))
                    self.assertEqual(frames[10068], [b""])
                self.assertEqual(ball(), {"position": 0, "version": 7, "turn_id": None})
                self.assertNotIn(10068, cast(a, shoot))

    def test_idle_deadline_finishes_the_same_round_for_both_seats(self):
        """Settle a due ball round and deliver its result without a web request."""
        arena = Scene(464, (51.25, 50.06, 32.16), ball_round_id=1)
        factory = partial(GlobalGameServer, scene_players=True)
        now = 1_800_000_000
        route = "/world/round"
        with self.serve(arena, game_factory=factory) as (web, game):
            web.clock = lambda: now
            game.next_heartbeat = float("inf")
            red = game.create_role("local", "CujuDawn", {2: 0, 3: 4}, ())["id"]
            blue = game.create_role("second", "CujuDusk", {2: 1, 3: 1}, ())["id"]
            red_token, red_ticket = self.ticket(web, TEST_KEY)
            blue_token, blue_ticket = self.ticket(web, OTHER_KEY)
            for token, role in ((red_token, red), (blue_token, blue)):
                self.assertEqual(
                    request(web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"})[0],
                    200,
                )
            self.assertEqual(
                request(
                    web.server_port, "POST", route, red_token, {"action": "invite", "target": blue, "mode": "ball"}
                )[0],
                201,
            )
            self.assertEqual(
                request(web.server_port, "POST", route, blue_token, {"action": "accept", "round_id": 1})[0], 200
            )
            with self.connect(game, red_ticket) as a, self.connect(game, blue_ticket) as b:
                self.take(a, 10003)
                self.take(b, 10003)
                a.send(11271, integer(1, red))
                collect(a)
                a.send(10276, integer(1, 1))
                self.assertEqual(len(collect(a)[13041]), 2)
                collect(b)
                game.service_actions()
                game.publish_cuju_score(1)
                self.assertNotIn(13041, collect(b))
                b.send(11271, integer(1, blue))
                collect(b)
                b.send(10276, integer(1, 1))
                self.assertEqual(len(collect(b)[13041]), 2)
                a.send(12890, integer(1, 911901) + b"".join(real(tag, 0.0) for tag in range(3, 13)))
                self.assertNotIn(13041, collect(a))
                state = request(web.server_port, "GET", route, red_token)[1]["rounds"][0]
                self.assertEqual(state["ball"]["version"], 0)
                now += ROUND_SECONDS - 1
                for client in (a, b):
                    self.assertNotIn(10068, collect(client))
                now += 1
                for client in (a, b):
                    self.assertEqual(self.take_body(client, 10068), b"")
                    self.assertNotIn(10068, collect(client))
                with closing(web.connect()) as db:
                    self.assertEqual(
                        tuple(db.execute("SELECT finished, left_by FROM local_rounds").fetchone()), (1, None)
                    )

    def test_copy_and_cuju_results_are_ordered_with_a_concurrent_scene_transfer(self):
        """Hold scene identity through the write of the three completion frames."""
        scene, destination = Scene(11, SPAWN), Scene(464, (51.25, 50.06, 32.16))
        factory = partial(GlobalGameServer, scene_players=True)
        for opcode in (11977, 13041, 10068):
            with (
                self.subTest(opcode=opcode),
                self.serve(
                    scene,
                    extra_scenes=(destination,),
                    game_factory=factory,
                ) as (web, game),
            ):
                role = game.create_role("local", f"Fixture{opcode}", {2: 0, 3: 4}, ())["id"]
                _, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    collect(client)
                    client.send(10276, integer(1, 1))
                    collect(client)
                    handler = game.active_handler(web.account_for_session("local"), role)
                    entered, release, transfer_started = Event(), Event(), Event()
                    write = GameHandler.write_wire_frame

                    def blocked_write(peer, message, body):
                        if peer is handler and message == opcode:
                            entered.set()
                            if not release.wait(3):
                                raise OSError("Timed out waiting for fixture send release")
                        write(peer, message, body)

                    def transfer():
                        transfer_started.set()
                        return game.transfer_role("local", role, destination.class_id)

                    with patch.object(GameHandler, "write_wire_frame", blocked_write), ThreadPoolExecutor(1) as pool:
                        handler.reply(opcode, b"", expected_player=handler.scene_player)
                        try:
                            self.assertTrue(entered.wait(2))
                            moved = pool.submit(transfer)
                            self.assertTrue(transfer_started.wait(2))
                            with self.assertRaises(TimeoutError):
                                moved.result(timeout=0.25)
                        finally:
                            release.set()
                        self.assertTrue(moved.result(timeout=2))
                    self.assertIn(opcode, collect(client))

    def test_committed_goal_is_published_once_and_result_is_restored(self):
        accounts = ACCOUNTS | {"viewer": "Cuju-third-player-test-key-for-board-case"}
        factory = partial(GlobalGameServer, scene_players=True)
        now = 1_800_000_000
        route = "/world/round"

        def select_http(web, token, role):
            status, state = request(
                web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
            )
            self.assertEqual(status, 200, state)

        def select_tcp(client, role):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            collect(client)
            client.send(10276, integer(1, 1))
            return collect(client)

        with self.serve(Scene(464, (51.25, 50.06, 32.16)), accounts=accounts, game_factory=factory) as (web, game):
            web.clock = lambda: now
            red = game.create_role("local", "CujuRed", {2: 0, 3: 4}, ())["id"]
            blue = game.create_role("second", "CujuBlue", {2: 1, 3: 1}, ())["id"]
            viewer = game.create_role("viewer", "CujuViewer", {2: 0, 3: 4}, ())["id"]
            token, _ = self.ticket(web, TEST_KEY)
            select_http(web, token, red)
            status, reply = request(
                web.server_port, "POST", route, token, {"action": "invite", "target": blue, "mode": "ball"}
            )
            self.assertEqual(status, 201, reply)
            round_id = reply["round"]["id"]

        arena = Scene(464, (51.25, 50.06, 32.16), ball_round_id=round_id)
        elsewhere = Scene(11, SPAWN, ball_round_id=round_id)
        run = partial(self.serve, arena, extra_scenes=(elsewhere,), accounts=accounts, game_factory=factory)
        with run() as (web, game):
            web.clock = lambda: now
            red_token, red_ticket = self.ticket(web, TEST_KEY)
            blue_token, blue_ticket = self.ticket(web, OTHER_KEY)
            _, viewer_ticket = self.ticket(web, accounts["viewer"])
            select_http(web, red_token, red)
            select_http(web, blue_token, blue)
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_roles SET scene_class = 11 WHERE character_id = ?", (viewer,))
            with (
                self.connect(game, red_ticket) as a,
                self.connect(game, blue_ticket) as b,
                self.connect(game, viewer_ticket) as c,
            ):
                for client, role in ((a, red), (b, blue), (c, viewer)):
                    self.assertNotIn(13041, select_tcp(client, role))
                status, state = request(
                    web.server_port, "POST", route, blue_token, {"action": "accept", "round_id": round_id}
                )
                self.assertEqual(status, 200, state)
                original = [
                    {1: red, 2: 4, 3: b"CujuRed", 4: 0, 5: 1, 6: 0, 7: 0, 8: 0},
                    {1: blue, 2: 1, 3: b"CujuBlue", 4: 0, 5: 2, 6: 0, 7: 0, 8: 1},
                ]
                for client in (a, b):
                    self.assertEqual([dict(scalar_fields(body)) for body in collect(client)[13041]], original)
                goal = {**original[0], 4: 1, 6: 1}
                for version, token in enumerate((red_token, blue_token, red_token)):
                    move = {"action": "move_ball", "round_id": round_id, "direction": 1, "version": version}
                    if version == 2:
                        stored, finish = Event(), Event()

                        def hold_final_goal(*args):
                            saved = move_ball(*args)
                            stored.set()
                            if not finish.wait(3):
                                raise AssertionError("The fixture did not release its final goal")
                            return saved

                        with patch("pwm.game.local_round.move_ball", hold_final_goal), ThreadPoolExecutor(1) as pool:
                            pending = pool.submit(request, web.server_port, "POST", route, token, move)
                            try:
                                self.assertTrue(stored.wait(2))
                                now += ROUND_SECONDS
                                game.service_actions()
                            finally:
                                finish.set()
                            status, outcome = pending.result(timeout=3)
                    else:
                        status, outcome = request(web.server_port, "POST", route, token, move)
                    self.assertEqual(status, 200, outcome)
                    for client in (a, b):
                        seen = collect(client)
                        self.assertEqual(
                            [dict(scalar_fields(body)) for body in seen.get(13041, [])], [goal] if version == 2 else []
                        )
                        self.assertEqual(seen.get(10068), [b""] if version == 2 else None)
                self.assertEqual(outcome["round"]["ball"], {"position": 0, "version": 3, "turn_id": None})
                self.assertEqual(outcome["round"]["result"], {"winner_id": red, "draw": False})
                status, _ = request(web.server_port, "POST", route, red_token, move)
                self.assertEqual(status, 409)
                for client in (a, b, c):
                    self.assertFalse({13041, 10068} & collect(client).keys())

        with run() as (web, game):
            web.clock = lambda: now
            for role, key in ((red, TEST_KEY), (blue, OTHER_KEY)):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    restored = select_tcp(client, role)
                    self.assertEqual(
                        [dict(scalar_fields(body)) for body in restored[13041]], [goal, {**original[1], 6: 1}]
                    )
                    self.assertEqual(restored[10068], [b""])
                    client.send(10276, integer(1, 1))
                    self.assertFalse({13041, 10068} & collect(client).keys())
                    if role == blue:
                        self.assertTrue(game.transfer_role("second", blue, 11))
                        collect(client)
                        client.send(10276, integer(1, 1))
                        self.assertFalse({13041, 10068} & collect(client).keys())
                        game.publish_cuju_score(round_id)
                        self.assertFalse({13041, 10068} & collect(client).keys())


if __name__ == "__main__":
    main(defaultTest="CujuBoardTest.test_committed_goal_is_published_once_and_result_is_restored")
