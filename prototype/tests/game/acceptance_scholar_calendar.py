"""Replay six consecutive scholar meetings on the mounted profile."""

from unittest.mock import patch

from acceptance_field_chapters import prepare_chapter
from acceptance_late_progression import ACCOUNTS, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions
from pwm.game import global_world_time


def test_scholar_reports_cross_six_distinct_world_days(tmp_path):
    """Start with only the workshop receipt, then earn every calendar reward over TCP."""
    profile = load_profile()
    database = tmp_path / "scholar.sqlite3"
    reports = range(7939, 7945)
    clock = Clock(20_000 * global_world_time.DAY_SECONDS)
    with (
        cache_route_searches(),
        global_world_time.calendar(profile[0].model.game),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
            assert game.missions[7939].prerequisites == (1962,)
            role = prepare_chapter(game, 4, reports, reports)
            with selected(game, clock, role) as career:
                career.walk(game.missions[7939].npc.area)
                start = career.holdings()
                career.accept(7940, False)
                career.accept(7939)
                career.commit(7939, False)
                assert career.holdings() == start
        with (
            serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
            selected(game, clock, role) as career,
        ):
            assert career.stage(7939) == missions.ACCEPTED
            xp, silver, spirit = start
            for index, key in enumerate(reports, 1):
                if index > 1:
                    career.accept(key)
                boundary = global_world_time.next_world_reset(clock.value)
                clock.value = boundary - 1
                career.commit(key, False)
                assert career.stage(key) == missions.ACCEPTED
                assert career.holdings() == (xp, silver, spirit)
                clock.value = boundary
                career.commit(key)
                silver += 2
                career.commit(key, False)
                career.accept(key, False)
                assert career.stage(key) == missions.TURNED_IN
                assert career.holdings() == (xp, silver, spirit)
