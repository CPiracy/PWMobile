"""Exercise Guild League state isolation when the arena is reused."""

import sqlite3
import unittest
from contextlib import ExitStack, closing
from functools import partial

import test_global_game as fixture
import test_practice_admission as practice_fixture

from pwm.game import global_battle_standings, global_practice_battle
from pwm.game.global_combat import COMBAT_TARGET_SCHEMA
from pwm.game.global_game import (
    PRACTICE_BATTLE_RESULT_SCHEMA,
    PRACTICE_BATTLE_REWARD_SCHEMA,
    PRACTICE_MATCH_ENTRY_SCHEMA,
    GlobalGameServer,
    PracticeAdmission,
    Scene,
    SceneNpc,
)
from pwm.protocol.global_wire import integer, scalar_fields


class PracticeBattleIsolationTest(unittest.TestCase):
    setUp = practice_fixture.PracticeAdmissionTest.setUp
    serve = practice_fixture.PracticeAdmissionTest.serve
    ticket = practice_fixture.PracticeAdmissionTest.ticket
    connect = practice_fixture.PracticeAdmissionTest.connect
    take_body = practice_fixture.PracticeAdmissionTest.take_body
    take = practice_fixture.PracticeAdmissionTest.take
    create = practice_fixture.PracticeAdmissionTest.create
    read_scene = practice_fixture.PracticeAdmissionTest.read_scene
    replies = practice_fixture.PracticeAdmissionTest.replies

    def test_new_battle_uses_its_own_target_health_and_reward(self):
        """Use a real attack and reenter the same arena under two changed profiles."""
        lobby_id, arena_id, target, skill, reward = 9460, 147, 9462, 9463, 9464
        old_start, next_start = 1000, 2000
        arena = Scene(
            arena_id, (0, 0, 0), instance=46, exit_to=lobby_id, npcs=(SceneNpc(target, 9470, (1, 0, 0), 1, 2),)
        )
        accounts = fixture.ACCOUNTS | {"visitor": "synthetic-guild-league-result-revision"}
        armies = [{"id": 9471, "name": "Cedar", "home": (0, 0, 0)}, {"id": 9472, "name": "Birch", "home": (1, 0, 0)}]
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": arena_id, "server_id": target, "hp": 1}],
        }

        def serve(start, roles):
            lobby = Scene(
                lobby_id,
                (3, 0, 0),
                practice_admission={
                    "scene_class": arena_id,
                    "role_ids": roles,
                    "battle": {
                        "start_at": start,
                        "armies": armies,
                        "score_target": target,
                        "finish_on_target": True,
                        "reward": {"item_id": reward, "quantity": 1},
                    },
                },
            )
            return self.serve(
                lobby,
                accounts=accounts,
                extra_scenes=(arena,),
                combat=combat,
                bag={"slots": 2, "items": {str(reward): {"max_stack": 10, "bound": True}}},
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            )

        def acknowledge(client):
            client.send(10276, integer(1, 1))
            packets = dict(self.replies(client))
            return {
                opcode: dict(scalar_fields(packets[opcode]))
                for opcode in (10870, 11155, 13057, 10943)
                if opcode in packets
            }

        def signup(client):
            client.send(11449)
            reply = dict(self.replies(client))
            return dict(scalar_fields(reply[10954]))[1] if 10954 in reply else None

        def connect(web, game, stack, role, *, fresh=False, expected=lobby_id):
            token = list(accounts.values())[role - 1]
            client = stack.enter_context(self.connect(game, self.ticket(web, token)[1]))
            self.take(client, 10003)
            if fresh:
                self.assertEqual(self.create(client, f"BattleRevision{role}"), role)
            else:
                client.send(11271, integer(1, role))
                self.take(client, 12354)
            self.read_scene(client, role, class_id=expected)
            return client, acknowledge(client)

        def rows(web):
            with closing(web.connect()) as database:
                result = [
                    tuple(row)
                    for row in database.execute(
                        "SELECT start_at, winner_id FROM global_practice_battle_results ORDER BY start_at"
                    )
                ]
                grants = [
                    tuple(row)
                    for row in database.execute(
                        "SELECT start_at, character_id, quantity FROM global_practice_battle_reward_receipts ORDER BY start_at"
                    )
                ]

                items = [
                    tuple(row)
                    for row in database.execute(
                        "SELECT character_id, quantity FROM global_bag WHERE item_id = ? ORDER BY character_id",
                        (reward,),
                    )
                ]
            return result, grants, items

        with serve(old_start, [1, 2]) as (web, game), ExitStack() as stack:
            web.clock = lambda: old_start
            first, _, _ = (connect(web, game, stack, role, fresh=True)[0] for role in (1, 2, 3))
            self.assertEqual(signup(first), arena_id)
            self.assertEqual(acknowledge(first)[13057], {1: 9471, 2: 0, 3: 9472, 4: 0})
            first.send(12890, integer(1, skill) + integer(2, target))
            self.assertEqual([code for code, _ in self.replies(first)].count(10943), 1)
            game.publish_practice_score(game.scenes[arena_id])
            self.assertNotIn(10943, dict(self.replies(first)))
            self.assertEqual(rows(web), ([(1000, 1)], [(1000, 1, 1)], [(1, 1)]))

        with serve(old_start, [1, 3]) as (web, game), ExitStack() as stack:
            web.clock = lambda: old_start
            first, _ = connect(web, game, stack, 1)
            third, _ = connect(web, game, stack, 3)
            self.assertEqual([signup(first), signup(third)], [None, None])
            self.assertFalse(game.transfer_role("visitor", 3, arena_id))
            self.assertEqual(rows(web), ([(1000, 1)], [(1000, 1, 1)], [(1, 1)]))

        with serve(next_start, [1, 2]) as (web, game), ExitStack() as stack:
            web.clock = lambda: next_start
            first, _ = connect(web, game, stack, 1)
            self.assertEqual(signup(first), arena_id)
            initial = acknowledge(first)
            self.assertEqual(initial[13057], {1: 9471, 2: 0, 3: 9472, 4: 0})
            self.assertEqual(dict(scalar_fields(initial[10870][1]))[12], 1)
            self.assertNotIn(10943, initial)

        with serve(next_start, [1, 2]) as (web, game), ExitStack() as stack:
            web.clock = lambda: next_start + 900
            _, settled = connect(web, game, stack, 1, expected=arena_id)
            self.assertEqual(settled[10943], {1: 2**64 - 1})
            self.assertEqual(rows(web), ([(1000, 1)], [(1000, 1, 1)], [(1, 1)]))

    def test_imports_legacy_health_once_only_for_its_recorded_battle(self):
        """Keep known active and finished legacy matches with their original sides."""
        arena = Scene(147, (0, 0, 0), instance=46)
        target, reward = 9462, 9464
        armies = [{"id": 9471, "name": "Cedar", "home": (0, 0, 0)}, {"id": 9472, "name": "Birch", "home": (1, 0, 0)}]

        def admission(start, roles):
            """Construct the authored battle identity used by legacy entries."""
            return PracticeAdmission(
                arena.class_id,
                roles,
                battle={
                    "start_at": start,
                    "armies": armies,
                    "score_target": target,
                },
            )

        for finished in (False, True):
            with self.subTest(finished=finished), closing(sqlite3.connect(":memory:")) as database:
                database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
                database.execute("INSERT INTO global_roles VALUES (1), (2), (3)")
                for schema in (
                    COMBAT_TARGET_SCHEMA,
                    PRACTICE_MATCH_ENTRY_SCHEMA,
                    PRACTICE_BATTLE_RESULT_SCHEMA,
                    PRACTICE_BATTLE_REWARD_SCHEMA,
                    global_battle_standings.SCHEMA,
                    global_practice_battle.MATCH_SCHEMA,
                    global_practice_battle.TARGET_SCHEMA,
                    global_practice_battle.UPGRADE_SCHEMA,
                ):
                    database.execute(schema)
                old = admission(1000, [1, 2])
                database.execute(
                    """
                    INSERT INTO global_practice_match_entries (character_id, scene_class, match_key, lobby_class)
                    VALUES (?, ?, ?, ?)
                """,
                    (1, arena.class_id, old.battle_entry_key(arena), 9460),
                )
                old_hp = 0 if finished else 4
                database.execute(
                    "INSERT INTO global_combat_targets VALUES (?, ?, ?, ?, ?)",
                    (1, arena.class_id, arena.instance, target, old_hp),
                )
                if finished:
                    database.execute(
                        "INSERT INTO global_practice_battle_results VALUES (?, ?, ?, ?)",
                        (arena.class_id, arena.instance, 1000, 1),
                    )
                    database.execute(
                        "INSERT INTO global_practice_battle_reward_receipts VALUES (?, ?, ?, ?, ?, ?)",
                        (arena.class_id, arena.instance, 1000, 1, reward, 1),
                    )

                self.assertFalse(global_practice_battle.prepare(database, arena, admission(1000, [1, 3])))
                self.assertTrue(global_practice_battle.prepare(database, arena, old))
                self.assertEqual(global_practice_battle.health(database, (147, 46, 1000), 1, target), old_hp)

                newer = admission(2000, [1, 2])
                self.assertTrue(global_practice_battle.prepare(database, arena, newer))
                database.execute(
                    "UPDATE global_practice_match_entries SET match_key = ? WHERE character_id = 1",
                    (newer.battle_entry_key(arena),),
                )
                self.assertTrue(global_practice_battle.prepare(database, arena, newer))
                self.assertIsNone(global_practice_battle.health(database, (147, 46, 2000), 1, target))
                self.assertEqual(database.execute("SELECT hp FROM global_combat_targets").fetchone(), (old_hp,))
                self.assertEqual(
                    database.execute(
                        "SELECT start_at, character_id FROM global_practice_battle_reward_receipts"
                    ).fetchall(),
                    [(1000, 1)] if finished else [],
                )
