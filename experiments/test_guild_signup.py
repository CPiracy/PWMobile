"""Exercise Guild League readiness separately from the authored training match."""

from contextlib import closing, ExitStack
from functools import partial
import unittest

from global_game import GlobalGameServer, Scene, SceneNpc
from global_wire import integer, scalar_fields
import local_guild
import local_party
from protocol.examples import example_body
import test_global_game as fixture
import test_global_practice as practice


class GuildSignupTest(unittest.TestCase):
    """Use real role connections, accepted memberships and the Patriot interaction."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_two_confirmed_armies_route_only_their_assigned_leaders_to_the_arena(self):
        """Check a configured pair through live signup, lounge and arena entry."""
        accounts = {f"player{i}": f"league-route-synthetic-test-player-key-{i}" for i in range(36)}
        city = Scene(6, fixture.SPAWN, npcs=(SceneNpc(99101, 3415, fixture.SPAWN, 1, 0),))
        arena = Scene(147, (0, 0, 0), instance=46, exit_to=517,
                      npcs=(SceneNpc(9761, 9764, (1, 0, 0), 1, 2),))
        combat = {"attacks": [{"profession": 1, "skill_id": 9762, "min_level": 1,
                               "damage": 1, "radius": 3, "cooldown_ms": 1000}],
                  "targets": [{"scene_class": 147, "server_id": 9761, "hp": 1}]}
        lounge = Scene(517, fixture.SPAWN, instance=37, exit_to=6, practice_admission={
            "scene_class": 147, "role_ids": [1, 19], "guild_ids": [1, 2],
            "battle": {"start_at": 1010, "spawn_at_home": True, "score_target": 9761,
                       "home_safe_radius": 0.25, "finish_on_target": True,
                       "armies": [{"id": 9765, "name": "Cedar", "home": (0, 0, 0)},
                                  {"id": 9766, "name": "Birch", "home": (1, 0, 0)}]},
        })
        peers = {}
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(city, accounts=accounts, game_factory=factory, extra_scenes=(lounge, arena), combat=combat,
                        starting_stats=fixture.LAB_STARTING_STATS) as (web, game), ExitStack() as stack:
            game.daemon_threads = False
            web.clock = lambda: 1000
            for index, key in enumerate(accounts.values()):
                client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                self.take(client, 10003)
                role = self.create(client, "Route" + chr(65 + index // 18) + chr(65 + index % 18))
                self.read_scene(client, role, class_id=6)
                client.send(10276, integer(1, 1))
                self.replies(client)
                peers[role] = client
            for leader, name in ((1, "Cedar"), (19, "Birch")):
                members = range(leader, leader + 18)
                with closing(web.connect()) as db, db:
                    team = local_party.create(db, leader)
                    local_guild.create(db, leader, name)
                    founder = local_guild.membership(db, leader)
                    for role in members[1:]:
                        local_guild.invite(db, founder, f"player{leader - 1}", role)
                        local_guild.accept(db, role, founder["id"])
                        local_party.join(db, role, team)
                    db.execute("UPDATE parties SET is_group = 1 WHERE id = ?", (team,))
                    db.execute("UPDATE global_role_stats SET level = 55")
                peers[leader].send(11449, example_body(11449, "enter_battle"))
                self.assertNotIn(10954, dict(self.replies(peers[leader])))
                peers[leader].send(12674, example_body(12674, "league"))
                self.assertIn(12110, dict(self.replies(peers[leader])))
                for role in members[1:]:
                    peers[role].send(10422, example_body(10422, "confirm"))
                    frames = dict(self.replies(peers[role]))
                    if role != members[-1]:
                        self.assertNotIn(10954, frames)
                for role in members:
                    packets = frames if role == members[-1] else dict(self.replies(peers[role]))
                    self.assertIn(10954, packets, role)
                    entry = dict(scalar_fields(packets[10954]))
                    self.assertEqual((entry[1], entry[2], entry[5]), (517, 37, role))
                    peers[role].send(10276, integer(1, 1))
                    self.assertNotIn(11155, dict(self.replies(peers[role])))
            for role in (2, 20):
                peers[role].send(11449, example_body(11449, "enter_battle"))
                self.assertNotIn(10954, dict(self.replies(peers[role])))
            for role in (1, 19):
                peers[role].send(11449, example_body(11449, "enter_battle"))
                entry = dict(scalar_fields(dict(self.replies(peers[role]))[10954]))
                self.assertEqual((entry[1], entry[2], entry[5]), (147, 46, role))
                peers[role].send(10276, integer(1, 1))
                packets = dict(self.replies(peers[role]))
                self.assertEqual(packets[11155], example_body(11155, "cedar" if role == 1 else "birch"))
                side = "cedar_initial" if role == 1 else "birch_initial"
                self.assertEqual(packets[13057], example_body(13057, side))
                scores = dict(scalar_fields(packets[13057]))
                self.assertEqual({scores[1], scores[3]}, {9765, 9766})
                self.assertEqual((scores[2], scores[4]), (0, 0))
            with closing(web.connect()) as db:
                rooms = db.execute("SELECT character_id, scene_class, scene_instance FROM global_roles").fetchall()
            self.assertEqual({tuple(row) for row in rooms}, {
                (role, 147, 46) if role in (1, 19) else (role, 517, 37) for role in peers
            })

            attack = integer(1, 9762) + integer(2, 9761)
            peers[1].send(13032, fixture.position((0.5, 0, 0)))
            self.replies(peers[1])
            peers[1].send(12890, attack)
            self.assertTrue({10672, 13057, 10943}.isdisjoint(dict(self.replies(peers[1]))))
            web.clock = lambda: 1010
            peers[19].send(12890, attack)
            self.assertTrue({10672, 13057, 10943}.isdisjoint(dict(self.replies(peers[19]))))
            peers[1].send(12890, attack)
            for role in (1, 19):
                frames = self.replies(peers[role])
                board = [(code, body) for code, body in frames if code in (12487, 10943)]
                self.assertEqual(board, [(12487, example_body(12487, "cedar")),
                                         (12487, example_body(12487, "birch")),
                                         (10943, example_body(10943, "cedar_wins"))])
                score = dict(scalar_fields(dict(frames)[13057]))
                self.assertEqual((score[2], score[4]), (1, 0) if role == 1 else (0, 1))
            for role in (2, 20):
                self.assertTrue({11155, 13057, 12487, 10943}.isdisjoint(dict(self.replies(peers[role]))))

    def test_league_checks_every_member_and_collects_only_live_replies(self):
        """Check size, eligibility, refusal, expiry and unanimous response over TCP."""
        accounts = {f"player{i}": f"guild-league-signup-test-account-{i}" for i in range(25)}
        factory = partial(GlobalGameServer, scene_players=True)
        city = Scene(6, fixture.SPAWN, npcs=(SceneNpc(99101, 3415, fixture.SPAWN, 1, 0),))
        clients = []

        assignments = {}

        def states(peer):
            """Read all signup updates already sent to a participant."""
            packets = self.replies(peer)
            for message, body in packets:
                if message == 10954:
                    fields = dict(scalar_fields(body))
                    self.assertNotIn(peer, assignments)
                    assignments[peer] = fields[1], fields[2], fields[5]
            return [list(scalar_fields(body)) for message, body in packets if message == 12110]

        def send(role, message=12674, payload=example_body(12674, "league")):
            """Resolve a command before inspecting other participants."""
            peer = clients[role - 1]
            peer.send(message, payload)
            return states(peer)

        def expected(values, *, new=False):
            """List the actual role identifiers before their corresponding readiness states."""
            return ([(1, i) for i in range(1, len(values) + 1)]
                    + [(2, value) for value in values] + [(3, int(new))])

        lounge = Scene(517, fixture.SPAWN, instance=37, exit_to=6)
        with self.serve(city, accounts=accounts, game_factory=factory, extra_scenes=(lounge,),
                        starting_stats=fixture.LAB_STARTING_STATS) as (web, game), ExitStack() as stack:
            now = 1000
            web.clock = lambda: now
            for index, key in enumerate(accounts.values()):
                _, ticket = self.ticket(web, key)
                peer = stack.enter_context(self.connect(game, ticket))
                clients.append(peer)
                self.take(peer, 10003)
                role = self.create(peer, "League" + chr(65 + index))
                self.read_scene(peer, role, class_id=6)
                peer.send(10276, integer(1, 1))
                self.assertEqual(states(peer), [])
            with closing(web.connect()) as db, db:
                team = local_party.create(db, 1)
                local_guild.create(db, 1, "Cedar")
                founder = local_guild.membership(db, 1)
                for role in range(2, 26):
                    local_guild.invite(db, founder, "player0", role)
                    if role != 18:
                        local_guild.accept(db, role, founder["id"])
                    if role <= 17:
                        local_party.join(db, role, team)
                db.execute("UPDATE parties SET is_group = 1 WHERE id = ?", (team,))
                db.execute("UPDATE global_role_stats SET level = 55")
            self.assertEqual(send(1), [])
            with closing(web.connect()) as db, db:
                local_party.join(db, 18, team)
            self.assertEqual(send(1), [])
            with closing(web.connect()) as db, db:
                local_guild.accept(db, 18, founder["id"])
                db.execute("UPDATE global_role_stats SET level = 54 WHERE character_id = 18")
            self.assertEqual(send(1), [])
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level = 55 WHERE character_id = 18")
            self.assertEqual(send(2), [])
            self.assertEqual(send(1, 12674, example_body(12674, "other_mode")), [])
            initial = expected([1] + [0] * 17, new=True)
            self.assertEqual(initial, list(scalar_fields(example_body(12110, "initial_army"))))
            declined = list(scalar_fields(example_body(12110, "second_declines")))
            self.assertEqual(declined, expected([1, 2] + [0] * 16))
            self.assertEqual(send(1), [initial])
            for peer in clients[1:18]:
                self.assertEqual(states(peer), [initial])
            self.assertEqual(send(1), [])
            self.assertEqual(send(19, 10422, b""), [])
            self.assertEqual(send(2, 10422, integer(1, 1)), [])
            now += 19
            self.assertEqual(send(2, 11646, example_body(11646, "decline")), [declined])
            self.assertEqual(states(clients[0]), [declined])
            self.assertEqual(send(2, 10422, b""), [])
            self.assertEqual(send(1), [initial])
            now += 20
            self.assertEqual(send(2, 10422, b""), [initial])
            self.assertEqual(send(1), [initial])
            with closing(web.connect()) as db, db:
                local_guild.leave(db, local_guild.membership(db, 18), 18)
                local_guild.invite(db, founder, "player0", 18)
                local_guild.accept(db, 18, founder["id"])
            self.assertEqual(send(2, 10422, b""), [initial])
            with closing(web.connect()) as db, db:
                db.execute("""
                    CREATE TRIGGER reject_last BEFORE UPDATE OF scene_class ON global_roles
                    WHEN NEW.character_id = 18 AND NEW.scene_class = 517
                    BEGIN SELECT RAISE(ABORT, 'last slot unavailable'); END
                """)
            self.assertEqual(send(1), [initial])
            for role in range(2, 19):
                self.assertEqual(send(role, 10422, example_body(10422, "confirm"))[-1], expected([1] * role + [0] * (18 - role)))
            self.assertFalse(assignments)
            with closing(web.connect()) as db, db:
                count = db.execute("SELECT COUNT(*) FROM global_roles WHERE scene_class = 6").fetchone()[0]
                self.assertEqual(count, 25)
                db.execute("DROP TRIGGER reject_last")
                for role in range(19, 26):
                    local_party.join(db, role, team)
            for peer in clients[:18]:
                states(peer)
            self.assertFalse(assignments)
            self.assertEqual(send(1), [])
            with closing(web.connect()) as db, db:
                db.execute("DELETE FROM party_members WHERE character_id = 25")
            self.assertEqual(send(1), [expected([1] + [0] * 23, new=True)])
            for peer in clients[1:24]:
                states(peer)
            for role in range(2, 25):
                self.assertEqual(send(role, 10422, example_body(10422, "confirm"))[-1], expected([1] * role + [0] * (24 - role)))
            self.assertEqual(states(clients[0])[-1], expected([1] * 24))
            self.assertEqual(states(clients[24]), [])
            self.assertEqual(send(24, 10422, b""), [])
            for peer in clients[1:23]:
                states(peer)
            self.assertEqual(assignments, {peer: (517, 37, i) for i, peer in enumerate(clients[:24], 1)})
            with closing(web.connect()) as db, db:
                rooms = db.execute("SELECT character_id, scene_class, scene_instance FROM global_roles").fetchall()
            self.assertEqual({tuple(row) for row in rooms}, {(i, 517, 37) for i in range(1, 25)} | {(25, 6, None)})
            _, ticket = self.ticket(web, accounts["player0"])
            with self.connect(game, ticket) as returning:
                self.take(returning, 10003)
                returning.send(11271, integer(1, 1))
                states(returning)
                self.assertEqual(assignments.pop(returning), (517, 37, 1))
                returning.send(10276, integer(1, 1))
                returning.send(13059, integer(1, 1))
                self.assertEqual(states(returning), [])
                self.assertNotIn(returning, assignments)
                returning.send(13059, example_body(13059, "leave_lounge"))
                states(returning)
                self.assertEqual(assignments.pop(returning), (6, 1, 1))
                returning.send(10276, integer(1, 1))
                returning.send(13059, example_body(13059, "leave_lounge"))
                states(returning)
                self.assertNotIn(returning, assignments)
            with closing(web.connect()) as db:
                count = db.execute("SELECT COUNT(*) FROM global_roles WHERE scene_class = 517").fetchone()[0]
                self.assertEqual(count, 23)
            second = clients[1]
            assignments.pop(second)
            second.send(10276, integer(1, 1))
            second.send(10449, b"")
            states(second)
            self.assertEqual(assignments[second], (6, 1, 2))
