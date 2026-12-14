"""Route native Cuju signups through a role's single active local round."""

from contextlib import ExitStack, closing
from functools import partial
import unittest

from global_game import GlobalGameServer, Scene
from global_wire import integer, real, scalar_fields
import test_global_game as fixture
import test_global_practice as practice_fixture
from test_local_world import request


LOBBY = 9630
ARENA = 464
SPAWN = (2, 0, 0)
EXTRA_KEYS = {
    "third": "third-cuju-round-routing-test-account-key",
    "fourth": "fourth-cuju-round-routing-test-account-key",
    "outsider": "outsider-cuju-round-routing-test-account-key",
}
ACCOUNTS = fixture.ACCOUNTS | EXTRA_KEYS


class CujuRoundRoutingTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    replies = practice_fixture.GlobalPracticeTest.replies

    def scenes(self):
        """Build the opt-in lobby and the shared Cuju arena."""
        lobby = Scene(LOBBY, (0, 0, 0), practice_admission={
            "scene_class": ARENA, "use_active_round": True,
        })
        arena = Scene(ARENA, SPAWN, exit_to=LOBBY, shoot_at_opposing_goal=True)
        return lobby, arena

    def create_roles(self, game):
        """Create one local role for each synthetic account."""
        return {
            account: game.create_role(account, f"CujuRoute{index}",
                                      {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for index, account in enumerate(ACCOUNTS, 1)
        }

    def connect_roles(self, web, game, roles, stack):
        """Select each account's role in the lobby and return its credentials and socket."""
        connected = {}
        for account, role_id in roles.items():
            token, ticket = self.ticket(web, ACCOUNTS[account])
            client = stack.enter_context(self.connect(game, ticket))
            self.take(client, 10003)
            client.send(11271, integer(1, role_id))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role_id})
            self.take(client, 12035)
            self.assertEqual(self.take(client, 10954)[1], LOBBY)
            self.take(client, 12507)
            client.send(10276, integer(1, 1))
            self.replies(client)
            self.assertEqual(request(web.server_port, "POST", "/world/enter", token,
                                     {"character_id": role_id, "locale": "EN"})[0], 200)
            connected[account] = {"token": token, "client": client}
        return connected

    def accept_ball_round(self, web, connected, first, second, roles):
        """Accept one synthetic round for the indicated roles."""
        status, pending = request(
            web.server_port, "POST", "/world/round", connected[first]["token"],
            {"action": "invite", "target": roles[second], "mode": "ball"},
        )
        self.assertEqual(status, 201, pending)
        status, accepted = request(
            web.server_port, "POST", "/world/round", connected[second]["token"],
            {"action": "accept", "round_id": pending["round"]["id"]},
        )
        self.assertEqual(status, 200, accepted)
        return pending["round"]["id"]

    def signup(self, client, role_id, round_id, players):
        """Check the native assignment and initial board for one accepted round."""
        client.send(10120)
        packets = self.replies(client)
        assigned, = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 10954]
        self.assertEqual((assigned[1], assigned[2], assigned[5]), (ARENA, round_id, role_id))
        client.send(10276, integer(1, 1))
        packets = self.replies(client)
        board = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 13041]
        self.assertEqual([(fields[1], fields[5], fields[4], fields[6], fields[7]) for fields in board], [
            (players[0], 1, 0, 0, 0), (players[1], 2, 0, 0, 0),
        ])
        self.assertNotIn(10068, dict(packets))

    def test_pairs_route_to_separate_instances_and_restore_after_reconnect(self):
        lobby, arena = self.scenes()
        factory = partial(GlobalGameServer, scene_players=True)
        serve = partial(self.serve, lobby, accounts=ACCOUNTS, extra_scenes=(arena,), game_factory=factory)

        with serve() as (web, game), ExitStack() as stack:
            web.clock = lambda: 1_000
            roles = self.create_roles(game)
            connected = self.connect_roles(web, game, roles, stack)
            first_round = self.accept_ball_round(web, connected, "local", "second", roles)
            second_round = self.accept_ball_round(web, connected, "third", "fourth", roles)
            self.assertNotEqual(first_round, second_round)

            self.signup(connected["local"]["client"], roles["local"], first_round,
                        (roles["local"], roles["second"]))
            self.signup(connected["second"]["client"], roles["second"], first_round,
                        (roles["local"], roles["second"]))
            self.signup(connected["third"]["client"], roles["third"], second_round,
                        (roles["third"], roles["fourth"]))
            self.signup(connected["fourth"]["client"], roles["fourth"], second_round,
                        (roles["third"], roles["fourth"]))

            first = connected["local"]["client"]
            first.send(12890, integer(1, 911901) + b"".join(real(tag, 0.0) for tag in range(3, 13)))
            self.replies(first)
            for account, position in (("second", 1), ("fourth", 0)):
                status, state = request(web.server_port, "GET", "/world/round", connected[account]["token"])
                self.assertEqual(status, 200)
                match, = state["rounds"]
                self.assertEqual(match["ball"]["position"], position)

            outsider = connected["outsider"]["client"]
            outsider.send(10120)
            self.assertTrue({10954, 13041, 10068}.isdisjoint(dict(self.replies(outsider))))

            self.accept_ball_round(web, connected, "local", "outsider", roles)
            _, ticket = self.ticket(web, ACCOUNTS["local"])
            with self.connect(game, ticket) as resumed:
                self.take(resumed, 10003)
                resumed.send(11271, integer(1, roles["local"]))
                self.assertEqual(self.take(resumed, 12354), {1: 0, 2: roles["local"]})
                self.take(resumed, 12035)
                scene = self.take(resumed, 10954)
                self.assertEqual((scene[1], scene[2], scene[5]), (ARENA, first_round, roles["local"]))
                self.take(resumed, 12507)
                resumed.send(10276, integer(1, 1))
                packets = self.replies(resumed)
                board = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 13041]
                self.assertEqual({fields[1] for fields in board}, {roles["local"], roles["second"]})
                self.assertTrue(all(fields[6] == 0 and fields[7] == 0 for fields in board))

    def test_ambiguous_active_round_refuses_native_signup_from_lobby(self):
        lobby, arena = self.scenes()
        factory = partial(GlobalGameServer, scene_players=True)
        serve = partial(self.serve, lobby, accounts=ACCOUNTS, extra_scenes=(arena,), game_factory=factory)

        with serve() as (web, game), ExitStack() as stack:
            web.clock = lambda: 1_000
            roles = self.create_roles(game)
            connected = self.connect_roles(web, game, roles, stack)
            first = self.accept_ball_round(web, connected, "local", "second", roles)
            second = self.accept_ball_round(web, connected, "local", "third", roles)
            self.assertNotEqual(first, second)

            client = connected["local"]["client"]
            client.send(10120)
            self.assertTrue({10954, 13041, 10068}.isdisjoint(dict(self.replies(client))))
            self.assertEqual(game.role("local", roles["local"])["scene_class"], LOBBY)
            with closing(game.world.connect()) as database:
                self.assertIsNone(database.execute(
                    "SELECT round_id FROM global_cuju_entries WHERE character_id = ?", (roles["local"],),
                ).fetchone())

            status, state = request(web.server_port, "POST", "/world/round", connected["third"]["token"],
                                    {"action": "leave", "round_id": second})
            self.assertEqual(status, 200, state)
            players = (roles["local"], roles["second"])
            self.signup(client, roles["local"], first, players)
            self.signup(connected["second"]["client"], roles["second"], first, players)
            excluded = connected["third"]["client"]
            excluded.send(10120)
            self.assertTrue({10954, 13041, 10068}.isdisjoint(dict(self.replies(excluded))))
            self.assertEqual(game.role("third", roles["third"])["scene_class"], LOBBY)


if __name__ == "__main__":
    unittest.main()
