"""Route native Cuju signups through a role's single active local round."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from functools import partial
from threading import Barrier
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from test_local_world import request

from pwm.game import local_party
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.protocol.global_wire import integer, real, scalar_fields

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
        lobby = Scene(
            LOBBY,
            (0, 0, 0),
            practice_admission={
                "scene_class": ARENA,
                "use_active_round": True,
            },
        )
        arena = Scene(ARENA, SPAWN, exit_to=LOBBY, shoot_at_opposing_goal=True)
        return lobby, arena

    def create_roles(self, game, accounts=ACCOUNTS):
        """Create one local role for each synthetic account."""
        return {
            account: game.create_role(account, f"CujuRoute{index}", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for index, account in enumerate(accounts, 1)
        }

    def connect_roles(self, web, game, roles, stack, accounts=ACCOUNTS, *, enter_world=True):
        """Select each account's role in the lobby and return its credentials and socket."""
        connected = {}
        for account, role_id in roles.items():
            token, ticket = self.ticket(web, accounts[account])
            client = stack.enter_context(self.connect(game, ticket))
            self.take(client, 10003)
            client.send(11271, integer(1, role_id))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role_id})
            self.take(client, 12035)
            self.assertEqual(self.take(client, 10954)[1], LOBBY)
            self.take(client, 12507)
            client.send(10276, integer(1, 1))
            self.replies(client)
            if enter_world:
                self.assertEqual(
                    request(web.server_port, "POST", "/world/enter", token, {"character_id": role_id, "locale": "EN"})[
                        0
                    ],
                    200,
                )
            connected[account] = {"token": token, "client": client}
        return connected

    def accept_ball_round(self, web, connected, first, second, roles):
        """Accept one synthetic round for the indicated roles."""
        status, pending = request(
            web.server_port,
            "POST",
            "/world/round",
            connected[first]["token"],
            {"action": "invite", "target": roles[second], "mode": "ball"},
        )
        self.assertEqual(status, 201, pending)
        status, accepted = request(
            web.server_port,
            "POST",
            "/world/round",
            connected[second]["token"],
            {"action": "accept", "round_id": pending["round"]["id"]},
        )
        self.assertEqual(status, 200, accepted)
        return pending["round"]["id"]

    def signup(self, client, role_id, round_id, players):
        """Check the native assignment and initial board for one accepted round."""
        client.send(10120)
        packets = self.replies(client)
        (assigned,) = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 10954]
        self.assertEqual((assigned[1], assigned[2], assigned[5]), (ARENA, round_id, role_id))
        client.send(10276, integer(1, 1))
        packets = self.replies(client)
        board = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 13041]
        self.assertEqual(
            [(fields[1], fields[5], fields[4], fields[6], fields[7]) for fields in board],
            [
                (players[0], 1, 0, 0, 0),
                (players[1], 2, 0, 0, 0),
            ],
        )
        self.assertNotIn(10068, dict(packets))

    def trios(self):
        """Connect two local parties, leaving the round table empty."""
        accounts = ACCOUNTS | {"sixth": "sixth-cuju-match-local-test-account-key"}
        lobby = Scene(
            LOBBY,
            (0, 0, 0),
            practice_admission={
                "scene_class": ARENA,
                "use_active_round": True,
                "match_parties": True,
            },
        )
        _, arena = self.scenes()
        factory = partial(GlobalGameServer, scene_players=True)
        stack = self.enterContext(ExitStack())
        web, game = stack.enter_context(
            self.serve(lobby, accounts=accounts, extra_scenes=(arena,), game_factory=factory)
        )
        web.clock = lambda: 1_000
        roles = self.create_roles(game, accounts)
        connected = self.connect_roles(web, game, roles, stack, accounts, enter_world=False)
        self.listener_token = connected["second"]["token"]
        players = [entry["client"] for entry in connected.values()]
        ids = list(roles.values())
        for start in (0, 3):
            leader = players[start]
            for index in (start + 1, start + 2):
                member = players[index]
                leader.send(11649, integer(1, ids[index]) + integer(2, 2**64 - 1))
                self.replies(leader)
                invite = dict(scalar_fields(dict(self.replies(member))[11422]))
                member.send(12720, integer(1, 1) + integer(3, ids[start]) + integer(5, invite[3]))
                roster = dict(self.replies(member))[11665]
                self.assertEqual(
                    [value for field, value in scalar_fields(roster) if field == 5], ids[start : index + 1]
                )
                for peer in players[start:index]:
                    self.assertIn(11665, dict(self.replies(peer)))
        return web, game, ids, players

    def test_leaders_match_two_complete_trios_without_a_prearranged_round(self):
        """Keep the first party waiting until another eligible leader signs up."""
        web, game, ids, players = self.trios()
        arena = game.scenes[ARENA]
        for i in (1, 3, 3):
            players[i].send(10120)
            self.assertNotIn(10954, dict(self.replies(players[i])))
        with closing(web.connect()) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM local_rounds").fetchone()[0], 0)
        players[0].send(10120)
        assignments = {}
        for i in range(len(players)):
            entries = [dict(scalar_fields(body)) for opcode, body in self.replies(players[i]) if opcode == 10954]
            self.assertEqual(len(entries), 1)
            self.assertEqual((entries[0][1], entries[0][5]), (ARENA, ids[i]))
            assignments[ids[i]] = entries[0][2]
        self.assertEqual(len(set(assignments.values())), 1)
        for client in players:
            client.send(10276, integer(1, 1))
            replies = self.replies(client)
            panel = [body for opcode, body in replies if opcode == 12914]
            slots = [-1, 911901, 912001, 912101] + [-1] * 24
            self.assertEqual(panel, [b"".join(integer(1, skill) for skill in slots)])
            board = [dict(scalar_fields(body)) for opcode, body in replies if opcode == 13041]
            self.assertEqual(
                [(entry[1], entry[5], entry[4]) for entry in board],
                [(role, 1, 0) for role in ids[3:]] + [(role, 2, 0) for role in ids[:3]],
            )
        for role in ids:
            self.assertEqual(game.restore_match_scene(role, arena).instance, assignments[role])

        _, ticket = self.ticket(web, ACCOUNTS["second"])
        with self.connect(game, ticket) as resumed:
            self.take(resumed, 10003)
            resumed.send(11271, integer(1, ids[1]))
            self.take(resumed, 12354)
            self.take(resumed, 12035)
            scene = self.take(resumed, 10954)
            self.assertEqual((scene[1], scene[2], scene[5]), (ARENA, assignments[ids[1]], ids[1]))
            self.take(resumed, 12507)
            resumed.send(10276, integer(1, 1))
            self.assertEqual(sum(code == 13041 for code, _ in self.replies(resumed)), 6)

    def test_party_in_another_round_does_not_consume_a_waiting_opponent(self):
        """Remove an ineligible party while keeping the other leader's request."""
        web, _, ids, players = self.trios()
        players[0].send(10120)
        self.replies(players[0])
        with closing(web.connect()) as database, database:
            database.execute(
                "INSERT INTO local_rounds(first_id, second_id, deadline) VALUES (?, ?, ?)", (ids[1], ids[2], 1005)
            )
        players[3].send(10120)
        self.assertNotIn(10954, dict(self.replies(players[3])))
        web.clock = lambda: 1006
        players[0].send(10120)
        self.assertIn(10954, dict(self.replies(players[0])))
        self.assertIn(10954, dict(self.replies(players[3])))

    def test_deadline_is_checked_again_after_waiting_for_the_write_transaction(self):
        """Keep both parties in the lobby if waiting for storage exhausts the signup."""
        web, _, _, players = self.trios()
        with patch("pwm.game.global_party_matches.monotonic", side_effect=[100, 219, 220]):
            for slot in (0, 3):
                players[slot].send(10120)
                self.assertNotIn(10954, dict(self.replies(players[slot])))
        with closing(web.connect()) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM local_rounds").fetchone()[0], 0)

    def test_reentering_the_lobby_requires_a_new_leader_offer(self):
        """Keep a fresh connection from being carried away by an old signup."""
        web, game, ids, players = self.trios()
        players[0].send(10120)
        self.replies(players[0])
        _, ticket = self.ticket(web, ACCOUNTS["second"])
        with self.connect(game, ticket) as resumed:
            self.take(resumed, 10003)
            resumed.send(11271, integer(1, ids[1]))
            self.replies(resumed)
            resumed.send(10276, integer(1, 1))
            self.replies(resumed)
            players[3].send(10120)
            self.assertNotIn(10954, dict(self.replies(players[3])))
            players[0].send(10120)
            self.assertIn(10954, dict(self.replies(players[0])))
            self.assertIn(10954, dict(self.replies(resumed)))

    def test_http_departure_then_lobby_exit_does_not_repeat_the_forfeit(self):
        """Let the scene exit remove the assignment after an earlier HTTP withdrawal."""
        web, _, ids, players = self.trios()
        for leader in (0, 3):
            players[leader].send(10120)
            self.replies(players[leader])
        client = players[1]
        entry = dict(scalar_fields(dict(self.replies(client))[10954]))
        client.send(10276, integer(1, 1))
        self.replies(client)
        self.assertEqual(
            request(
                web.server_port, "POST", "/world/enter", self.listener_token, {"character_id": ids[1], "locale": "EN"}
            )[0],
            200,
        )
        status, response = request(
            web.server_port, "POST", "/world/round", self.listener_token, {"action": "leave", "round_id": entry[2]}
        )
        self.assertEqual(status, 200, response)
        client.send(10449)
        self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], LOBBY)
        with closing(web.connect()) as database:
            self.assertIsNone(
                database.execute("SELECT 1 FROM global_cuju_entries WHERE character_id = ?", (ids[1],)).fetchone()
            )
            self.assertEqual(database.execute("SELECT finished FROM local_rounds").fetchone()[0], 0)

    def test_simultaneous_leaders_create_one_match_and_timeout_once(self):
        """Serialize concurrent requests and settle the shared timer on every connection."""
        web, game, ids, players = self.trios()
        gate = Barrier(2)

        def signup(client):
            """Send both signups together, then drain this connection's replies."""
            gate.wait(timeout=5)
            client.send(10120)
            return self.replies(client)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(signup, [players[0], players[3]]))
        for index, client in enumerate(players):
            packets = self.replies(client)
            if index in (0, 3):
                packets += responses[index // 3]
            self.assertEqual(sum(opcode == 10954 for opcode, _ in packets), 1)
            client.send(10276, integer(1, 1))
            self.assertEqual(sum(opcode == 13041 for opcode, _ in self.replies(client)), 6)
        with closing(web.connect()) as database:
            (match,) = database.execute("SELECT id, deadline FROM local_rounds").fetchall()
            self.assertEqual(database.execute("SELECT COUNT(*) FROM global_cuju_entries").fetchone()[0], len(ids))
        web.clock = lambda: match["deadline"]
        game.publish_cuju_score(match["id"])
        game.publish_cuju_score(match["id"])
        for client in players:
            self.assertEqual(sum(code == 10068 for code, _ in self.replies(client)), 1)

    def test_team_ball_effect_follows_its_owner_and_shield_on_all_six_clients(self):
        """Show the current carrier after spawn, transfer, reconnection and timeout."""
        web, game, ids, players = self.trios()
        now = 1000
        web.clock = lambda: now
        for leader in (0, 3):
            players[leader].send(10120)
            self.replies(players[leader])
        for client in players:
            self.replies(client)

        def effects(client):
            """Read the visible role, buff ID and stable effect handle."""
            return [
                (code, fields[1], fields.get(2), fields[3])
                for code, body in self.replies(client)
                if code in (11412, 11858)
                for fields in [dict(scalar_fields(body))]
            ]

        def cast(index, skill):
            """Use the target-free request observed from the skill panel."""
            players[index].send(12890, integer(1, skill) + b"".join(real(tag, 0.0) for tag in range(3, 13)))
            return effects(players[index])

        holder, opponent = ids[0], ids[4]
        ball = (11412, holder, 99637, 3)
        shield = (11412, holder, 99638, 4)
        for client in players:
            client.send(10276, integer(1, 1))
            self.assertEqual(effects(client), [ball])
        self.assertEqual(cast(0, 912001), [shield])
        for client in players[1:]:
            self.assertEqual(effects(client), [shield])
        self.assertEqual(cast(4, 912101), [])
        self.assertEqual(cast(0, 912001), [])
        now += 5
        changes = [(11858, holder, None, 4), (11858, holder, None, 3), (11412, opponent, 99637, 3)]
        self.assertEqual(cast(4, 912101), changes)
        for i, client in enumerate(players):
            if i != 4:
                self.assertEqual(effects(client), changes)
        game.publish_cuju_score(1)
        self.assertEqual(effects(players[0]), [])
        _, ticket = self.ticket(web, ACCOUNTS["second"])
        with self.connect(game, ticket) as resumed:
            self.take(resumed, 10003)
            resumed.send(11271, integer(1, ids[1]))
            self.replies(resumed)
            resumed.send(10276, integer(1, 1))
            self.assertEqual(effects(resumed), [changes[-1]])
            now += 30
            game.publish_cuju_score(1)
            self.assertEqual(effects(resumed), [(11858, opponent, None, 3)])
            game.publish_cuju_score(1)
            self.assertEqual(effects(resumed), [])

    def test_teammate_goal_is_personal_and_last_departure_ends_the_match(self):
        """Show one scorer to all participants and let the rest play after a leader exits."""
        web, _, ids, players = self.trios()
        players[0].send(10120)
        self.replies(players[0])
        players[3].send(10120)
        self.replies(players[3])
        for client in players:
            client.send(10276, integer(1, 1))
            self.replies(client)
        scorer = players[4]
        now = 1_000
        web.clock = lambda: now
        for shot in range(3):
            for skill in (912101, 911901):
                scorer.send(12890, integer(1, skill) + b"".join(real(tag, 0.0) for tag in range(3, 13)))
                received = self.replies(scorer)
                now += 1
            if shot < 2:
                self.assertNotIn(13041, dict(received))
                now += 9
        for client in players:
            updates = received if client is scorer else self.replies(client)
            board = [dict(scalar_fields(body)) for opcode, body in updates if opcode == 13041]
            self.assertEqual(
                [(entry[1], entry[4], entry[6], entry[7]) for entry in board],
                [(role, int(role == ids[4]), 0, 1) for role in ids[3:]],
            )
        for i in range(3):
            players[i].send(10449)
            self.assertEqual(dict(scalar_fields(dict(self.replies(players[i]))[10954]))[1], LOBBY)
            for listener in players[3:]:
                self.assertEqual(sum(opcode == 10068 for opcode, _ in self.replies(listener)), int(i == 2))

    def test_leadership_change_invalidates_signup_and_partial_commit_can_retry(self):
        """Keep assignments atomic and drop the stale revision even if the leader returns."""
        web, game, ids, players = self.trios()
        players[0].send(10120)
        self.assertNotIn(10954, dict(self.replies(players[0])))
        with closing(web.connect()) as database, database:
            party = local_party.party_for(database, ids[0])["id"]
            local_party.change_leader(database, party, ids[1])
            local_party.change_leader(database, party, ids[0])
        players[3].send(10120)
        self.assertNotIn(10954, dict(self.replies(players[3])))
        with closing(web.connect()) as database, database:
            database.execute("""
                CREATE TRIGGER reject_last BEFORE INSERT ON global_cuju_entries
                WHEN (SELECT count(*) FROM global_cuju_entries) = 5
                BEGIN SELECT RAISE(ABORT, 'last assignment failed'); END
            """)
        players[0].send(10120)
        for client in players:
            self.assertNotIn(10954, dict(self.replies(client)))
        with closing(web.connect()) as database, database:
            for table in ("local_rounds", "local_round_members", "global_cuju_entries"):
                self.assertEqual(database.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(
                database.execute("SELECT count(*) FROM global_roles WHERE scene_class = ?", (LOBBY,)).fetchone()[0], 6
            )
            database.execute("DROP TRIGGER reject_last")
        players[0].send(10120)
        for client in players:
            self.assertEqual(sum(opcode == 10954 for opcode, _ in self.replies(client)), 1)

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

            self.signup(connected["local"]["client"], roles["local"], first_round, (roles["local"], roles["second"]))
            self.signup(connected["second"]["client"], roles["second"], first_round, (roles["local"], roles["second"]))
            self.signup(connected["third"]["client"], roles["third"], second_round, (roles["third"], roles["fourth"]))
            self.signup(connected["fourth"]["client"], roles["fourth"], second_round, (roles["third"], roles["fourth"]))

            first = connected["local"]["client"]
            first.send(12890, integer(1, 911901) + b"".join(real(tag, 0.0) for tag in range(3, 13)))
            self.replies(first)
            for account, position in (("second", 1), ("fourth", 0)):
                status, state = request(web.server_port, "GET", "/world/round", connected[account]["token"])
                self.assertEqual(status, 200)
                (match,) = state["rounds"]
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
                self.assertIsNone(
                    database.execute(
                        "SELECT round_id FROM global_cuju_entries WHERE character_id = ?",
                        (roles["local"],),
                    ).fetchone()
                )

            status, state = request(
                web.server_port,
                "POST",
                "/world/round",
                connected["third"]["token"],
                {"action": "leave", "round_id": second},
            )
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
