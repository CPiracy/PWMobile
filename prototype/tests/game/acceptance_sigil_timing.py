"""Play the sigil hunt, activation and the exact local countdown over TCP."""

import json
import os
from datetime import datetime, timezone
from unittest.mock import patch

from acceptance_ascension import copy_progress
from acceptance_late_progression import ACCOUNTS, Clock, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from acceptance_veteran_reports import inventory

from pwm.db import missions
from pwm.game.global_world_time import calendar, next_world_reset


def test_sigil_activation_and_countdown_tcp(tmp_path):
    """Use earned items and levels, refuse early settlement, then resume after restart."""
    profile = load_profile()
    database = tmp_path / "sigil.sqlite3"
    copy_progress(os.environ["PWM_EARNED_SILVER_SEVENTY_FIVE_DB"], database)
    clock = Clock(datetime(2026, 12, 30, 20, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        calendar(profile[0].model.game),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.role()["level"] == 75
            activation, wait = game.missions[5122], game.missions[5124]
            travel(career, activation.scene_class)
            career.walk(activation.npc.area)
            career.accept(5122, False)
            travel(career, 34)
            career.train(79)
            assert career.role()["level"] >= 79
            travel(career, activation.scene_class)
            for key in (5086, 5100, 5112, 5114, 5117, 5120):
                if career.stage(key) != missions.TURNED_IN:
                    career.finish(key)
            career.walk(activation.npc.area)
            career.accept(5122, False)
            career.accept(5124, False)
            opening = inventory(career)
            career.finish(5121)
            after_pickup = inventory(career)
            assert after_pickup[723] == opening[723] + 1
            assert after_pickup[36173] == opening[36173] + 1
            career.walk(activation.npc.area)
            career.accept(5122)
            before = career.holdings()
            career.commit(5122)
            career.commit(5122, False)
            assert career.stage(5122) == missions.TURNED_IN
            assert inventory(career)[36173] == opening[36173]
            assert tuple(after - value for value, after in zip(before, career.holdings(), strict=True)) == (
                323460,
                1003,
                0,
            )
            career.walk(wait.npc.area)
            accepted = clock.value
            career.accept(5124)
            career.commit(5124, False)
            before = career.holdings()
            due = accepted + wait.countdown_seconds
            assert due == accepted + 86399
            clock.value = next_world_reset(accepted)
            assert clock.value < due
            career.commit(5124, False)
            assert career.stage(5124) == missions.ACCEPTED
            assert career.holdings() == before
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.stage(5122) == missions.TURNED_IN
            assert career.stage(5124) == missions.ACCEPTED
            clock.value = due - 1
            career.commit(5124, False)
            assert career.holdings() == before
            clock.value = due
            career.commit(5124)
            career.commit(5124, False)
            assert career.stage(5124) == missions.TURNED_IN
            assert tuple(after - value for value, after in zip(before, career.holdings(), strict=True)) == (
                200000,
                0,
                0,
            )
            print(
                json.dumps(
                    {"sigil": 36173, "wait": 5124, "seconds": due - accepted, "role_level": career.role()["level"]}
                ),
                flush=True,
            )
