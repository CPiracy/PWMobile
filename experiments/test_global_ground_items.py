"""Verify contributor selection for authored shared ground drops."""

from contextlib import closing
import sqlite3
from types import SimpleNamespace
import unittest

from global_ground_items import initialize_contributions, record_contribution


class RecordContributionTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.enterContext(closing(self.database))
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.executescript("""
            CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY);
            CREATE TABLE parties (id INTEGER PRIMARY KEY);
            CREATE TABLE party_members (
                character_id INTEGER PRIMARY KEY REFERENCES global_roles ON DELETE CASCADE,
                party_id INTEGER NOT NULL REFERENCES parties ON DELETE CASCADE
            );
            CREATE TABLE global_shared_combat_spawns (
                scene_class INTEGER NOT NULL,
                scene_instance INTEGER NOT NULL,
                actor_id INTEGER NOT NULL,
                PRIMARY KEY (scene_class, scene_instance, actor_id)
            );
        """)
        self.database.executemany("INSERT INTO global_roles VALUES (?)", ((role,) for role in (10, 20, 30, 40, 50)))
        self.database.executemany("INSERT INTO parties VALUES (?)", ((party,) for party in (1, 2)))
        self.database.executemany("INSERT INTO party_members VALUES (?, ?)", ((10, 1), (20, 1), (30, 2), (40, 2)))
        self.database.execute("INSERT INTO global_shared_combat_spawns VALUES (100, 1, 900)")
        initialize_contributions(self.database)
        self.scene = SimpleNamespace(class_id=100, instance=1)

    def contribute(self, role, amount, *, generation=1, final=False):
        return record_contribution(self.database, role, self.scene, 900, generation, amount, final=final)

    def test_sums_party_members_against_an_individual_solo(self):
        self.assertIsNone(self.contribute(10, 3))
        self.assertIsNone(self.contribute(50, 5))
        self.assertEqual(self.contribute(20, 4, final=True), (10, 1))

    def test_keeps_contributions_from_different_generations_separate(self):
        self.assertIsNone(self.contribute(10, 9, generation=1))
        self.assertEqual(self.contribute(50, 2, generation=2, final=True), (50, None))
        rows = self.database.execute(
            "SELECT generation, character_id, amount FROM global_drop_contributions",
        ).fetchall()
        self.assertEqual(rows, [(1, 10, 9)])

    def test_tied_solo_scores_go_to_the_first_contributor(self):
        self.database.execute("DELETE FROM party_members WHERE character_id = 40")
        self.assertIsNone(self.contribute(50, 5))
        self.assertEqual(self.contribute(40, 5, final=True), (50, None))

    def test_leaving_and_joining_another_party_does_not_move_old_contribution(self):
        self.assertIsNone(self.contribute(10, 4))
        self.database.execute("DELETE FROM party_members WHERE character_id = 10")
        self.database.execute("INSERT INTO party_members VALUES (10, 2)")
        self.assertIsNone(self.contribute(10, 2))
        self.assertEqual(self.contribute(20, 3, final=True), (10, 1))

    def test_disband_removes_contribution_instead_of_inheriting_it(self):
        self.assertIsNone(self.contribute(10, 9))
        self.database.execute("DELETE FROM parties WHERE id = 1")
        self.database.execute("INSERT INTO party_members VALUES (10, 2)")
        self.assertIsNone(self.contribute(10, 1))
        self.assertEqual(self.contribute(20, 2, final=True), (20, None))

    def test_rollback_restores_preexisting_totals_without_double_count(self):
        self.contribute(10, 4)
        self.contribute(40, 3)
        self.database.commit()
        self.database.execute("BEGIN")
        self.assertEqual(self.contribute(10, 1, final=True), (10, 1))
        self.database.rollback()
        rows = self.database.execute(
            "SELECT character_id, amount FROM global_drop_contributions ORDER BY character_id",
        ).fetchall()
        self.assertEqual(rows, [(10, 4), (40, 3)])

        self.database.execute("BEGIN")
        self.assertEqual(self.contribute(10, 1, final=True), (10, 1))
        self.database.commit()
        self.assertEqual(self.database.execute("SELECT COUNT(*) FROM global_drop_contributions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
