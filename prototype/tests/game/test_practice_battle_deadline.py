"""Exercise practice battle strikes blocked at the match deadline."""

import unittest
from contextlib import closing
from functools import partial
from sqlite3 import OperationalError
from threading import Event, local
from unittest.mock import patch

import test_global_game as fixture
import test_practice_admission as practice_fixture
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import short_busy_timeout

from pwm.game import global_battle_standings as standings
from pwm.game.global_game import PRACTICE_BATTLE_SECONDS, GlobalGameServer, Scene, SceneNpc
from pwm.game.local_round import configure_seasons


class PracticeBattleDeadlineTest(unittest.TestCase):
    """Run real SQLite writer contention against the TCP battle entry."""

    setUp = practice_fixture.PracticeAdmissionTest.setUp
    serve = practice_fixture.PracticeAdmissionTest.serve
    ticket = practice_fixture.PracticeAdmissionTest.ticket
    connect = practice_fixture.PracticeAdmissionTest.connect
    take_body = practice_fixture.PracticeAdmissionTest.take_body
    take = practice_fixture.PracticeAdmissionTest.take
    create = practice_fixture.PracticeAdmissionTest.create
    read_scene = practice_fixture.PracticeAdmissionTest.read_scene
    replies = practice_fixture.PracticeAdmissionTest.replies

    def test_strike_waiting_for_a_writer_cannot_win_after_the_deadline(self):
        """Keep the socket and a draw when SQLite waits, then win a new match once."""
        lobby_id, target, skill, reward = 9480, 9481, 9482, 9483
        start = 1000
        next_start = start + PRACTICE_BATTLE_SECONDS + 100
        arena = Scene(147, (0, 0, 0), instance=46, exit_to=lobby_id, npcs=(SceneNpc(target, 9484, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": arena.class_id, "server_id": target, "hp": 1}],
        }
        cast = integer(1, skill) + integer(2, target)

        def serve(match_start):
            """Start a server for the selected match on the same arena."""
            lobby = Scene(
                lobby_id,
                (3, 0, 0),
                practice_admission={
                    "scene_class": arena.class_id,
                    "role_ids": [1, 2],
                    "battle": {
                        "start_at": match_start,
                        "score_target": target,
                        "finish_on_target": True,
                        "reward": {"item_id": reward, "quantity": 1},
                        "armies": [
                            {"id": 9485, "name": "Cedar", "home": (0, 0, 0)},
                            {"id": 9486, "name": "Birch", "home": (1, 0, 0)},
                        ],
                    },
                },
            )
            return self.serve(
                lobby,
                extra_scenes=(arena,),
                combat=combat,
                bag={"slots": 2, "items": {str(reward): {"max_stack": 10, "bound": True}}},
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            )

        def select(client, *, fresh=False):
            """Acknowledge the first side's lobby then enter the authored match."""
            self.take(client, 10003)
            if fresh:
                self.assertEqual(self.create(client, "DeadlineStrike"), 1)
            else:
                client.send(11271, integer(1, 1))
                self.take(client, 12354)
            self.read_scene(client, 1, class_id=lobby_id)
            client.send(10276, integer(1, 1))
            self.replies(client)
            client.send(11449)
            assigned = dict(scalar_fields(dict(self.replies(client))[10954]))
            self.assertEqual((assigned[1], assigned[2]), (arena.class_id, arena.instance))
            client.send(10276, integer(1, 1))
            packets = dict(self.replies(client))
            self.assertIn(10870, packets)
            self.assertEqual(dict(scalar_fields(packets[13057])), {1: 9485, 2: 0, 3: 9486, 4: 0})

        for times_out in (False, True):
            with self.subTest(sqlite_times_out=times_out):
                self.database = self.directory / f"practice-deadline-{times_out}.sqlite3"
                now = start + PRACTICE_BATTLE_SECONDS - 1
                with serve(start) as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    web.clock = lambda: now
                    select(client, fresh=True)
                    original_attack, original_connect = game.attack, web.connect
                    calling_attack, waiting, finished, busy = local(), Event(), Event(), Event()

                    def attack(*args, **kwargs):
                        """Observe the writer outcome without changing the combat clock."""
                        calling_attack.active = True
                        try:
                            return original_attack(*args, **kwargs)
                        except OperationalError:
                            busy.set()
                            raise
                        finally:
                            finished.set()

                    def observe_writer(statement):
                        """Signal when the attack actually attempts to acquire the writer."""
                        if statement == "BEGIN IMMEDIATE":
                            waiting.set()

                    def connect():
                        """Trace only SQLite connections opened by the attack itself."""
                        database = original_connect()
                        if getattr(calling_attack, "active", False):
                            if times_out:
                                short_busy_timeout(database, milliseconds=100)
                            database.set_trace_callback(observe_writer)
                        return database

                    with closing(original_connect()) as writer:
                        writer.execute("BEGIN IMMEDIATE")
                        with (
                            patch.object(game, "attack", side_effect=attack),
                            patch.object(web, "connect", side_effect=connect),
                        ):
                            try:
                                client.send(12890, cast)
                                self.assertTrue(waiting.wait(3))
                                now = start + PRACTICE_BATTLE_SECONDS
                                if times_out:
                                    self.assertTrue(busy.wait(3))
                            finally:
                                writer.rollback()
                            self.assertTrue(finished.wait(3))
                    self.assertEqual(busy.is_set(), times_out)
                    game.service_actions()
                    member = self.take(client, 12487)
                    self.assertEqual((member[1], member[7], member[8]), (1, b"DeadlineStrike", 9485))
                    self.assertEqual(self.take(client, 10943), {1: 2**64 - 1})
                    self.assertNotIn(10672, dict(self.replies(client)))
                    with closing(web.connect()) as database:
                        targets, grants = database.execute("""
                            SELECT (SELECT COUNT(*) FROM global_practice_battle_targets),
                                   (SELECT COUNT(*) FROM global_practice_battle_reward_receipts)
                        """).fetchone()
                        self.assertEqual((targets, grants), (0, 0))

                with (
                    serve(next_start) as (web, game),
                    self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                ):
                    web.clock = lambda: next_start
                    select(client)
                    client.send(12890, cast)
                    hit = dict(self.replies(client))
                    self.assertEqual(dict(scalar_fields(hit[10672])), {1: target, 2: 0})
                    self.assertEqual(dict(scalar_fields(hit[10943])), {1: 9485})
                    client.send(12890, cast)
                    self.assertTrue({10672, 10943}.isdisjoint(dict(self.replies(client))))
                    with closing(web.connect()) as database:
                        seasons = configure_seasons(
                            [
                                {"starts_at": start, "ends_at": next_start},
                                {"starts_at": next_start, "ends_at": next_start + 1000},
                            ]
                        )
                        previous = standings.leaders(database, scene_class=147, seasons=seasons, at=next_start - 1)
                        current = standings.leaders(database, scene_class=147, seasons=seasons, at=next_start)
                        self.assertEqual([(r["draws"], r["wins"]) for r in previous], [(1, 0), (1, 0)])
                        self.assertEqual((current[0]["army_id"], current[0]["wins"]), (9485, 1))
                        self.assertEqual([r["draws"] for r in current], [0, 0])
                        self.assertEqual(
                            [
                                tuple(row)
                                for row in database.execute("""
                            SELECT start_at, winner FROM global_battle_standings ORDER BY start_at
                        """)
                            ],
                            [(start, None), (next_start, 9485)],
                        )
                        self.assertEqual(
                            [
                                tuple(row)
                                for row in database.execute("""
                            SELECT start_at, character_id, quantity FROM global_practice_battle_reward_receipts
                        """)
                            ],
                            [(next_start, 1, 1)],
                        )
