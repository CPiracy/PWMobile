from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

import global_combat as combat


ROOM = (40_101, 2**31)
ACTOR = 2**32 - 1
KEY = (*ROOM, ACTOR)
NEXT_ROOM = (ROOM[0], ROOM[1] + 1)


class SharedSpawnTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = directory / "shared-spawns.sqlite3"
        self.assertTrue(hasattr(combat, "SHARED_SPAWN_SCHEMA"), "Shared target storage has no opt-in schema")
        with closing(sqlite3.connect(self.path)) as database:
            database.execute(combat.SHARED_SPAWN_SCHEMA)

    @contextmanager
    def writer(self):
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute("BEGIN IMMEDIATE")
            yield database

    def damage(self, database, *, key=KEY, generation=1, damage=7, now_ms=1000, respawn_ms=250):
        return combat.damage_shared_spawn(database, key, max_hp=7, expected_generation=generation,
                                          damage=damage, now_ms=now_ms, respawn_ms=respawn_ms)

    def test_one_winner_and_one_new_life_at_the_deadline(self):
        barrier = Barrier(2, timeout=5)

        def finish():
            barrier.wait()
            with self.writer() as database:
                return self.damage(database)

        with self.writer() as database:
            self.assertEqual(self.damage(database, damage=2), combat.SharedSpawn(5, 1, None, 7))
        with ThreadPoolExecutor(max_workers=2) as threads:
            contenders = [threads.submit(finish) for _ in range(2)]
            results = [contender.result(timeout=10) for contender in contenders]
        dead = combat.SharedSpawn(0, 1, 1250, 7)
        self.assertCountEqual(results, [dead, None])

        with self.writer() as database:
            self.assertEqual(combat.load_shared_spawns(database, *ROOM), {ACTOR: dead})
            self.assertEqual(combat.load_shared_spawns(database, *NEXT_ROOM), {})
            self.assertEqual(combat.shared_spawn_rooms_due(database, 1249), ())
            self.assertEqual(combat.restore_due_shared_spawns(database, *ROOM, 1249), {})
            self.assertIsNone(self.damage(database, now_ms=1249))
            self.assertEqual(combat.shared_spawn_rooms_due(database, 1250), (ROOM,))
            self.assertEqual(combat.restore_due_shared_spawns(database, *NEXT_ROOM, 1250), {})
            full = combat.SharedSpawn(7, 2, None, 7)
            self.assertEqual(combat.restore_due_shared_spawns(database, *ROOM, 1250), {ACTOR: full})
            self.assertEqual(combat.restore_due_shared_spawns(database, *ROOM, 1250), {})
            self.assertIsNone(self.damage(database, now_ms=1250))

        with self.writer() as database:
            self.assertEqual(combat.load_shared_spawns(database, *ROOM), {ACTOR: full})
            self.assertEqual(combat.shared_spawn_rooms_due(database, 1250), ())
            self.assertEqual(self.damage(database, generation=2, damage=1, now_ms=1250),
                             combat.SharedSpawn(6, 2, None, 7))
            self.assertEqual(self.damage(database, key=(*NEXT_ROOM, ACTOR), damage=1, now_ms=1250),
                             combat.SharedSpawn(6, 1, None, 7))

    def test_keys_and_deadlines_do_not_wrap(self):
        with self.writer() as database:
            for key in ((0, 1, 1), (1, -1, 1), (1, 1, 2**32), (1, True, 1), (1, 1, "1"), (1, 1)):
                with self.subTest(key=key), self.assertRaises(Exception):
                    self.damage(database, key=key)
            for value in (True, 0, -1, 2**63):
                with self.subTest(generation=value), self.assertRaises(Exception):
                    self.damage(database, generation=value)
            with self.assertRaises(Exception):
                self.damage(database, now_ms=2**63-10, respawn_ms=20)
            near_dword = 2**32-1
            edge = (near_dword, near_dword, 1)
            self.assertEqual(self.damage(database, key=edge, now_ms=near_dword, respawn_ms=1),
                             combat.SharedSpawn(0, 1, 2**32, 7))
            self.assertEqual(combat.shared_spawn_rooms_due(database, near_dword), ())
            self.assertEqual(combat.shared_spawn_rooms_due(database, 2**32), (edge[:2],))
            self.assertEqual(combat.restore_due_shared_spawns(database, *edge[:2], 2**32),
                             {1: combat.SharedSpawn(7, 2, None, 7)})

    def test_existing_respawn_survives_upgrade_and_next_corpse_survives_reopen(self):
        """Preserve the old deadline and use a persisted corpse deadline for the next life."""
        with self.writer() as database:
            database.execute("ALTER TABLE global_shared_combat_spawns DROP COLUMN corpse_until_ms")
            database.execute("""
                INSERT INTO global_shared_combat_spawns
                    (scene_class, scene_instance, actor_id, hp, max_hp, generation, respawn_at_ms)
                VALUES (?, ?, ?, 0, 7, 1, 1250)
            """, KEY)
        with self.writer() as database:
            combat.initialize_shared_spawns(database)
            self.assertEqual(combat.load_shared_spawns(database, *ROOM), {ACTOR: combat.SharedSpawn(0, 1, 1250, 7)})
            self.assertEqual(combat.shared_spawn_rooms_due(database, 1249), ())
            self.assertEqual(combat.restore_due_shared_spawns(database, *ROOM, 1250),
                             {ACTOR: combat.SharedSpawn(7, 2, None, 7)})
            combat.damage_shared_spawn(database, KEY, max_hp=7, expected_generation=2, damage=7,
                                       now_ms=1250, corpse_ms=5500, respawn_ms=1000)
        with self.writer() as database:
            combat.initialize_shared_spawns(database)
            self.assertEqual(combat.load_shared_spawns(database, *ROOM),
                             {ACTOR: combat.SharedSpawn(0, 2, 7750, 7, 6750)})
            self.assertEqual(combat.shared_spawn_rooms_due(database, 6749), ())
            self.assertEqual(combat.shared_spawn_rooms_due(database, 6750), (ROOM,))
            self.assertEqual(combat.remove_due_shared_corpses(database, *ROOM, 6750), 1)
            self.assertEqual(combat.remove_due_shared_corpses(database, *ROOM, 6750), 0)
            self.assertEqual(combat.restore_due_shared_spawns(database, *ROOM, 6750), {})
        with self.writer() as database:
            self.assertEqual(combat.load_shared_spawns(database, *ROOM), {ACTOR: combat.SharedSpawn(0, 2, 7750, 7)})
            self.assertEqual(combat.restore_due_shared_spawns(database, *ROOM, 7750),
                             {ACTOR: combat.SharedSpawn(7, 3, None, 7)})

    def test_a_write_failure_rolls_back_the_caller_and_all_due_spawns(self):
        with self.writer() as database:
            database.execute("CREATE TABLE observations (value INTEGER)")
            database.execute("""
                CREATE TRIGGER skip_shared_spawn BEFORE INSERT ON global_shared_combat_spawns
                BEGIN SELECT RAISE(IGNORE); END
            """)
        with self.assertRaises(Exception), self.writer() as database:
            database.execute("INSERT INTO observations VALUES (1)")
            self.damage(database)
        with self.writer() as database:
            self.assertEqual(database.execute("SELECT value FROM observations").fetchall(), [])
            self.assertEqual(combat.load_shared_spawns(database, *ROOM), {})
            database.execute("DROP TRIGGER skip_shared_spawn")
            self.damage(database, key=(*ROOM, 1))
            self.damage(database)
            database.execute(f"""
                CREATE TRIGGER skip_shared_revive BEFORE UPDATE ON global_shared_combat_spawns
                WHEN NEW.actor_id = {ACTOR} BEGIN SELECT RAISE(IGNORE); END
            """)
        with self.assertRaises(Exception), self.writer() as database:
            combat.restore_due_shared_spawns(database, *ROOM, 1250)
        with self.writer() as database:
            dead = combat.SharedSpawn(0, 1, 1250, 7)
            self.assertEqual(combat.load_shared_spawns(database, *ROOM), {1: dead, ACTOR: dead})
            database.execute("DROP TRIGGER skip_shared_revive")
            self.assertEqual(len(combat.restore_due_shared_spawns(database, *ROOM, 1250)), 2)

    def test_mutations_require_the_callers_write_transaction(self):
        with closing(sqlite3.connect(self.path)) as database:
            self.assertEqual(combat.load_shared_spawns(database, *ROOM), {})
            with self.assertRaises(Exception):
                self.damage(database)
            with self.assertRaises(Exception):
                combat.restore_due_shared_spawns(database, *ROOM, 1250)
