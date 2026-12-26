"""Verify the second training circuit from a previously earned level 45."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from acceptance_late_progression import ACCOUNTS, ROLE_ID, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions


def test_earned_high_progression_tcp(tmp_path):
    """Train in both public maps, reach level 80, and reconnect to the saved role."""
    profile = load_profile()
    source = Path(os.environ["PWM_LEVEL_FORTY_FIVE_DB"]).resolve(strict=True)
    database = tmp_path / "high-levels.sqlite3"
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(database)) as dst,
    ):
        src.backup(dst)

    clock = Clock(datetime(2026, 12, 26, 6, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.role()["level"] == 45
            assert career.stage(1952) == missions.TURNED_IN
            assert game.earned_cultivation_level(ROLE_ID) == 21
            career.transfer(6)
            for level in (49, 50, 55):
                career.train(level)
            career.transfer(34)
            for level in (59, 60, 65, 69, 70, 75, 79, 80):
                career.train(level)
            assert career.role()["level"] == 80
            ending = career.role(), career.holdings()

        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert (career.role(), career.holdings()) == ending
            assert game.earned_cultivation_level(ROLE_ID) == 21
            print(json.dumps({"restarted": True, "level": 80, "earned_xp": career.holdings()[0]}), flush=True)
