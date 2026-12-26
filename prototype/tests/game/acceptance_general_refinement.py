"""Complete the mounted rank-three lesson with an earned starter weapon."""

import json
import os
from datetime import datetime, timezone
from unittest.mock import patch

from acceptance_ascension import copy_progress
from acceptance_late_progression import ACCOUNTS, Clock, fields, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from acceptance_ring_refinement import STONE, WORKSHOP, WORKSHOP_ACTOR, purchase, quantity, supplies
from attach_quest_general_refinement import LESSON, RANK, TRIAL

from pwm.db import missions, refinement
from pwm.game.global_inventory import BACKPACK
from pwm.game.lab_refinement import REFINE_RESULT

BRANCH, CHOICE, WEAPON = 473, 960, 62010


def test_private_trial_opens_general_refinement_tcp(tmp_path):
    """Earn the left trial and upgrade a real +1 starter weapon to +3."""
    current = load_profile()
    database = tmp_path / "refinement.sqlite3"
    copy_progress(os.environ["PWM_RING_START_DB"], database)
    clock = Clock(datetime(2027, 1, 2, 16, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(current, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            lesson = game.missions[LESSON]
            travel(career, WORKSHOP)
            career.walk(lesson.npc.area)
            purchase(career, STONE, 3)
            career.accept(LESSON, False)
            travel(career, 11)
            career.finish(BRANCH)
            career.walk(game.missions[CHOICE].npc.area)
            career.accept(CHOICE)
            career.request(12040, (1, CHOICE), (2, 0), (3, missions.COMPLETED))
            assert career.stage(CHOICE) == missions.TURNED_IN
            assert career.stage(TRIAL) == missions.ACCEPTED
            assert career.stage(972) is None
            career.finish(TRIAL)
            travel(career, WORKSHOP)
            career.walk(lesson.npc.area)
            career.accept(LESSON)
            career.commit(LESSON, False)
            weapon = next(item for item in supplies(career) if item.item_id == WEAPON)
            with game.world.transaction() as connection:
                assert refinement.refinement_levels(connection, career.role_id, WEAPON)[weapon.guid] == 1
            for rank in range(2, RANK + 1):
                stone = next(item for item in supplies(career) if item.item_id == STONE)
                before = quantity(career, STONE)
                packets = career.request(10180, (1, BACKPACK), (2, weapon.guid), (3, stone.guid), (7, WORKSHOP_ACTOR))
                assert fields(packets, REFINE_RESULT) == [{1: 1, 2: rank}]
                assert quantity(career, STONE) == before - 1
                assert career.stage(LESSON) == (missions.COMPLETED if rank == RANK else missions.ACCEPTED)
            stone = next(item for item in supplies(career) if item.item_id == STONE)
            before = quantity(career, STONE)
            exhausted = career.request(10180, (1, BACKPACK), (2, weapon.guid), (3, stone.guid), (7, WORKSHOP_ACTOR))
            assert not fields(exhausted, REFINE_RESULT)
            assert quantity(career, STONE) == before
            before = career.holdings()
            career.commit(LESSON)
            career.commit(LESSON, False)
            assert tuple(after - value for value, after in zip(before, career.holdings(), strict=True)) == (
                lesson.experience,
                lesson.silver,
                lesson.skill_soul,
            )
        with serve_profile(current, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.stage(LESSON) == missions.TURNED_IN
            assert career.stage(TRIAL) == missions.TURNED_IN
            with game.world.transaction() as connection:
                assert refinement.refinement_levels(connection, career.role_id, WEAPON)[weapon.guid] == RANK
            print(json.dumps({"mission": LESSON, "trial": TRIAL, "weapon": WEAPON, "rank": RANK}), flush=True)
