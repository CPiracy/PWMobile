from contextlib import closing
from functools import partial
from unittest import TestCase, main

from global_game import GlobalGameServer, Scene
from global_wire import integer, scalar_fields
import test_global_game as fixture
from test_global_game import ACCOUNTS, OTHER_KEY, SPAWN, TEST_KEY, request


def collect(client):
    client.send(1)
    results = {}
    while (packet := client.receive()) != (2, b''):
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

    def test_committed_goal_is_published_once_and_result_is_restored(self):
        accounts = ACCOUNTS | {'viewer': 'Cuju-third-player-test-key-for-board-case'}
        factory = partial(GlobalGameServer, scene_players=True)
        now = 1_800_000_000
        route = '/world/round'

        def select_http(web, token, role):
            status, state = request(web.server_port, 'POST', '/world/enter', token,
                                    {'character_id': role, 'locale': 'EN'})
            self.assertEqual(status, 200, state)

        def select_tcp(client, role):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            collect(client)
            client.send(10276, integer(1, 1))
            return collect(client)

        with self.serve(Scene(464, (51.25, 50.06, 32.16)), accounts=accounts, game_factory=factory) as (web, game):
            web.clock = lambda: now
            red = game.create_role('local', 'CujuRed', {2: 0, 3: 4}, ())['id']
            blue = game.create_role('second', 'CujuBlue', {2: 1, 3: 1}, ())['id']
            viewer = game.create_role('viewer', 'CujuViewer', {2: 0, 3: 4}, ())['id']
            token, _ = self.ticket(web, TEST_KEY)
            select_http(web, token, red)
            status, reply = request(web.server_port, 'POST', route, token,
                                    {'action': 'invite', 'target': blue, 'mode': 'ball'})
            self.assertEqual(status, 201, reply)
            round_id = reply['round']['id']

        arena = Scene(464, (51.25, 50.06, 32.16), ball_round_id=round_id)
        elsewhere = Scene(11, SPAWN, ball_round_id=round_id)
        run = partial(self.serve, arena, extra_scenes=(elsewhere,), accounts=accounts, game_factory=factory)
        with run() as (web, game):
            web.clock = lambda: now
            red_token, red_ticket = self.ticket(web, TEST_KEY)
            blue_token, blue_ticket = self.ticket(web, OTHER_KEY)
            _, viewer_ticket = self.ticket(web, accounts['viewer'])
            select_http(web, red_token, red)
            select_http(web, blue_token, blue)
            with closing(web.connect()) as db, db:
                db.execute('UPDATE global_roles SET scene_class = 11 WHERE character_id = ?', (viewer,))
            with self.connect(game, red_ticket) as a, self.connect(game, blue_ticket) as b, \
                    self.connect(game, viewer_ticket) as c:
                for client, role in ((a, red), (b, blue), (c, viewer)):
                    self.assertNotIn(13041, select_tcp(client, role))
                status, state = request(web.server_port, 'POST', route, blue_token,
                                        {'action': 'accept', 'round_id': round_id})
                self.assertEqual(status, 200, state)
                original = [{1: red, 2: 4, 3: b'CujuRed', 4: 0, 5: 1, 6: 0, 7: 0, 8: 0},
                            {1: blue, 2: 1, 3: b'CujuBlue', 4: 0, 5: 2, 6: 0, 7: 0, 8: 1}]
                for client in (a, b):
                    self.assertEqual([dict(scalar_fields(body)) for body in collect(client)[13041]], original)
                goal = {**original[0], 4: 1, 6: 1}
                for version, token in enumerate((red_token, blue_token, red_token)):
                    move = {'action': 'move_ball', 'round_id': round_id, 'direction': 1, 'version': version}
                    status, outcome = request(web.server_port, 'POST', route, token, move)
                    self.assertEqual(status, 200, outcome)
                    for client in (a, b):
                        seen = collect(client)
                        self.assertEqual([dict(scalar_fields(body)) for body in seen.get(13041, [])],
                                         [goal] if version == 2 else [])
                        self.assertEqual(seen.get(10068), [b''] if version == 2 else None)
                self.assertEqual(outcome['round']['ball'], {'position': 0, 'version': 3, 'turn_id': None})
                self.assertEqual(outcome['round']['result'], {'winner_id': red, 'draw': False})
                status, _ = request(web.server_port, 'POST', route, red_token, move)
                self.assertEqual(status, 409)
                for client in (a, b, c):
                    self.assertFalse({13041, 10068} & collect(client).keys())

        with run() as (web, game):
            web.clock = lambda: now
            for role, key in ((red, TEST_KEY), (blue, OTHER_KEY)):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    restored = select_tcp(client, role)
                    self.assertEqual([dict(scalar_fields(body)) for body in restored[13041]],
                                     [goal, {**original[1], 6: 1}])
                    self.assertEqual(restored[10068], [b''])
                    client.send(10276, integer(1, 1))
                    self.assertFalse({13041, 10068} & collect(client).keys())
                    if role == blue:
                        self.assertTrue(game.transfer_role('second', blue, 11))
                        collect(client)
                        client.send(10276, integer(1, 1))
                        self.assertFalse({13041, 10068} & collect(client).keys())
                        game.publish_cuju_score(round_id)
                        self.assertFalse({13041, 10068} & collect(client).keys())


if __name__ == '__main__':
    main(defaultTest='CujuBoardTest.test_committed_goal_is_published_once_and_result_is_restored')
