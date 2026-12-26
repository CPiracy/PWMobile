import unittest

import pytest
from prepare_catalog_progression import catalog_progression, extend_catalog_progression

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

    def test_shared_policy_covers_all_starting_professions(self):
        """Keep measured deltas for each profession and fill only missing rows."""
        policy = dict(self.policy, max_auto_level=4, professions=list(range(15)))
        del policy["profession"]
        automatic = catalog_progression(self.rows, policy)["automatic"]
        rules = AutomaticProgression.parse(automatic).rules
        self.assertEqual(set(rules), set(range(15)))
        for profession, transitions in rules.items():
            with self.subTest(profession=profession):
                self.assertEqual([xp for xp, _ in transitions.values()], [41, 105, 300])
                self.assertEqual(transitions[3][1], policy["default_stat_increases"])
        self.assertEqual(rules[4][1][1], {"max_hp": 27, "max_mp": 27})
        self.assertEqual(rules[4][2][1], policy["default_stat_increases"])
        self.assertEqual(rules[9][2][1], {"max_hp": 43, "max_mp": 28})
        single = catalog_progression(self.rows, dict(self.policy, profession=0, max_auto_level=4))
        self.assertEqual(AutomaticProgression.parse(single["automatic"]).rules, {0: rules[0]})

    def test_rejects_ambiguous_or_invalid_profession_selection(self):
        """Reject conflicting sources, repeated IDs and nonnumeric selections."""
        policy = self.policy.copy()
        del policy["profession"]
        for selection in ([], [0, 0], [1, False], ["0"], [-1], [2**31], 1, None, [[1]]):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                catalog_progression(self.rows, dict(policy, professions=selection))
        with self.assertRaises(ValueError):
            catalog_progression(self.rows, dict(self.policy, professions=[9]))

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


def test_extend_catalog_preserves_early_rows_and_each_professions_last_stats():
    """Use raw later thresholds while retaining all existing transition settings."""
    first = {"max_hp": 10}
    final = {"0": {"max_hp": 7}, "9": {"max_mp": 3}}
    base = {
        "automatic": {
            "max_auto_level": 3,
            "server_level": 3,
            "show_achievement_level": True,
            "levels": {
                "1": {"exp_required": 50, "stat_increases_by_profession": {"0": first, "9": first}},
                "2": {"exp_required": 100, "stat_increases_by_profession": final},
            },
        }
    }
    rows = {level: {"m_ExpNeed": level * 50} for level in range(1, 7)}

    extended = extend_catalog_progression(base, rows, 5)["automatic"]

    assert extended == {
        **base["automatic"],
        "max_auto_level": 5,
        "server_level": 5,
        "levels": {
            **base["automatic"]["levels"],
            "3": {"exp_required": 150, "stat_increases_by_profession": final},
            "4": {"exp_required": 200, "stat_increases_by_profession": final},
        },
    }
    assert set(base["automatic"]["levels"]) == {"1", "2"}


@pytest.mark.parametrize("conflict", ["changed_cost", "missing_job", "missing_threshold"])
def test_extend_catalog_rejects_a_gap_or_incompatible_previous_curve(conflict):
    """Require every profession to keep its complete mounted experience curve."""
    rows = {level: {"m_ExpNeed": level * 50} for level in range(1, 7)}
    base = catalog_progression(
        rows,
        {"professions": [0, 9], "max_auto_level": 3, "server_level": 3, "default_stat_increases": {"max_hp": 10}},
    )
    if conflict == "changed_cost":
        rows[1]["m_ExpNeed"] += 1
    elif conflict == "missing_job":
        del base["automatic"]["levels"]["2"]["stat_increases_by_profession"]["9"]
    else:
        del rows[4]
    with pytest.raises(ValueError):
        extend_catalog_progression(base, rows, 5)
