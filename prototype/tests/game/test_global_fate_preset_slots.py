"""Verify local Fate preset item ownership and slot persistence."""

import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from pwm.game.global_fate_presets import (
    SCHEMA,
    active_preset,
    create_slot_schema,
    create_upgrade_schema,
    slots,
    snapshot,
    update_slot,
    upgrade,
    upgraded,
)

ALLOWED_SLOTS = {0: {7001}, 1: {7001, 7002}}


class FatePresetSlotsTest(unittest.TestCase):
    def setUp(self):
        self.database_path = Path(self.enterContext(TemporaryDirectory())) / "world.sqlite3"
        self.database = self.enterContext(closing(sqlite3.connect(self.database_path)))
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        self.database.execute("""
            CREATE TABLE global_bag (
                guid INTEGER PRIMARY KEY,
                character_id INTEGER NOT NULL REFERENCES global_roles(character_id),
                slot INTEGER NOT NULL,
                item_id INTEGER NOT NULL,
                bound INTEGER NOT NULL,
                quantity INTEGER NOT NULL
            )
        """)
        self.database.executemany("INSERT INTO global_roles VALUES (?)", ((1,), (2,)))
        self.database.executemany(
            "INSERT INTO global_bag VALUES (?, ?, ?, ?, 1, ?)",
            (
                (10, 1, 0, 7001, 1),
                (11, 1, 1, 7002, 1),
                (12, 1, 2, 7001, 2),
                (13, 1, 3, 7001, 1),
                (20, 2, 0, 7001, 1),
                (30, 1, 4, 8000, 3),
            ),
        )
        self.database.execute(SCHEMA)
        create_slot_schema(self.database)
        create_upgrade_schema(self.database)
        self.database.commit()

    def test_requires_existing_owner_current_preset_compatible_slot_and_single_item(self):
        with self.database:
            self.assertFalse(update_slot(self.database, 99, 0, 0, 10, allowed_slots=ALLOWED_SLOTS))
            self.assertFalse(update_slot(self.database, 1, 1, 0, 10, allowed_slots=ALLOWED_SLOTS))
            self.assertFalse(update_slot(self.database, 1, 0, 9, 10, allowed_slots=ALLOWED_SLOTS))
            self.assertFalse(update_slot(self.database, 1, 0, 0, 11, allowed_slots=ALLOWED_SLOTS))
            self.assertFalse(update_slot(self.database, 1, 0, 0, 12, allowed_slots=ALLOWED_SLOTS))
            self.assertFalse(update_slot(self.database, 1, 0, 0, 20, allowed_slots=ALLOWED_SLOTS))
            self.assertFalse(update_slot(self.database, 1, 0, 0, 2**63, allowed_slots=ALLOWED_SLOTS))
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {})

            self.assertTrue(update_slot(self.database, 1, 0, 0, 10, allowed_slots=ALLOWED_SLOTS))
            self.assertFalse(update_slot(self.database, 1, 0, 1, 10, allowed_slots=ALLOWED_SLOTS))
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {0: 10})
            self.assertTrue(update_slot(self.database, 1, 0, 0, None, allowed_slots=ALLOWED_SLOTS))
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {})

    def test_presets_keep_independent_item_selections_and_restore_after_restart(self):
        with self.database:
            self.assertEqual(active_preset(self.database, 1), 0)
            self.assertTrue(update_slot(self.database, 1, 0, 0, 10, allowed_slots=ALLOWED_SLOTS))
            snapshot(self.database, 1, selected=1)
            self.assertTrue(update_slot(self.database, 1, 1, 0, 13, allowed_slots=ALLOWED_SLOTS))
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {0: 13})
            snapshot(self.database, 1, selected=0)
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {0: 10})
            snapshot(self.database, 1, selected=1)
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {0: 13})

        saved = self.database.execute("""
            SELECT preset_id, slot_id, guid FROM global_fate_preset_slots
            WHERE character_id = 1 ORDER BY preset_id, slot_id
        """).fetchall()
        self.assertEqual(saved, [(0, 0, 10), (1, 0, 13)])

    def test_item_transfer_and_deletion_permanently_clear_saved_selection(self):
        with self.database:
            self.assertTrue(update_slot(self.database, 1, 0, 0, 10, allowed_slots=ALLOWED_SLOTS))
            self.assertTrue(upgrade(self.database, 1, 10, item_ids={7001}, material_id=8000, quantity=2))
            self.database.execute("UPDATE global_bag SET item_id = 7002 WHERE guid = 10")
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {})
            self.assertFalse(upgraded(self.database, 10))
            self.database.execute("UPDATE global_bag SET item_id = 7001 WHERE guid = 10")
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {})
            self.assertTrue(update_slot(self.database, 1, 0, 0, 10, allowed_slots=ALLOWED_SLOTS))
            self.database.execute("UPDATE global_bag SET character_id = 2 WHERE guid = 10")
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {})
            self.database.execute("UPDATE global_bag SET character_id = 1 WHERE guid = 10")
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {})

            self.assertTrue(update_slot(self.database, 1, 0, 0, 10, allowed_slots=ALLOWED_SLOTS))
            self.database.execute("DELETE FROM global_bag WHERE guid = 10")
            self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {})
            self.assertEqual(
                self.database.execute(
                    "SELECT COUNT(*) FROM global_fate_preset_slots WHERE character_id = 1"
                ).fetchone()[0],
                0,
            )

    def test_database_failure_rolls_back_slot_write(self):
        with self.database:
            self.database.execute("""
                CREATE TRIGGER reject_fate_preset_slot BEFORE INSERT ON global_fate_preset_slots
                BEGIN SELECT RAISE(ABORT, 'unavailable'); END
            """)
            with self.assertRaises(sqlite3.IntegrityError):
                update_slot(self.database, 1, 0, 0, 10, allowed_slots=ALLOWED_SLOTS)
        self.assertEqual(slots(self.database, 1, allowed_slots=ALLOWED_SLOTS), {})

    def test_upgrade_spends_once_and_follows_the_item_until_deletion(self):
        with self.database:
            self.assertTrue(upgrade(self.database, 1, 10, item_ids={7001}, material_id=8000, quantity=2))
            self.assertTrue(upgraded(self.database, 10))
            self.assertFalse(upgrade(self.database, 1, 10, item_ids={7001}, material_id=8000, quantity=2))
            self.assertFalse(upgrade(self.database, 2, 10, item_ids={7001}, material_id=8000, quantity=2))
            self.assertFalse(upgrade(self.database, 1, 20, item_ids={7001}, material_id=8000, quantity=2))
            self.assertFalse(upgrade(self.database, 1, 12, item_ids={7001}, material_id=8000, quantity=2))
            self.assertFalse(upgrade(self.database, 1, 2**63, item_ids={7001}, material_id=8000, quantity=2))
            self.assertEqual(self.database.execute("SELECT quantity FROM global_bag WHERE guid = 30").fetchone()[0], 1)

        self.database.close()
        self.database = self.enterContext(closing(sqlite3.connect(self.database_path)))
        self.database.execute("PRAGMA foreign_keys = ON")
        self.assertTrue(upgraded(self.database, 10))

        with self.database:
            self.database.execute("UPDATE global_bag SET item_id = 7002 WHERE guid = 10")
        self.assertFalse(upgraded(self.database, 10))
        with self.database:
            self.database.execute("DELETE FROM global_bag WHERE guid = 10")
        self.assertFalse(upgraded(self.database, 10))

    def test_upgrade_database_failure_rolls_back_material_spend(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with self.database:
                self.database.execute("""
                    CREATE TRIGGER reject_fate_item_upgrade BEFORE INSERT ON global_fate_item_upgrades
                    BEGIN SELECT RAISE(ABORT, 'unavailable'); END
                """)
                upgrade(self.database, 1, 10, item_ids={7001}, material_id=8000, quantity=2)
        self.assertFalse(upgraded(self.database, 10))
        self.assertEqual(self.database.execute("SELECT quantity FROM global_bag WHERE guid = 30").fetchone()[0], 3)

    def test_ignored_upgrade_write_does_not_consume_material(self):
        with self.database:
            self.database.execute("""
                CREATE TRIGGER ignore_fate_item_upgrade BEFORE INSERT ON global_fate_item_upgrades
                BEGIN SELECT RAISE(IGNORE); END
            """)
            self.assertFalse(upgrade(self.database, 1, 10, item_ids={7001}, material_id=8000, quantity=2))
        self.assertFalse(upgraded(self.database, 10))
        self.assertEqual(self.database.execute("SELECT quantity FROM global_bag WHERE guid = 30").fetchone()[0], 3)


if __name__ == "__main__":
    unittest.main()
