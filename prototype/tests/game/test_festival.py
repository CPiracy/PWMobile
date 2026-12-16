"""Validate seasonal recipes independently of any specific holiday."""

import unittest

from pwm.game.global_inventory import parse_bag


class FestivalTest(unittest.TestCase):
    def setUp(self):
        self.bag = {"slots": 4, "items": {str(i): {"max_stack": 10, "bound": True} for i in (1, 2, 3)}}
        self.run = {
            "run_id": 41,
            "starts_at": 0,
            "ends_at": 123,
            "offers": {"2": {"materials": {"1": 4}}, "3": {"materials": {"1": 2}, "limit": 1}},
        }

    def test_limit_is_per_reward_and_can_override_the_default(self):
        for config, default in ((self.run, 10), (dict(self.run, limit=7), 7)):
            with self.subTest(default=default):
                festival = parse_bag(dict(self.bag, festival=config)).festival
                self.assertEqual(festival.offers, {2: (default, {1: 4}), 3: (1, {1: 2})})

    def test_invalid_festival_does_not_open(self):
        for change in (
            {"starts_at": 123},
            {"run_id": True},
            {"limit": 0},
            {"offers": {}},
            {"offers": {"9": {"materials": {"1": 1}}}},
            {"offers": {"2": {"limit": False, "materials": {"1": 1}}}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_bag(dict(self.bag, festival=self.run | change))
        for cost in ({}, {"1": True}, {"1": -1}, {"1": 0}, {"01": 1}, {"9": 1}, {"2": 1}):
            run = dict(self.run, offers={"2": {"materials": cost}})
            with self.subTest(cost=cost), self.assertRaises(ValueError):
                parse_bag(dict(self.bag, festival=run))
