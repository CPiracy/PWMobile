"""Play the mounted solo hunt and trial sequence into the next game day."""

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


def finish_hunt(career, key):
    """Defeat the three real distinct opponents and finish the authorised hunt."""
    game = career.game
    quest = game.missions[key]
    career.walk(quest.npc.area)
    career.accept(key)
    career.commit(key, False)
    targets = [
        (actor, target)
        for actor in career.scene().npcs
        if (target := game.combat_targets.get((quest.scene_class, actor.server_id))) is not None
        and target.requires_mission == key
    ]
    assert len(targets) == quest.loot.count == 3
    for actor, target in targets:
        career.victory(actor, actor.server_id, target.hp)
    assert career.stage(key) == missions.COMPLETED
    career.walk(quest.turn_in_npc.area)
    before = career.holdings()
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    assert tuple(after - value for value, after in zip(before, career.holdings(), strict=True)) == (323460, 1003, 0)
    print(json.dumps({"hunt": key, "opponents": [actor.server_id for actor, _ in targets]}), flush=True)


def test_solo_mirror_next_world_day_tcp(tmp_path):
    """Complete the actual hunt and timed report with a cold restart at the boundary."""
    profile = load_profile()
    database = tmp_path / "mirror.sqlite3"
    copy_progress(os.environ["PWM_EARNED_SILVER_SEVENTY_FIVE_DB"], database)
    clock = Clock(datetime(2026, 12, 30, 20, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        calendar(profile[0].model.game),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.role()["level"] == 75
            assert 5103 not in game.missions
            hunt, wait = game.missions[5104], game.missions[5108]
            travel(career, hunt.scene_class)
            if career.stage(5102) != missions.TURNED_IN:
                career.finish(5102)
            career.walk(hunt.npc.area)
            career.accept(5104, False)
            career.accept(5108, False)
            travel(career, 34)
            career.train(80)
            assert career.role()["level"] >= 80
            travel(career, hunt.scene_class)
            finish_hunt(career, 5104)
            career.accept(5108, False)
            career.accept(5106, False)
            professions = {job for job, _ in game.creation_models}
            for key, opponents in ((5105, 2), (5106, 3)):
                room = game.missions[key].copy_scene
                assert len(room.defeat_targets) == opponents
                assert set(room.professions) == professions
                assert career.stage(key) is None
                career.finish(key)
            assert career.stage(5108) == missions.ACCEPTED
            career.walk(wait.turn_in_npc.area)
            career.accept(5108, False)
            career.commit(5108, False)
            due = next_world_reset(clock.value)
            before = career.holdings()
            item_count = inventory(career)[36000]
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.stage(5108) == missions.ACCEPTED
            clock.value = due - 1
            career.commit(5108, False)
            assert career.holdings() == before
            clock.value = due
            career.commit(5108)
            career.commit(5108, False)
            assert career.stage(5108) == missions.TURNED_IN
            assert inventory(career)[36000] == item_count + 1
            assert tuple(after - value for value, after in zip(before, career.holdings(), strict=True)) == (
                323460,
                60000,
                0,
            )
            print(json.dumps({"wait": 5108, "world_reset": due, "role_level": career.role()["level"]}), flush=True)
