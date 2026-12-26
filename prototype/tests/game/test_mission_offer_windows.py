"""Verify that seasonal enrollment has clear boundaries independent of settlement."""

from functools import partial

import pytest
import test_global_game as fixture
from test_daily_mission_attempts import DAY, INSPECT, lesson_profiles, select
from test_guild_commissions import send
from test_personal_copy_trials import fields

from pwm.db import missions
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    parse_missions,
)
from pwm.game.global_world_time import DAY_SECONDS


def test_window_gates_new_daily_attempts_but_an_accepted_job_can_finish(tmp_path):
    """Keep admission inclusive at the start and exclusive at the end on a controlled clock."""
    scene, _, quest, _ = lesson_profiles("inspect")
    key = quest["mission_id"]
    quest["offer_window"] = {"starts_at": DAY, "ends_at": DAY + DAY_SECONDS}
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "offers.sqlite3"
    with case.serve(
        scene,
        quest=quest,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    ) as (web, game):
        now = DAY - 1
        web.clock = lambda: now
        role = game.create_role("local", "Seasonal", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with select(case, web, game, role) as client:
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT) == [{2: 0}]
            now = DAY + DAY_SECONDS
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT) == [{2: 0}]
            with web.transaction() as db:
                assert missions.mission_stage(db, role, key) is None
            now = DAY
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT)[0][2] == 1
            now += DAY_SECONDS
            send(case, client, INSPECT, ((1, key), (2, 0), (3, 2)))
            assert fields(send(case, client, MISSION_COMMIT, ((1, key),)), MISSION_COMMIT_RESULT) == [{1: key, 2: 1}]
            now += DAY_SECONDS
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT) == [{2: 0}]
            with web.transaction() as db:
                assert missions.mission_stage(db, role, key) == missions.TURNED_IN


@pytest.mark.parametrize("opening, closing", [(-1, 23), (20, 20), (20, 10), (False, 50)])
def test_invalid_seasonal_window_rejected_before_launch(opening, closing):
    """Reject malformed time ranges instead of silently publishing a permanent offer."""
    _, _, quest, _ = lesson_profiles("inspect")
    quest["offer_window"] = {"starts_at": opening, "ends_at": closing}
    with pytest.raises(ValueError):
        parse_missions([quest])
