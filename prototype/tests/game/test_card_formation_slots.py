"""Verify migration and uniqueness rules for card formation slots."""

import sqlite3
import unittest
from contextlib import closing

from pwm.game.global_card_formation import RANK_SCHEMA, CardFormation, initialize


class CardFormationSlotsTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.enterContext(closing(self.database))
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        self.database.executemany("INSERT INTO global_roles VALUES (?)", ((1,), (2,)))
        self.database.execute("""
            CREATE TABLE global_card_formation_slot (
                character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
                array_idx INTEGER NOT NULL CHECK (array_idx IN (0, 1)),
                card_guid INTEGER NOT NULL,
                slot INTEGER NOT NULL CHECK (slot BETWEEN 0 AND 4),
                PRIMARY KEY (character_id, array_idx)
            )
        """)
        self.database.executemany(
            "INSERT INTO global_card_formation_slot VALUES (?, ?, ?, ?)",
            ((1, 0, 100, 2), (1, 1, 101, 4), (2, 0, 102, 3)),
        )

    def test_exp_rune_stacks_respect_owner_and_existing_card_capacity(self):
        """Refuse a new template at capacity but keep crediting an existing stack."""
        initialize(self.database)
        self.database.execute(RANK_SCHEMA)
        profile = {"role_id": 1, "guid": 100, "card_id": 1, "slots": [0], "rank_material_guid": 101}
        formation = CardFormation.parse(profile)
        self.assertFalse(formation.grant_exp_runes(self.database, 2, 3001, 1))
        self.assertTrue(formation.grant_exp_runes(self.database, 1, 3001, 1))
        extra = [{"guid": 1000 + n, "card_id": n + 2, "slots": [0]} for n in range(197)]
        full = CardFormation.parse(dict(profile, additional_cards=extra))
        self.assertFalse(full.grant_exp_runes(self.database, 1, 3002, 1))
        self.assertTrue(full.grant_exp_runes(self.database, 1, 3001, 2))
        self.assertEqual(self.database.execute("SELECT * FROM global_exp_runes").fetchall(), [(1, 3001, 3)])
        full.save_rank(self.database)
        self.assertTrue(full.grant_exp_runes(self.database, 1, 3002, 1))

    def test_parse_accepts_resonance_for_configured_ordinary_cards(self):
        profile = {
            "role_id": 1,
            "guid": 100,
            "card_id": 501,
            "slots": [0],
            "additional_cards": [{"guid": 101, "card_id": 502, "slots": [1]}],
            "resonance": {"card_ids": [501, 502], "critical_bonus": 17},
        }

        self.assertIsNotNone(CardFormation.parse(profile))

    def test_parse_rejects_invalid_resonance_card_sets_and_bonuses(self):
        additional_cards = [{"guid": 100 + card_id, "card_id": card_id, "slots": [0]} for card_id in range(502, 507)]
        base = {
            "role_id": 1,
            "guid": 100,
            "card_id": 501,
            "slots": [0],
            "additional_cards": additional_cards,
        }
        invalid_resonances = (
            {"card_ids": [501], "critical_bonus": 17},
            {"card_ids": [501, 501], "critical_bonus": 17},
            {"card_ids": [501, 502, 503, 504, 505, 506], "critical_bonus": 17},
            {"card_ids": [501, 999], "critical_bonus": 17},
            {"card_ids": [501, True], "critical_bonus": 17},
            {"card_ids": [501, 502], "critical_bonus": 0},
            {"card_ids": [501, 502], "critical_bonus": -1},
            {"card_ids": [501, 502], "critical_bonus": True},
            {"card_ids": [501, 502], "critical_bonus": 2**31},
        )

        for resonance in invalid_resonances:
            with self.subTest(resonance=resonance), self.assertRaises(ValueError):
                CardFormation.parse(base | {"resonance": resonance})

    def test_rejects_duplicate_guids_materials_and_invalid_slot_rules(self):
        profile = {"role_id": 1, "guid": 10, "card_id": 101, "slots": [1], "rank_material_guid": 20}
        card = {"guid": 30, "card_id": 102, "slots": [2]}
        for extra in (
            None,
            {},
            [card, card],
            [card | {"guid": 10}],
            [card | {"guid": 20}],
            [card | {"slots": [5]}],
            [card | {"slots": [1, 1]}],
            [card | {"card_id": 0}],
        ):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "card|slot"):
                CardFormation.parse(profile | {"additional_cards": extra})
        formation = CardFormation.parse(profile | {"additional_cards": [card]})
        self.assertEqual(formation.rank_material_guid, 20)

    def test_only_explicit_placement_replaces_a_hidden_card_in_that_slot(self):
        initialize(self.database)
        profile = CardFormation.parse({"role_id": 1, "guid": 200, "card_id": 501, "slots": [1, 2]})
        profile.snapshot(self.database)
        query = "SELECT card_guid FROM global_card_formation_slot WHERE character_id = 1 ORDER BY array_idx"
        self.assertEqual(self.database.execute(query).fetchall(), [(100,), (101,)])
        self.assertIsNotNone(profile.snapshot(self.database, change=(0, 200, 0, 1)))
        self.assertIsNotNone(profile.snapshot(self.database, change=(0, 200, 0, 2)))
        self.assertEqual(self.database.execute(query).fetchall(), [(200,), (101,)])

    def test_migration_preserves_both_formations_and_is_repeatable(self):
        initialize(self.database)
        rows = self.database.execute("""
            SELECT character_id, array_idx, card_guid, slot
            FROM global_card_formation_slot ORDER BY character_id, array_idx, slot
        """).fetchall()
        self.assertEqual(rows, [(1, 0, 100, 2), (1, 1, 101, 4), (2, 0, 102, 3)])

        self.database.executemany(
            "INSERT INTO global_card_formation_slot VALUES (?, ?, ?, ?)",
            ((1, 0, 200, 0), (1, 0, 201, 1)),
        )
        initialize(self.database)
        rows = self.database.execute("""
            SELECT character_id, array_idx, card_guid, slot
            FROM global_card_formation_slot ORDER BY character_id, array_idx, slot
        """).fetchall()
        self.assertEqual(
            rows,
            [
                (1, 0, 200, 0),
                (1, 0, 201, 1),
                (1, 0, 100, 2),
                (1, 1, 101, 4),
                (2, 0, 102, 3),
            ],
        )

    def test_prevents_duplicate_slot_and_card_but_isolates_roles(self):
        initialize(self.database)
        self.database.executemany(
            "INSERT INTO global_card_formation_slot VALUES (?, ?, ?, ?)",
            ((1, 0, 200, 0), (1, 0, 201, 1)),
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self.database.execute("INSERT INTO global_card_formation_slot VALUES (1, 0, 202, 0)")
        with self.assertRaises(sqlite3.IntegrityError):
            self.database.execute("INSERT INTO global_card_formation_slot VALUES (1, 0, 200, 3)")

        self.database.execute("INSERT INTO global_card_formation_slot VALUES (2, 0, 200, 0)")
        rows = self.database.execute("""
            SELECT character_id, array_idx, card_guid, slot
            FROM global_card_formation_slot WHERE card_guid = 200
            ORDER BY character_id, array_idx
        """).fetchall()
        self.assertEqual(rows, [(1, 0, 200, 0), (2, 0, 200, 0)])


if __name__ == "__main__":
    unittest.main()
