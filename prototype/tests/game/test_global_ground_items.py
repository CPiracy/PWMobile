"""Verify contributor selection for authored shared ground drops."""

import sqlite3
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from pwm.game.global_ground_items import (
    GroundDrop,
    initialize_contributions,
    record_contribution,
    select_recipient,
)


class RecordContributionTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.enterContext(closing(self.database))
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.executescript("""
            CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY);
            CREATE TABLE global_role_stats (character_id INTEGER PRIMARY KEY, hp INTEGER);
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
        self.database.executemany(
            "INSERT INTO global_role_stats VALUES (?, ?)",
            ((role, 1) for role in (10, 20, 30, 40, 50)),
        )
        self.database.executemany("INSERT INTO parties VALUES (?)", ((party,) for party in (1, 2)))
        self.database.executemany("INSERT INTO party_members VALUES (?, ?)", ((10, 1), (20, 1), (30, 2), (40, 2)))
        self.database.execute("INSERT INTO global_shared_combat_spawns VALUES (100, 1, 900)")
        initialize_contributions(self.database)
        self.scene = SimpleNamespace(class_id=100, instance=1)

    def contribute(self, role, amount, *, generation=1, final=False):
        return record_contribution(self.database, role, self.scene, 900, generation, amount, final=final)

    def test_select_recipient_uses_only_alive_party_members_within_strict_range(self):
        self.database.execute("UPDATE global_role_stats SET hp = 0 WHERE character_id = 20")
        drop = GroundDrop(1, 10, 700, True, 1, (0, 0, 0), party_id=1)
        positions = {
            10: (99.999, 0, 0),
            20: (1, 0, 0),
            30: (1, 0, 0),
            40: (1, 0, 0),
            50: (1, 0, 0),
        }

        def choose_one(candidates):
            self.assertEqual(set(candidates), {10})
            return candidates[0]

        with patch("pwm.game.global_ground_items.choice", side_effect=choose_one):
            self.assertEqual(select_recipient(self.database, drop, positions), 10)

        positions[10] = (100, 0, 0)
        with patch("pwm.game.global_ground_items.choice") as choose:
            self.assertIsNone(select_recipient(self.database, drop, positions))
            choose.assert_not_called()

    def test_select_recipient_candidate_set_does_not_depend_on_position_order(self):
        drop = GroundDrop(2, 10, 700, True, 1, (0, 0, 0), party_id=1)
        positions = {10: (2, 0, 0), 20: (3, 0, 0)}
        expected = {10, 20}

        for ordered_positions in (positions, dict(reversed(tuple(positions.items())))):

            def choose_one(candidates):
                self.assertEqual(set(candidates), expected)
                return candidates[0]

            with (
                self.subTest(order=tuple(ordered_positions)),
                patch(
                    "pwm.game.global_ground_items.choice",
                    side_effect=choose_one,
                ),
            ):
                self.assertIn(select_recipient(self.database, drop, ordered_positions), expected)

    def test_first_solo_hit_affects_only_loot_even_after_a_membership_change(self):
        ledger = []
        record_contribution(self.database, 50, self.scene, 900, 1, 6, final=False, opening_hp=20)
        self.database.execute("INSERT INTO party_members VALUES (50, 1)")
        self.contribute(50, 2)
        self.contribute(20, 6)
        owner = record_contribution(self.database, 30, self.scene, 900, 1, 6, final=True, contributions=ledger)
        self.assertEqual(owner, (50, None))
        self.assertCountEqual([tuple(row) for row in ledger], [(50, None, 6), (50, 1, 2), (20, 1, 6), (30, 2, 6)])

    def test_opening_party_cannot_pass_a_bonus_to_itself_or_the_next_solo(self):
        for disband in (False, True):
            with self.subTest(disband=disband):
                record_contribution(self.database, 10, self.scene, 900, 1, 6, final=False, opening_hp=20)
                if disband:
                    self.database.execute("DELETE FROM parties WHERE id = 1")
                self.contribute(50, 6)
                self.assertEqual(self.contribute(30, 8, final=True), (30, 2))

    def test_first_solo_bonus_rounds_down_and_applies_only_once(self):
        self.database.execute("DELETE FROM party_members WHERE character_id = 20")
        record_contribution(self.database, 50, self.scene, 900, 1, 2, final=False, opening_hp=19)
        self.contribute(50, 2)
        self.contribute(20, 6)
        self.assertEqual(self.contribute(30, 9, final=True), (30, 2))

    def test_old_ledger_keeps_actual_damage_without_assigning_a_retroactive_bonus(self):
        self.contribute(50, 6)
        self.database.execute("ALTER TABLE global_drop_contributions DROP COLUMN opening_bonus")
        initialize_contributions(self.database)
        initialize_contributions(self.database)
        self.assertEqual(self.contribute(10, 7, final=True), (10, 1))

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
