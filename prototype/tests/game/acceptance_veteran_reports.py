"""Verify late manual and contact-free reports using earned level 80 and 120 saves."""

import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from acceptance_late_progression import ACCOUNTS, ROLE_ID, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions
from pwm.game.global_inventory import load_bag

PARENTS = (468, 688, 786, 801, 806, 1859, 2108, 2119, 2134, 2135, 2202, 2232, 2239, 2288, 2291, 2351)
MANUAL = (1947, 1948, 1949, 1950, 1951, 242)
PERSONAL = (1872, 1873, 1874, 1875, 1876, 1877, 1878)


@pytest.fixture(scope="module")
def profile():
    """Resolve the same complete world for both independently earned saves."""
    return load_profile()


def inventory(career):
    """Read item totals after a packet barrier rather than assuming a slot layout."""
    items = Counter()
    with career.game.world.transaction() as connection:
        for stack in load_bag(connection, ROLE_ID).values():
            items[stack.item_id] += stack.quantity
    return items


def start_reports(career):
    """Walk the existing dialogue chapter up to its last report."""
    if career.scene().class_id == 34:
        career.transfer(6)
    career.transfer(11)
    for key in PARENTS:
        if career.stage(key) != missions.TURNED_IN:
            career.finish(key)


def settle_series(career):
    """Settle six ordinary claims and seven queued claims using their regular commands."""
    opening = inventory(career)
    expected = Counter()
    for key in MANUAL:
        career.finish(key)
        expected.update(dict(career.game.missions[key].items))
    for key in PERSONAL:
        quest = career.game.missions[key]
        assert career.stage(key) == missions.COMPLETED
        career.accept(key, False)
        before = career.holdings()
        career.commit(key)
        career.commit(key, False)
        assert tuple(after - previous for previous, after in zip(before, career.holdings(), strict=True)) == (
            quest.experience,
            quest.silver,
            quest.skill_soul,
        )
        expected.update(dict(quest.items))
        assert career.stage(key) == missions.TURNED_IN
        print(
            json.dumps({"personal_level_report": key, "level": quest.reach_level, "items": list(quest.items)}),
            flush=True,
        )
    assert inventory(career) - opening == expected


@pytest.mark.parametrize("level", [80, 120])
def test_veteran_reports_from_earned_checkpoints(profile, tmp_path, level):
    """Exercise predecessor and level denials, individual grants, and saved settlement."""
    start = "PWM_LEVEL_EIGHTY_DB" if level == 80 else "PWM_LEVEL_HUNDRED_TWENTY_DB"
    source = Path(os.environ[start]).resolve(strict=True)
    database = tmp_path / "veteran-reports.sqlite3"
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(database)) as dst,
    ):
        src.backup(dst)
    clock = Clock(datetime(2026, 12, 26, 18, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.role()["level"] == level
            start_reports(career)
            if level == 80:
                career.finish(1947)
                career.walk(career.game.missions[1948].npc.area)
                career.accept(1948)
                career.commit(1948, False)
                career.accept(1949, False)
                career.accept(1872, False)
            else:
                settle_series(career)
            ending = career.role(), career.holdings(), inventory(career)
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert (career.role(), career.holdings(), inventory(career)) == ending
            assert career.stage(1947) == missions.TURNED_IN
            if level == 80:
                assert career.stage(1948) == missions.ACCEPTED
                assert career.stage(1872) is None
            else:
                assert all(career.stage(key) == missions.TURNED_IN for key in MANUAL + PERSONAL)
