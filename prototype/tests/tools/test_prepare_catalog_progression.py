import unittest

from prepare_catalog_progression import catalog_progression

from pwm.game.global_game import AutomaticProgression


class CatalogProgressionTest(unittest.TestCase):
    def setUp(self):
        self.rows = {level: {"m_ExpNeed": level * 100} for level in range(1, 800)}
        self.rows[1]["m_ExpNeed"] = 41
        self.rows[2]["m_ExpNeed"] = 105
        self.policy = {
            "profession": 9,
            "server_level": 799,
            "max_auto_level": 755,
            "default_stat_increases": {"max_hp": 2, "max_mp": 1, "strength": 1},
        }

    def test_builds_every_transition_and_keeps_known_early_stat_increases(self):
        """Use raw APK thresholds and the known Blade Soul stat increases."""
        profile = catalog_progression(self.rows, self.policy)
        parsed = AutomaticProgression.parse(profile["automatic"])
        self.assertEqual((parsed.max_auto_level, parsed.server_level), (755, 799))
        self.assertEqual(set(parsed.rules), {9})
        rules = parsed.rules[9]
        self.assertEqual(list(rules), list(range(1, 755)))
        self.assertEqual(rules[1], (41, {"max_hp": 42, "max_mp": 27}))
        self.assertEqual(rules[2], (105, {"max_hp": 43, "max_mp": 28}))
        self.assertEqual(rules[754], (75400, {"max_hp": 2, "max_mp": 1, "strength": 1}))

    def test_clamps_only_experience_thresholds_with_the_optional_ceiling(self):
        """Keep thresholds below the ceiling and preserve authored stat deltas."""
        self.rows[4]["m_ExpNeed"] = 5
        plain = catalog_progression(self.rows, self.policy)["automatic"]["levels"]
        paced = catalog_progression(self.rows, self.policy | {"max_xp_per_level": 7})["automatic"]["levels"]
        self.assertEqual([paced[k]["exp_required"] for k in ("1", "4", "754")], [7, 5, 7])
        self.assertEqual(
            [row["stat_increases_by_profession"] for row in paced.values()],
            [row["stat_increases_by_profession"] for row in plain.values()],
        )

    def test_requires_contiguous_apk_rows_and_valid_policy(self):
        """Reject missing thresholds and invalid policy before a profile is written."""
        for overrides in (
            {"server_level": 800},
            {"max_auto_level": 800},
            {"profession": False},
            {"default_stat_increases": {"invalid_stat": 1}},
            {"max_xp_per_level": 0},
            {"max_xp_per_level": None},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                catalog_progression(self.rows, self.policy | overrides)
        for row in ({}, {"m_ExpNeed": 0}, {"m_ExpNeed": 10.5}):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "LevelUp.*754"):
                catalog_progression(self.rows | {754: row}, self.policy)
