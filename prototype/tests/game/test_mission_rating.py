"""Exercise battle-rating gains against actual equipment and durable acceptance."""

from functools import partial

import pytest
import test_global_game as fixture
from test_daily_mission_attempts import lesson_profiles, select
from test_global_artifacts import FIRST, PACK_CONFIG, PROFILE, SECOND
from test_guild_commissions import send
from test_personal_copy_trials import fields

from pwm.db import missions
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE,
    parse_missions,
)


def rating_profile():
    """Create a one-time lesson requiring a gain of four points.

    Returns:
        The lesson's map, objective and real artifact rating sources.
    """
    scene, _, quest, _ = lesson_profiles("inspect")
    quest.update(repeat_daily=False, can_abandon=False, action={"increase_rating": 4})
    artifacts = {
        str(key): PROFILE["artifacts"][str(key)] | {"minimum_level": 1, "equipped_rating": rating}
        for key, rating in ((FIRST, 12), (SECOND, 16))
    }
    return scene, quest, {"artifacts": artifacts, "capacity": 4}


@pytest.mark.parametrize("gain", (True, 0, -1, 2**31, "1"))
def test_invalid_rating_gains(gain):
    """Reject increments that cannot be represented as positive rating deltas.

    Args:
        gain: Untrusted authored target.
    """
    _, quest, _ = rating_profile()
    with pytest.raises(ValueError):
        parse_missions(quest | {"action": {"increase_rating": gain}})


def test_automatic_assignment_cannot_bypass_rating_snapshot():
    """Reject an automatic follow-up that has no confirmed rating at acceptance."""
    _, quest, _ = rating_profile()
    previous = quest["mission_id"] - 1
    entry = quest | {"mission_id": previous, "action": {"speak": True}, "auto_accept_next": quest["mission_id"]}
    with pytest.raises(ValueError, match="automatic"):
        parse_missions([entry, quest | {"prerequisite_id": previous}])


def test_no_snapshot_or_overflow_creates_no_progress(tmp_path):
    """Keep the original threshold on retries and ignore other roles and missions.

    Args:
        tmp_path: Isolated save for the lesson.
    """
    scene, quest, artifacts = rating_profile()
    key = quest["mission_id"]
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "snapshot.sqlite"
    with case.serve(scene, quest=quest, game_factory=partial(GlobalGameServer, artifacts=artifacts)) as (web, game):
        role = game.create_role("local", "FirstBR", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        lesson = game.missions[key]
        with web.transaction(write=True) as db:
            for initial in (None, True, -1, 2**31 - 4):
                assert not lesson.accept(db, role, rating=initial)
            assert missions.mission_stage(db, role, key) is None
            assert lesson.accept(db, role, rating=20)
            assert not lesson.accept(db, role, rating=1)
            assert not missions.complete_rating_gains(db, role, [key], 23)
            assert not missions.complete_rating_gains(db, role + 1, [key], 24)
            assert not missions.complete_rating_gains(db, role, [key + 1], 24)
            assert missions.complete_rating_gains(db, role, [key], 24) == (key,)
            assert not missions.complete_rating_gains(db, role, [key], 25)


def test_missing_rating_source(tmp_path):
    """Fail startup if the objective cannot observe a server rating.

    Args:
        tmp_path: Isolated save for the lesson.
    """
    scene, quest, _ = rating_profile()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "empty.sqlite"
    with pytest.raises(ValueError, match="rating source"), case.serve(scene, quest=quest):
        pytest.fail("A world without a source cannot teach a rating lesson")


def test_equipment_rating_starts_at_acceptance_and_survives_restart(tmp_path):
    """Require a real relative gain, preserve it until claim and never pay twice.

    Args:
        tmp_path: Save shared across two server instances.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "rating.sqlite"
    case.read_scene = partial(case.read_scene, config=PACK_CONFIG)
    scene, quest, artifacts = rating_profile()
    serve = partial(
        case.serve,
        scene,
        quest=quest,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, artifacts=artifacts, scene_players=True),
    )
    key = quest["mission_id"]
    request = ((1, key),)
    with serve() as (web, game):
        role = game.create_role("local", "LearnBR", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        assert game.prepare_artifact("local", role, 0, FIRST)
        assert game.prepare_artifact("local", role, 1, SECOND)
        with select(case, web, game, role) as client:
            send(case, client, 12688, ((1, 0),))
            assert game.artifact_rating(role) == 12
            assert fields(send(case, client, MISSION_ACCEPT, request), MISSION_ACCEPT_RESULT)[0][2] == 1
            assert not fields(send(case, client, 12688, ((1, 0),)), MISSION_STATE)
            assert fields(send(case, client, MISSION_COMMIT, request), MISSION_COMMIT_RESULT)[0][2] == 0
    with serve() as (web, game), select(case, web, game, role) as client:
        with web.transaction() as db:
            assert missions.mission_stage(db, role, key) == missions.ACCEPTED
        assert fields(send(case, client, MISSION_ACCEPT, request), MISSION_ACCEPT_RESULT)[0][2] == 0
        result = send(case, client, 12688, ((1, 1),))
        assert game.artifact_rating(role) == 16
        assert fields(result, MISSION_STATE) == [{1: key, 2: 0, 3: missions.COMPLETED}]
        assert not fields(send(case, client, 12688, ((1, 0),)), MISSION_STATE)
        assert fields(send(case, client, MISSION_COMMIT, request), MISSION_COMMIT_RESULT)[0][2] == 1
        assert fields(send(case, client, MISSION_COMMIT, request), MISSION_COMMIT_RESULT)[0][2] == 0
