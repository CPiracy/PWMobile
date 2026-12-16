"""Shared world reset boundaries for daily rewards and weekly limits."""

import unittest
from unittest.mock import patch

from pwm.game import global_world_time as world
from pwm.game.global_activeness import parse_activeness
from pwm.game.global_common_limit_shop import monday_utc_start
from pwm.game.global_daily_sign_in import parse_daily_sign_in
from pwm.game.global_exchange import parse_exchange
from pwm.game.global_inventory import BagItem, BagProfile


class WorldResetTest(unittest.TestCase):
    def test_calendar_and_week_change_at_the_same_local_monday(self):
        monday = 4 * 86400
        start = monday - 12 * 3600
        config = {"starts_at": start, "rewards": [{"silver": 1}, {"silver": 2}]}
        calendar = parse_daily_sign_in(dict(config, reset_with_world=True), None)
        fixed = parse_daily_sign_in(config, None)
        for hour, offset, utc_minutes in ((4, 0, 240), (7, -300, 720), (3, 330, -150)):
            with (
                self.subTest(hour=hour, offset=offset),
                patch.multiple(world, DAY_START_HOUR=hour, UTC_OFFSET_MINUTES=offset),
            ):
                boundary = monday + utc_minutes * 60
                self.assertEqual(calendar.day(start - 1), 0)
                self.assertEqual(calendar.day(start), 1)
                self.assertEqual(calendar.day(boundary - 1), 1)
                self.assertEqual(calendar.day(boundary), 2)
                self.assertEqual(calendar.day(boundary + 86400), 3)
                self.assertEqual(monday_utc_start(boundary - 1), monday - 7 * 86400)
                self.assertEqual(monday_utc_start(boundary), monday)
                self.assertEqual(fixed.day(start + 86399), 1)
                self.assertEqual(fixed.day(start + 86400), 2)

    def test_world_calendar_requires_boolean_flag(self):
        for flag in (1, "false", None):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                parse_daily_sign_in({"starts_at": 0, "rewards": [{"silver": 1}], "reset_with_world": flag}, None)

    def test_activity_and_exchange_inherit_world_clock_unless_overridden(self):
        bag = BagProfile(1, {7: BagItem(1, True)})
        activity = {
            "minimum_level": 1,
            "defeat": {"npc_data_id": 1, "activity_id": 1, "points": 1, "limit": 1},
            "reward": {"award_index": 1, "required_points": 1, "item_id": 7, "quantity": 1},
        }
        exchange = {
            "starting_glory_coins": 1,
            "offers": {
                "1": {"item_id": 7, "price": 1, "min_level": 1, "bound": True, "daily_limit": 1, "max_purchase": 1}
            },
        }
        with patch.multiple(world, DAY_START_HOUR=7, UTC_OFFSET_MINUTES=330):
            for parse, profile in ((parse_activeness, activity), (parse_exchange, exchange)):
                with self.subTest(parse=parse.__name__):
                    default = parse(profile, bag)
                    override = parse(dict(profile, day_start_hour_utc=0), bag)
                    self.assertEqual(default.day(5399), -1)
                    self.assertEqual(default.day(5400), 0)
                    self.assertEqual(override.day(5399), 0)
                    with self.assertRaises(ValueError):
                        parse(dict(profile, day_start_hour_utc=None), bag)
