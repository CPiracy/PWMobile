"""Run five photo lookouts, Void entry and two combat chains on the mounted profile."""

import os
from pathlib import Path
from unittest.mock import patch

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_bridged_trials_tcp import native_state
from test_g2_activity_routes_tcp import accept, enter
from test_gesture_trials_tcp import connect, walk
from test_mission_movement_route import assign, prepare_source
from test_ordered_copy_trials_tcp import create, stage

from pwm.config.base import read_profile_document
from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_COMMIT, MissionArea

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-void-trials.toml"
PHOTOS = ((4222, 11), (4223, 91), (4224, 4), (4225, 349), (4226, 213))


@pytest.mark.parametrize(
    ("key", "room", "model", "count"), [(4229, 455, 6832, 12), (4230, 455, 6835, 1), (4983, 660, 9256, 8)]
)
def test_void_combat_uses_the_mounted_native_count(key, room, model, count):
    """Check selected hostile models and exact numbers without the mounted asset files."""
    pack = read_profile_document(PACK)
    row = next(item for item in pack["missions"] if item["mission_id"] == key)
    assert row["action"]["loot"]["count"] == row["native_defeat_count"] == count
    ids = {actor["server_id"] for actor in pack["actors"] if (actor["scene_class"], actor["data_id"]) == (room, model)}
    assert (
        len({target["server_id"] for target in pack["combat_targets"] if target["requires_mission"] == key} & ids)
        == count
    )


@pytest.fixture(scope="module")
def mounted_void():
    """Mount the selected paired world and combat files once for isolated tests."""
    selected = os.environ.get("PWM_VOID_TRIAL_PROFILE")
    if selected is None:
        pytest.skip("composed Void trial profile was not selected")
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


def place(web, game, role, scene, point):
    """Provide an isolated role's local itinerary between the distant public maps."""
    public = game.scenes[scene]
    with web.transaction(write=True) as connection:
        assert roles.update_role_position(connection, "local", role, point, public, public.ground_profile)


def unlock(case, client, game, web, role, quest, clock):
    """Use each actual local station to admit the first set of opponents."""
    for stop in quest.area_prerequisite.areas:
        walk(case, game, client, role, stop)
        if stop.seconds:
            native_state(case, client, quest.mission_id)
            assert stage(web, role, quest.mission_id) == missions.ACCEPTED
            native_state(case, client, quest.mission_id, state=missions.ACCEPTED)
            clock.value += stop.seconds
        native_state(case, client, quest.mission_id)
    assert stage(web, role, quest.mission_id) == missions.TURNED_IN
    assert stage(web, role, quest.auto_accept_next) == missions.ACCEPTED


def fight(case, client, game, web, role, scene, key, clock):
    """Defeat each selected opponent with checked attacks in the owned room."""
    rules = {
        server_id: target
        for (scene_id, server_id), target in game.combat_targets.items()
        if scene_id == scene and target.requires_mission == key
    }
    assert rules
    client.send(MISSION_COMMIT, integer(1, key))
    assert case.reply(client, 12550) == {1: key, 2: 0}
    spawned = [actor for actor in game.scenes[scene].npcs if actor.server_id in rules]
    assert len(spawned) == len(rules)
    with patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)):
        for actor in spawned:
            walk(case, game, client, role, MissionArea(actor.position, 0.6))
            for _ in range((rules[actor.server_id].hp + 19) // 20):
                clock.value += 1.1
                client.send(12890, integer(1, 50101) + integer(2, actor.server_id))
                case.barrier(client)
                if stage(web, role, key) == missions.TURNED_IN:
                    assert actor == spawned[-1]
                    return
    assert stage(web, role, key) == missions.TURNED_IN


def test_mounted_photo_itinerary_and_both_void_waves(tmp_path, mounted_void):
    """Complete each public photo proof and defeat both separate private waves over TCP."""
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    with serve_profile(mounted_void, tmp_path / "void.sqlite3", fixture.ACCOUNTS, clock=clock) as (web, game):
        first = game.missions[4222]
        role = create(case, web, game, "VoidLookout")
        prepare_source(game, web, role, first, 239)
        with connect(case, game, web, role, first.scene_class) as client:
            accept(case, client, first.mission_id)
            native_state(case, client, first.mission_id)
            native_state(case, client, 4223)
            assert stage(web, role, 4222) == missions.ACCEPTED
            assert stage(web, role, 4223) is None
        for key, scene in PHOTOS:
            assert game.missions[key].scene_class == scene
            place(web, game, role, scene, game.missions[key].action.position)
            with connect(case, game, web, role, scene) as client:
                native_state(case, client, key)
                assert stage(web, role, key) == missions.TURNED_IN
                assert stage(web, role, key + 1) == missions.ACCEPTED
        with connect(case, game, web, role, 213) as client:
            before = game.missions[4227]
            native_state(case, client, before.mission_id, state=missions.ACCEPTED)
            clock.value += before.interaction_seconds - 1
            native_state(case, client, before.mission_id)
            assert stage(web, role, 4227) == missions.ACCEPTED
            clock.value += 1
            native_state(case, client, before.mission_id)
            assert stage(web, role, 4227) == missions.TURNED_IN
            entry = game.missions[4228]
            enter(case, client, 4228, entry.arrival_scene, role)
            assert stage(web, role, 4229) is None
            unlock(case, client, game, web, role, entry, clock)
            fight(case, client, game, web, role, entry.arrival_scene, 4229, clock)
            assert stage(web, role, 4230) == missions.ACCEPTED
            fight(case, client, game, web, role, entry.arrival_scene, 4230, clock)
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, 213)


def test_mounted_ayan_stations_open_the_eight_enemy_encounter(tmp_path, mounted_void):
    """Reveal each witness, defeat the eight owned opponents and safely return."""
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    with serve_profile(mounted_void, tmp_path / "ayan.sqlite3", fixture.ACCOUNTS, clock=clock) as (web, game):
        entry = game.missions[4982]
        role = create(case, web, game, "AyanWitness")
        prepare_source(game, web, role, entry, 571)
        with connect(case, game, web, role, entry.scene_class) as client:
            accept(case, client, 4982)
            enter(case, client, 4982, entry.arrival_scene, role)
            walk(case, game, client, role, entry.area_prerequisite.areas[-1])
            native_state(case, client, 4982)
            assert stage(web, role, 4983) is None
            unlock(case, client, game, web, role, entry, clock)
            fight(case, client, game, web, role, entry.arrival_scene, 4983, clock)
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, entry.scene_class)
