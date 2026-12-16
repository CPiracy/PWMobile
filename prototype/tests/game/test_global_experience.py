"""Verify authored experience allocation for solo and party contributors."""

import unittest

from pwm.game.global_experience import shares


class ExperienceSharesTest(unittest.TestCase):
    def test_mixed_solo_and_party_damage_uses_hit_time_groups_and_levels(self):
        awarded = shares(
            100,
            100,
            [(1, 10, 30), (2, 10, 20), (3, None, 50)],
            {1: (10, 20), 2: (10, 40), 4: (10, 20), 3: (None, 30)},
        )

        self.assertEqual(awarded, {3: 50, 1: 13, 2: 25, 4: 13})

    def test_departed_contributor_keeps_denominator_but_loses_its_share(self):
        awarded = shares(100, 100, [(1, 10, 30), (2, 10, 20)], {1: (10, 20), 3: (10, 20)})

        self.assertEqual(awarded, {1: 15, 3: 15})

    def test_group_damage_does_not_follow_contributor_into_new_party(self):
        awarded = shares(100, 100, [(1, 10, 40)], {1: (20, 40), 2: (10, 20)})

        self.assertEqual(awarded, {})

    def test_solo_damage_stays_personal_after_joining_a_party(self):
        self.assertEqual(shares(100, 100, [(1, None, 25)], {1: (10, 50), 2: (10, 20)}), {1: 25})

    def test_damage_below_target_health_scales_pool(self):
        self.assertEqual(shares(101, 100, [(1, None, 50)], {1: (None, 30)}), {1: 51})

    def test_no_contributions_or_no_eligible_contributor_awards_nothing(self):
        self.assertEqual(shares(50, 10, [], {1: (None, 20)}), {})
        self.assertEqual(shares(50, 10, [(1, None, 10)], {}), {})

    def test_low_levels_use_minimum_level_for_group_split(self):
        awarded = shares(7, 1, [(1, 10, 1)], {1: (10, 1), 2: (10, 10), 3: (10, 40)})

        self.assertEqual(awarded, {1: 2, 2: 2, 3: 4})

    def test_independent_half_up_rounding_can_differ_from_full_pool(self):
        awarded = shares(
            5, 6, [(1, None, 2), (2, None, 2), (3, None, 2)], {1: (None, 20), 2: (None, 20), 3: (None, 20)}
        )

        self.assertEqual(awarded, {1: 2, 2: 2, 3: 2})
        self.assertNotEqual(sum(awarded.values()), 5)

    def test_input_order_does_not_change_results(self):
        contributions = [(1, 10, 5), (2, 10, 3), (3, None, 2)]
        members = {1: (10, 25), 2: (10, 35), 3: (None, 20), 4: (10, 20)}

        self.assertEqual(
            shares(37, 10, contributions, members),
            shares(37, 10, reversed(contributions), dict(reversed(list(members.items())))),
        )

    def test_invalid_values_are_rejected(self):
        for args in (
            (True, 1, [], {}),
            (1, 0, [], {}),
            (1, 1, [(0, None, 1)], {}),
            (1, 1, [(1, None, 0)], {}),
            (1, 1, [], {1: (None, 0)}),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                shares(*args)


if __name__ == "__main__":
    unittest.main()
