"""Exercise authored copy stations, failures, retries and final hand-ins over TCP."""

import os
from pathlib import Path

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_gesture_trials_tcp import connect, walk
from test_mission_movement_route import assign, prepare_source

from pwm.config.base import read_profile_document
from pwm.db import missions
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_COMMIT,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE_REQUEST,
    parse_mission,
)

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-ordered-copy-trials.toml"
CASES = (
    (2424, 2423, 314, 39, 4),
    (2852, 2851, 345, 1, 4),
    (2875, 2871, 362, 1, 4),
    (3299, 3298, 356, 99, 4),
    (4258, 4257, 462, 200, 3),
    (4578, 4577, 575, 59, 3),
)


@pytest.mark.parametrize(("key", "prior", "room", "level", "steps"), CASES)
def test_ordered_copy_profiles_require_each_station(key, prior, room, level, steps):
    """Match the native admissions and require a physical interaction at each separate station."""
    pack = read_profile_document(PACK)
    row = next(item for item in pack["missions"] if item["mission_id"] == key)
    mission = parse_mission({name: value for name, value in row.items() if not name.startswith("native_")}, None)
    assert mission.prerequisite_id == prior
    assert (mission.copy_scene.scene_class, mission.copy_scene.min_level, len(mission.copy_scene.events)) == (
        room,
        level,
        steps,
    )
    assert mission.copy_scene.time_limit_seconds > 0
    assert {event.interaction.position for event in mission.copy_scene.events} == {
        tuple(actor["position"]) for actor in pack["actors"] if actor["scene_class"] == room
    }


@pytest.fixture(scope="module")
def ordered_profile():
    """Load the selected mounted profile once with isolated test accounts."""
    selected = os.environ.get("PWM_ORDERED_TRIAL_PROFILE")
    if selected is None:
        pytest.skip("composed ordered copy trial profile was not selected")
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


def create(case, web, game, name):
    """Create one real character through the TCP profile's normal entry point."""
    with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, 10003)
        role = case.create(client, name, profession=1)
        case.assignment(client, role, game.start_scenes.get(1, game.scene).class_id)
        return role


def stage(web, role, key):
    """Read the recorded state without affecting the objective."""
    with web.transaction() as connection:
        return missions.mission_stage(connection, role, key)


def interaction(client, key):
    """Send the native request for the station or current local interaction."""
    client.send(MISSION_STATE_REQUEST, integer(1, key) + integer(2, 0) + integer(3, 2))


@pytest.mark.parametrize(("key", "prior", "room", "level", "steps"), CASES)
def test_mounted_ordered_copy_tcp(tmp_path, ordered_profile, key, prior, room, level, steps):
    """Require all stationed actions and pay once after returning to the judge."""
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    with serve_profile(ordered_profile, tmp_path / "ordered.sqlite3", fixture.ACCOUNTS, clock=clock) as (web, game):
        mission = game.missions[key]
        source = mission.scene_class
        role = create(case, web, game, f"CopyTrial{key}")
        prepare_source(game, web, role, mission, level)
        with connect(case, game, web, role, source) as client:
            client.send(MISSION_ACCEPT, integer(1, key))
            assert case.reply(client, 10482)[2] == 1
            assign(case, client, role, room, instance=role)
            assert stage(web, role, key) == missions.ACCEPTED

            final_area = mission.copy_scene.events[-1].interaction
            walk(case, game, client, role, final_area)
            interaction(client, key)
            client.send(MISSION_COMMIT, integer(1, key))
            case.barrier(client)
            assert stage(web, role, key) == missions.ACCEPTED
            if key == 3299:
                clock.value += mission.copy_scene.time_limit_seconds + 1
                interaction(client, key)
                case.barrier(client)
                assert stage(web, role, key) == missions.ACCEPTED
                client.send(LEAVE_COPY_SCENE)
                assign(case, client, role, source)
                assert stage(web, role, key) == missions.ACCEPTED
                client.send(MISSION_SPECIAL_OPERATE, integer(1, key))
                assign(case, client, role, room, instance=role)

            for index, event in enumerate(mission.copy_scene.events, 1):
                walk(case, game, client, role, event.interaction)
                interaction(client, key)
                if index == steps:
                    assign(case, client, role, source)
                else:
                    case.barrier(client)
                    assert stage(web, role, key) == missions.ACCEPTED
            assert stage(web, role, key) == missions.COMPLETED
            if mission.turn_in_npc.area != mission.npc.area:
                walk(case, game, client, role, mission.turn_in_npc.area)
            client.send(MISSION_COMMIT, integer(1, key))
            assert case.reply(client, 12550) == {1: key, 2: 1}
            client.send(MISSION_COMMIT, integer(1, key))
            case.barrier(client)
            assert stage(web, role, key) == missions.TURNED_IN
