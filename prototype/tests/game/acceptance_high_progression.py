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


def run_circuit(tmp_path, source, start, route, completed):
    """Train an earned role along the supplied public links and reconnect."""
    profile = load_profile()
    source = Path(source).resolve(strict=True)
    database = tmp_path / "high-levels.sqlite3"
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(database)) as dst,
    ):
        src.backup(dst)

    clock = Clock(datetime(2026, 12, 26, 8, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.role()["level"] == start
            assert career.stage(1952) == missions.TURNED_IN
            assert game.earned_cultivation_level(ROLE_ID) == 21
            for scene, checkpoints in route:
                career.transfer(scene)
                for level in checkpoints:
                    career.train(level)
                    assert career.role()["level"] == level
            assert career.role()["level"] == completed
            ending = career.role(), career.holdings()

        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert (career.role(), career.holdings()) == ending
            assert game.earned_cultivation_level(ROLE_ID) == 21
            print(json.dumps({"restarted": True, "level": completed, "earned_xp": career.holdings()[0]}), flush=True)


def test_earned_high_progression_tcp(tmp_path):
    """Train in both later public maps and end at level 80."""
    route = ((6, (49, 50, 55)), (34, (59, 60, 65, 69, 70, 75, 79, 80)))
    run_circuit(tmp_path, os.environ["PWM_LEVEL_FORTY_FIVE_DB"], 45, route, 80)


def test_earned_veteran_progression_tcp(tmp_path):
    """Continue the same role across the veteran bands and past level 119."""
    route = (
        (6, ()),
        (11, ()),
        (38, (85, 90, 95, 100)),
        (11, ()),
        (91, (105, 110, 115, 119, 120)),
    )
    run_circuit(tmp_path, os.environ["PWM_LEVEL_EIGHTY_DB"], 80, route, 120)
