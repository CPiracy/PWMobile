"""Exercise native festival interactions independently of the live mission IDs."""

from dataclasses import replace
from functools import partial

import pytest
import test_global_game as fixture
from test_daily_mission_attempts import DAY, INSPECT, lesson_profiles, select
from test_guild_commissions import send
from test_personal_copy_trials import START, fields

from pwm.db import missions
from pwm.game.global_game import GlobalGameServer, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE,
)
from pwm.game.global_world_time import DAY_SECONDS
from pwm.protocol.catalog import command_type

LAUNCH, WATCH, SHOW = 12726, 12339, 11910
SITE = 9251


def festival_scene(kind, position=START):
    """Offer one local show at an actual scene marker.

    Args:
        kind: Active launch or passive observation.
        position: Physical contact location.

    Returns:
        Public scene and a standalone daily quest.
    """
    scene, _, quest, _ = lesson_profiles("inspect")
    marker = SceneNpc(910, SITE, position, 1, 1)
    scene = replace(scene, npcs=(*scene.npcs, marker))
    quest["action"] = {"fireworks": {"kind": kind, "npc_data_id": SITE, "radius": 0.6, "effects": [5, 6]}}
    return scene, quest


def effects(packets):
    """Extract native launch replies for one operation.

    Args:
        packets: Responses drained up to a heartbeat.

    Returns:
        Decoded native fireworks payloads.
    """
    return [command_type(SHOW).FromString(body) for key, body in packets if key == SHOW]


def test_accepted_launch_pays_once(tmp_path):
    """Verify the active launch request and receipt across two daily attempts."""
    check_daily_fireworks(tmp_path, "launch")


def test_accepted_watch_pays_once(tmp_path):
    """Verify the viewing request and receipt across two daily attempts."""
    check_daily_fireworks(tmp_path, "watch")


def check_daily_fireworks(tmp_path, kind):
    """Verify separation of play, preview and ordinary completion across a world day.

    Args:
        tmp_path: Isolated save for this action.
        kind: The assigned action whose own request must trigger the effect.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "fireworks.sqlite3"
    scene, quest = festival_scene(kind)
    key = quest["mission_id"]
    active = (LAUNCH, ((1, 1), (2, 5))) if kind == "launch" else (WATCH, ())
    with case.serve(
        scene,
        quest=quest,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    ) as (web, game):
        now = DAY
        web.clock = lambda: now
        role = game.create_role("local", "Festive", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with select(case, web, game, role) as client:
            assert not effects(send(case, client, *active))
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT)[0][2] == 1
            invalid = [
                (INSPECT, ((1, key), (2, 0), (3, 2))),
                (LAUNCH, ((1, 2), (2, 5))),
                (LAUNCH, ((1, 1), (2, 1000))),
                (LAUNCH, ((1, 1), (2, 5), (2, 5))),
                (WATCH, ((1, 1),)),
                (WATCH, ()) if kind == "launch" else (LAUNCH, ((1, 1), (2, 5))),
            ]
            for bad in invalid:
                assert not effects(send(case, client, *bad))
            preview = effects(send(case, client, LAUNCH, ((1, 0),)))
            assert [packet.f1 for packet in preview] == ([0] if kind == "launch" else [])
            with web.transaction() as db:
                assert missions.mission_stage(db, role, key) == missions.ACCEPTED
            result = send(case, client, *active)
            (shown,) = effects(result)
            assert (shown.f1, shown.f2) == (1, 5)
            assert (shown.f4, shown.f5, shown.f6) == pytest.approx(START)
            assert fields(result, MISSION_STATE) == [{1: key, 2: 0, 3: missions.COMPLETED}]
            assert not effects(send(case, client, *active))
            assert fields(send(case, client, MISSION_COMMIT, ((1, key),)), MISSION_COMMIT_RESULT)[0][2] == 1
            assert fields(send(case, client, MISSION_COMMIT, ((1, key),)), MISSION_COMMIT_RESULT)[0][2] == 0
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT)[0][2] == 0
            now += DAY_SECONDS
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT)[0][2] == 1
            assert effects(send(case, client, *active))


@pytest.mark.parametrize("kind", ["launch", "watch"])
def test_fireworks_require_saved_position_at_the_correct_site(tmp_path, kind):
    """Keep the assignment active when an actor is visible but out of reach."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "far-festival.sqlite3"
    scene, quest = festival_scene(kind, (START[0] + 1.0, *START[1:]))
    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        web.clock = lambda: DAY
        role = game.create_role("local", "FarShow", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with select(case, web, game, role) as client:
            key = quest["mission_id"]
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT)[0][2] == 1
            active = (LAUNCH, ((1, 1), (2, 5))) if kind == "launch" else (WATCH, ())
            assert not effects(send(case, client, *active))
            with web.transaction() as db:
                assert missions.mission_stage(db, role, key) == missions.ACCEPTED


@pytest.mark.parametrize("problem", ["duplicate", "absent", "ambiguous", "invalid_effect"])
def test_fireworks_refuse_ambiguous_dispatch_or_missing_actors(tmp_path, problem):
    """Reject unplayable catalog selections before clients connect."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "invalid-festival.sqlite3"
    scene, quest = festival_scene("watch")
    quests = [quest]
    if problem == "duplicate":
        quests.append(quest | {"mission_id": quest["mission_id"] + 1})
    elif problem == "absent":
        scene = replace(scene, npcs=scene.npcs[:-1])
    elif problem == "ambiguous":
        scene = replace(scene, npcs=(*scene.npcs, replace(scene.npcs[-1], server_id=911)))
    elif problem == "invalid_effect":
        quest["action"]["fireworks"]["effects"] = [5, 5]
    with pytest.raises(ValueError), case.serve(scene, quest=quests, starting_stats=fixture.LAB_STARTING_STATS):
        pytest.fail("The server accepted ambiguous festival actions")
