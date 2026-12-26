"""Run native client bridge actions and seven dependent server trials."""

import os
from pathlib import Path

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_g2_activity_routes_tcp import accept, move, report
from test_gesture_trials_tcp import connect, walk
from test_mission_movement_route import assign, perform_jump, prepare_source
from test_ordered_copy_trials_tcp import create, interaction, stage

from pwm.config.base import read_profile_document
from pwm.db import missions, roles
from pwm.game.global_game import CHANGE_SCENE_FEITIAN, LEAVE_COPY_SCENE, SEND_WORLD_CHAT, WORLD_CHAT_CHANNEL
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST
from pwm.protocol.catalog import command_type

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-bridged-trials.toml"
CHAINS = [
    ((2490,), 2491, 119),
    ((2824, 2825), 2830, 1),
    ((2837, 2838), 2839, 1),
    ((2957, 2958), 2959, 59),
    ((2965,), 2966, 59),
    ((4585, 4586), 4587, 59),
    ((4621,), 4622, 411),
]


@pytest.mark.parametrize(("keys", "trial", "level"), CHAINS)
def test_bridge_pack_retains_the_native_chain(keys, trial, level):
    """Keep distinct local evidence and the exact native dependent mission."""
    pack = read_profile_document(PACK)
    rows = {row["mission_id"]: row for row in pack["missions"]}
    assert rows[trial]["prerequisite_id"] == keys[-1]
    assert all(rows[key]["client_bridge"] for key in keys)
    for previous, following in zip(keys, keys[1:]):
        assert rows[following]["prerequisite_id"] == previous
    limits = rows[trial].get("access", rows[trial]["action"].get("copy_scene", {}))
    assert limits.get("min_level", 1) in (1, level)


@pytest.fixture(scope="module")
def bridged():
    """Mount the selected world and support layers once per test run."""
    selected = os.environ.get("PWM_BRIDGED_TRIAL_PROFILE")
    if selected is None:
        pytest.skip("composed client bridges were not selected")
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


def native_state(case, client, mission, *, target=0, state=missions.COMPLETED):
    """Submit one explicit native target-state transition and await its processing."""
    client.send(MISSION_STATE_REQUEST, integer(1, mission) + integer(2, target) + integer(3, state))
    case.barrier(client)


def local_action(case, client, game, web, role, quest, clock):
    """Perform the required proof without allowing an early acknowledgement or wrong answer."""
    key = quest.mission_id
    walk(case, game, client, role, quest.action)
    if quest.interaction_seconds:
        native_state(case, client, key)
        assert stage(web, role, key) == missions.ACCEPTED
        native_state(case, client, key, state=missions.ACCEPTED)
        clock.value += quest.interaction_seconds
        native_state(case, client, key)
    elif quest.quiz_answer is not None:
        native_state(case, client, key, target=1 - quest.quiz_answer)
        assert stage(web, role, key) == missions.ACCEPTED
        native_state(case, client, key, target=quest.quiz_answer)
    else:
        assert quest.world_chat
        native_state(case, client, key)
        assert stage(web, role, key) == missions.ACCEPTED
        payload = command_type(SEND_WORLD_CHAT)(f1="Seeking help at the shrine", f2=WORLD_CHAT_CHANNEL)
        client.send(SEND_WORLD_CHAT, payload.SerializeToString())
        case.barrier(client)
    assert stage(web, role, key) == missions.TURNED_IN


def select_jump(case, client, role, scene):
    """Select and acknowledge a world shared by the authored jump phases."""
    case.take(client, 10003)
    client.send(11271, integer(1, role))
    case.reply(client, 12354)
    return assign(case, client, role, scene, jump=True)


def play_trial(case, client, game, web, role, quest, clock):
    """Verify all phases of the server objective and settle its legitimate report."""
    key = quest.mission_id
    if quest.movement_checkpoint is not None:
        client.send(MISSION_SPECIAL_OPERATE, integer(1, key))
        serial = assign(case, client, role, quest.arrival_scene, jump=True, instance=role)
        move(case, client, quest.movement_checkpoint.landing.position)
        assert stage(web, role, key) == missions.ACCEPTED
        walk(case, game, client, role, quest.movement_checkpoint.departure)
        perform_jump(
            case,
            client,
            quest.movement_checkpoint.departure.position,
            quest.movement_checkpoint.landing.position,
            serial,
        )
        assert stage(web, role, key) == missions.TURNED_IN
        client.send(LEAVE_COPY_SCENE)
        assign(case, client, role, quest.scene_class)
        return
    if quest.copy_scene is not None:
        if not quest.copy_scene.enter_on_accept:
            client.send(MISSION_SPECIAL_OPERATE, integer(1, key))
        assign(case, client, role, quest.copy_scene.scene_class, instance=role)
        interaction(client, key)
        case.barrier(client)
        assert stage(web, role, key) == missions.ACCEPTED
        for index, event in enumerate(quest.copy_scene.events, 1):
            walk(case, game, client, role, event.interaction)
            interaction(client, key)
            if index < len(quest.copy_scene.events):
                case.barrier(client)
            else:
                assign(case, client, role, quest.scene_class)
        if quest.copy_scene.auto_report_events:
            assert stage(web, role, key) == missions.TURNED_IN
            return
    else:
        for stop in quest.observe_sequence:
            walk(case, game, client, role, stop)
            clock.value += stop.seconds + 1
            game.service_actions()
            case.barrier(client)
    assert stage(web, role, key) == missions.COMPLETED
    walk(case, game, client, role, quest.turn_in_npc.area)
    report(case, client, key)


@pytest.mark.parametrize(("keys", "trial", "level"), CHAINS)
def test_mounted_client_bridges_and_dependent_trials(tmp_path, bridged, keys, trial, level):
    """Settle visible bridge proofs before the actual dependent server challenge."""
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    with serve_profile(bridged, tmp_path / "bridged.sqlite3", fixture.ACCOUNTS, clock=clock) as (web, game):
        start = game.missions[keys[0]]
        finish = game.missions[trial]
        role = create(case, web, game, f"Bridge{trial}")
        prepare_source(game, web, role, start, level)

        def relocate(scene, point):
            with web.transaction(write=True) as connection:
                profile = game.scenes[scene]
                assert roles.update_role_position(connection, "local", role, point, profile, profile.ground_profile)

        if trial == 2830:
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                serial = select_jump(case, client, role, start.scene_class)
                accept(case, client, start.mission_id)
                move(case, client, start.movement_checkpoint.landing.position)
                assert stage(web, role, start.mission_id) == missions.ACCEPTED
                walk(case, game, client, role, start.movement_checkpoint.departure)
                perform_jump(
                    case,
                    client,
                    start.movement_checkpoint.departure.position,
                    start.movement_checkpoint.landing.position,
                    serial,
                )
                assert stage(web, role, start.mission_id) == missions.TURNED_IN
                local_action(case, client, game, web, role, game.missions[2825], clock)
                accept(case, client, trial)
                play_trial(case, client, game, web, role, finish, clock)
            return
        if trial == 4622:
            departure = next(route for route in game.scenes[11].feitian_routes if route.destination_scene == 1305)
            relocate(11, departure.entrance.position)
        with connect(case, game, web, role, 11 if trial == 4622 else start.scene_class) as client:
            if trial == 4622:
                client.send(CHANGE_SCENE_FEITIAN, integer(1, start.scene_class))
                assign(case, client, role, start.scene_class)
            for key in keys:
                quest = game.missions[key]
                if stage(web, role, key) is None:
                    walk(case, game, client, role, quest.npc.area)
                    accept(case, client, key)
                local_action(case, client, game, web, role, quest, clock)

        if trial == 2491:
            relocate(finish.scene_class, finish.npc.area.position)
        with connect(case, game, web, role, finish.scene_class) as client:
            if stage(web, role, trial) is None:
                walk(case, game, client, role, finish.npc.area)
                accept(case, client, trial)
            play_trial(case, client, game, web, role, finish, clock)
            assert stage(web, role, trial) == missions.TURNED_IN
