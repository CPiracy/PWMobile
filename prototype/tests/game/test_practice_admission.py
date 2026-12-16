"""Exercise authored match entry, return to the lobby and saved results over TCP."""

import sqlite3
import unittest
from contextlib import ExitStack, closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice_fixture

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.protocol.global_wire import integer, scalar_fields


class PracticeAdmissionTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_completed_match_refuses_new_entries_and_preserves_a_saved_assignment(self):
        lobby_id, match_id, target, skill, army, rival = range(9460, 9466)
        start = 1000
        match = Scene(
            match_id, (0, 0, 0), instance=46, exit_to=lobby_id, npcs=(SceneNpc(target, target + 10, (1, 0, 0), 1, 2),)
        )
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": match_id, "server_id": target, "hp": 1}],
        }
        accounts = fixture.ACCOUNTS | {"visitor": "synthetic-practice-match-visitor-key"}

        def verify_room(packets, scene_class, role):
            (assigned,) = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 10954]
            self.assertEqual(
                (assigned[1], assigned[2], assigned[5]),
                (scene_class, match.instance if scene_class == match_id else 1, role),
            )

        def verify_denied(client):
            client.send(11449)
            self.assertTrue({10954, 11155, 13057, 10943}.isdisjoint(dict(self.replies(client))))

        def change_room(client, opcode, scene_class, role):
            client.send(opcode)
            verify_room(self.replies(client), scene_class, role)
            client.send(10276, integer(1, 1))
            return self.replies(client)

        def verify_result(client):
            while (packet := client.receive()) is not None:
                opcode, body = packet
                if opcode == 10943:
                    self.assertEqual(dict(scalar_fields(body)), {1: army})
                    return
                if opcode == 1:
                    client.send(2)
            self.fail("Disconnected before receiving the match result")

        for finish_on_target in (False, True):
            with self.subTest(finish_on_target=finish_on_target):
                self.database = self.directory / f"practice-admission-{finish_on_target}.sqlite3"
                lobby = Scene(
                    lobby_id,
                    (3, 0, 0),
                    practice_admission={
                        "scene_class": match_id,
                        "role_ids": [1, 2],
                        "battle": {
                            "start_at": start,
                            "finish_on_target": finish_on_target,
                            "score_target": target,
                            "armies": [
                                {"id": army, "name": "Cedar", "home": (0, 0, 0)},
                                {"id": rival, "name": "Birch", "home": (1, 0, 0)},
                            ],
                        },
                    },
                )
                serve = partial(
                    self.serve,
                    lobby,
                    accounts=accounts,
                    extra_scenes=(match,),
                    combat=combat,
                    starting_stats=fixture.LAB_STARTING_STATS,
                    game_factory=partial(GlobalGameServer, scene_players=True),
                )
                now = start
                with serve() as (web, game), ExitStack() as stack:
                    web.clock = lambda: now
                    clients = []
                    for role, key in enumerate(accounts.values(), 1):
                        client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                        clients.append(client)
                        self.take(client, 10003)
                        self.assertEqual(self.create(client, f"MatchEntry{role}"), role)
                        self.read_scene(client, role, class_id=lobby_id)
                        client.send(10276, integer(1, 1))
                        self.replies(client)
                    winner, departed, visitor = clients
                    verify_denied(visitor)
                    change_room(departed, 11449, match_id, 2)
                    change_room(departed, 10449, lobby_id, 2)
                    change_room(winner, 11449, match_id, 1)
                    change_room(winner, 10449, lobby_id, 1)
                    change_room(winner, 11449, match_id, 1)
                    verify_denied(winner)
                    winner.send(12890, integer(1, skill) + integer(2, target))
                    if not finish_on_target:
                        scored = dict(self.replies(winner))
                        self.assertEqual(dict(scalar_fields(scored[13057])), {1: army, 2: 1, 3: rival, 4: 0})
                        self.assertNotIn(10943, scored)
                        now = start + 900
                    verify_result(winner)
                    verify_denied(departed)
                    verify_denied(visitor)

                with serve() as (web, game):
                    web.clock = lambda: now
                    for role, key in enumerate(accounts.values(), 1):
                        with self.connect(game, self.ticket(web, key)[1]) as client:
                            self.take(client, 10003)
                            client.send(11271, integer(1, role))
                            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                            self.take(client, 12035)
                            expected = match_id if role == 1 else lobby_id
                            verify_room([(10954, self.take_body(client, 10954))], expected, role)
                            self.take(client, 12507)
                            client.send(10276, integer(1, 1))
                            if role == 1:
                                verify_result(client)
                                change_room(client, 10449, lobby_id, role)
                            verify_denied(client)

    def test_reused_guild_league_arena_requires_admission_for_the_current_match(self):
        """Keep a saved arena position tied to the match that admitted the role."""
        start, lobby_id, arena_id = 1000, 9460, 147
        arena = Scene(arena_id, (0, 0, 0), instance=46, exit_to=lobby_id)
        accounts = fixture.ACCOUNTS | {"visitor": "synthetic-guild-league-rematch-key"}
        factory = partial(GlobalGameServer, scene_players=True)
        armies = [{"id": 9461, "name": "Cedar", "home": (0, 0, 0)}, {"id": 9462, "name": "Birch", "home": (1, 0, 0)}]

        def serve(match_start, participants):
            """Start a server for the selected match using the same physical arena."""
            lobby = Scene(
                lobby_id,
                (3, 0, 0),
                practice_admission={
                    "scene_class": arena_id,
                    "role_ids": participants,
                    "battle": {"start_at": match_start, "armies": armies},
                },
            )
            return self.serve(lobby, accounts=accounts, extra_scenes=(arena,), game_factory=factory)

        def acknowledge(client):
            """Receive all replies to acknowledgment of the current assignment."""
            client.send(10276, integer(1, 1))
            return dict(self.replies(client))

        for case, match_start, participants in (("schedule", 2000, [1, 2]), ("roster", start, [2, 3])):
            with self.subTest(case=case):
                self.database = self.directory / f"guild-league-rematch-{case}.sqlite3"
                with serve(start, [1, 2]) as (web, game):
                    web.clock = lambda: start
                    for role, key in enumerate(accounts.values(), start=1):
                        with self.connect(game, self.ticket(web, key)[1]) as client:
                            self.take(client, 10003)
                            self.assertEqual(self.create(client, f"GuildLeague{role}"), role)
                            self.read_scene(client, role, class_id=lobby_id)
                            acknowledge(client)
                            if role == 1:
                                client.send(11449)
                                assignment = dict(scalar_fields(dict(self.replies(client))[10954]))
                                self.assertEqual((assignment[1], assignment[2]), (arena_id, arena.instance))
                                board = dict(scalar_fields(acknowledge(client)[11155]))
                                self.assertEqual(board[3], start)

                with serve(match_start, participants) as (web, game):
                    web.clock = lambda: match_start
                    with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                        self.take(client, 10003)
                        client.send(11271, integer(1, 1))
                        assignment = dict(scalar_fields(dict(self.replies(client))[10954]))
                        frames = acknowledge(client)
                        board = dict(scalar_fields(frames.get(11155, b"")))
                        self.assertEqual((assignment[1], assignment[2], board.get(3)), (lobby_id, 1, None))

                        client.send(11449)
                        entered = dict(self.replies(client))
                        if 1 in participants:
                            assignment = dict(scalar_fields(entered[10954]))
                            self.assertEqual((assignment[1], assignment[2]), (arena_id, arena.instance))
                            board = dict(scalar_fields(acknowledge(client)[11155]))
                            self.assertEqual(board[3], match_start)
                        else:
                            self.assertTrue({10954, 11155, 13057, 10943}.isdisjoint(entered))
                            self.assertTrue(game.transfer_role("local", 1, arena_id))
                            assignment = dict(scalar_fields(dict(self.replies(client))[10954]))
                            self.assertEqual((assignment[1], assignment[2]), (arena_id, arena.instance))
                            self.assertNotIn(11155, acknowledge(client))

                    if 1 not in participants:
                        with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                            self.take(client, 10003)
                            client.send(11271, integer(1, 1))
                            assignment = dict(scalar_fields(dict(self.replies(client))[10954]))
                            self.assertEqual((assignment[1], assignment[2]), (arena_id, arena.instance))
                            self.assertNotIn(11155, acknowledge(client))

                if 1 not in participants:
                    with serve(match_start + 1000, participants) as (web, game):
                        web.clock = lambda: match_start + 1000
                        with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                            self.take(client, 10003)
                            client.send(11271, integer(1, 1))
                            assignment = dict(scalar_fields(dict(self.replies(client))[10954]))
                            self.assertEqual((assignment[1], assignment[2]), (lobby_id, 1))

    def test_restart_restores_admitted_role_to_its_home_when_saved_position_is_invalid(self):
        """Restore the side-specific home after the ordinary invalid-position fallback."""
        lobby_id, arena_id = 9470, 147
        start = 2_000
        homes = ((12, 0, 14), (28, 0, 31))
        arena = Scene(arena_id, (4, 0, 6), instance=47, exit_to=lobby_id)
        accounts = fixture.ACCOUNTS
        lobby = Scene(
            lobby_id,
            (3, 0, 0),
            practice_admission={
                "scene_class": arena_id,
                "role_ids": [1, 2],
                "battle": {
                    "start_at": start,
                    "spawn_at_home": True,
                    "armies": [
                        {"id": 9471, "name": "Cedar", "home": homes[0]},
                        {"id": 9472, "name": "Birch", "home": homes[1]},
                    ],
                },
            },
        )
        serve = partial(
            self.serve,
            lobby,
            accounts=accounts,
            extra_scenes=(arena,),
            game_factory=partial(GlobalGameServer, scene_players=True),
        )

        with serve() as (web, game):
            web.clock = lambda: start
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "HomeReturn")
                self.read_scene(client, role, class_id=lobby_id)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(11449)
                assigned = dict(scalar_fields(dict(self.replies(client))[10954]))
                self.assertEqual((assigned[1], assigned[2]), (arena_id, arena.instance))

        with closing(sqlite3.connect(self.database)) as database, database:
            database.execute("UPDATE global_roles SET scene_instance = 46 WHERE character_id = ?", (role,))

        with serve() as (web, game):
            web.clock = lambda: start + 1
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.assertEqual(self.read_scene(client, role, class_id=arena_id), homes[0])
                saved = game.role("local", role)
                self.assertEqual(saved["scene_instance"], arena.instance)
                self.assertEqual(tuple(saved[axis] for axis in "xyz"), homes[0])
