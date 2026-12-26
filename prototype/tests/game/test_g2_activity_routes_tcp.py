"""Run flight, storm, observation and private station sequences through native TCP."""

import os

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from protocol.fixture_fields import integer
from test_gesture_trials_tcp import connect, walk
from test_mission_movement_route import assign, prepare_source
from test_ordered_copy_trials_tcp import create, interaction, stage
from test_trail_cases_tcp import near

from pwm.db import missions
from pwm.game.global_flight import practice_surface
from pwm.game.global_game import LEAVE_COPY_SCENE, SINGLE_INTERACT, SINGLE_INTERACT_RESULT
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST


@pytest.fixture(scope="module")
def worlds():
    """Load each selected local profile once for isolated role databases."""
    paths = {}
    for kind in ("OBSERVATION", "ACTED", "STATIONS"):
        selected = os.environ.get(f"PWM_{kind}_TRIAL_PROFILE")
        if selected is not None:
            with pytest.MonkeyPatch.context() as settings:
                settings.setenv("PWM_ACCEPTANCE_PROFILE", selected)
                paths[kind] = load_profile()
    return paths


def select(worlds, kind):
    """Select the concrete profile or skip this opt-in mounted check."""
    if kind not in worlds:
        pytest.skip(f"composed {kind.lower()} trial profile was not selected")
    return worlds[kind]


def accept(case, client, key):
    """Submit and confirm a normal quest acceptance."""
    client.send(MISSION_ACCEPT, integer(1, key))
    assert case.reply(client, 10482)[2] == 1


def report(case, client, key):
    """Submit and confirm a normal quest hand-in."""
    client.send(MISSION_COMMIT, integer(1, key))
    assert case.reply(client, 12550) == {1: key, 2: 1}


def enter(case, client, key, room, role):
    """Send and acknowledge an approved personal arrival."""
    client.send(MISSION_SPECIAL_OPERATE, integer(1, key))
    assign(case, client, role, room, instance=role)


def move(case, client, point):
    """Send one candidate position and wait for the gameplay handler."""
    client.send(13032, position(point))
    case.barrier(client)


def test_star_hover_needs_native_flight_and_landing(tmp_path, worlds):
    """Reject walk-only progress and require flight over the selected POLE surface."""
    case = walk_fixture.ArrivalWalkTest()
    profile = select(worlds, "OBSERVATION")
    with serve_profile(profile, tmp_path / "flight.sqlite3", fixture.ACCOUNTS) as (web, game):
        mission = game.missions[2412]
        role = create(case, web, game, "StarHover")
        prepare_source(game, web, role, mission, 39)
        source, room = mission.scene_class, mission.arrival_scene
        scene = game.scenes[room]
        destination = mission.movement_checkpoint.landing.position
        aircraft = scene.practice_flight.aircraft_id
        with connect(case, game, web, role, source) as client:
            accept(case, client, mission.mission_id)
            enter(case, client, mission.mission_id, room, role)
            move(case, client, destination)
            interaction(client, mission.mission_id)
            case.barrier(client)
            assert stage(web, role, mission.mission_id) == missions.ACCEPTED
            client.send(10285, position(scene.spawn) + integer(4, aircraft))
            assert case.reply(client, 10721)[2] == 1
            move(case, client, destination)
            assert stage(web, role, mission.mission_id) == missions.TURNED_IN
            client.send(LEAVE_COPY_SCENE)
            case.barrier(client)
            assert game.role("local", role)["scene_class"] == room
            surface = practice_surface(scene.ground, destination, highest=True)
            client.send(10944, position(surface) + integer(4, aircraft))
            assert case.reply(client, 10721)[2] == 0
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, source)


def test_storm_needs_an_avoided_hazard_and_a_separate_public_reach(tmp_path, worlds):
    """Cross the valid route after a bad crossing and then reach its public objective."""
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    profile = select(worlds, "OBSERVATION")
    with serve_profile(profile, tmp_path / "storm.sqlite3", fixture.ACCOUNTS, clock=clock) as (web, game):
        route = game.missions[3442]
        source, room, trail = route.scene_class, route.arrival_scene, route.trail
        role = create(case, web, game, "StormRoute")
        prepare_source(game, web, role, route, 119)
        with connect(case, game, web, role, source) as client:
            accept(case, client, 3442)
            enter(case, client, 3442, room, role)
            start, first, second, *later = trail.positions
            scene = game.scenes[room]
            x, y, z = start
            move(case, client, (x + 0.1, y, z))
            move(case, client, (x + 0.2, y, z))
            clock.value += trail.seconds + 0.2
            move(case, client, first)
            clock.value += trail.seconds + 0.2
            move(case, client, second)
            with web.transaction() as connection:
                assert missions.active_objective_count(connection, role, 3442) == 1

            def bypass(point):
                x, y, z = point
                z += 1
                return x, min(scene.ground.surfaces_at(x, z), key=lambda h: abs(h - y)), z

            for point in (bypass(second), bypass(first), first):
                move(case, client, point)
            clock.value += trail.seconds + 0.2
            for point in (bypass(first), bypass(second), second):
                move(case, client, point)
            for point in later:
                clock.value += trail.seconds + 0.2
                move(case, client, point)
            assert stage(web, role, 3442) == missions.TURNED_IN
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, source)
            accept(case, client, 3493)
            assert stage(web, role, 3493) == missions.ACCEPTED
            destination = game.missions[3493].action
            current = game.role("local", role)
            near(case, client, game.scenes[source], tuple(current[axis] for axis in "xyz"), destination)
            assert stage(web, role, 3493) == missions.TURNED_IN


@pytest.mark.parametrize(
    ("kind", "first", "witness", "level"), [("OBSERVATION", None, 4742, 219), ("ACTED", 4145, 4146, 200)]
)
def test_mounted_performance_and_stationary_observation(tmp_path, worlds, kind, first, witness, level):
    """Observe every stage only after earning the performance when required."""
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    with serve_profile(select(worlds, kind), tmp_path / "observe.sqlite3", fixture.ACCOUNTS, clock=clock) as (
        web,
        game,
    ):
        entry = game.missions[first or witness]
        role = create(case, web, game, f"Observe{witness}")
        prepare_source(game, web, role, entry, level)
        with connect(case, game, web, role, entry.scene_class) as client:
            accept(case, client, entry.mission_id)
            if first is not None:
                assign(case, client, role, entry.copy_scene.scene_class, instance=role)
                a, b, last = entry.copy_scene.events
                walk(case, game, client, role, a.interaction)
                interaction(client, first)
                case.barrier(client)
                client.send(SINGLE_INTERACT, integer(1, 15))
                assert case.reply(client, SINGLE_INTERACT_RESULT) == {1: 15, 2: role}
                walk(case, game, client, role, b.interaction)
                interaction(client, first)
                case.barrier(client)
                walk(case, game, client, role, last.interaction)
                interaction(client, first)
                assign(case, client, role, entry.scene_class)
                assert stage(web, role, first) == missions.TURNED_IN
            mission = game.missions[witness]
            a, b = mission.observe_sequence
            assert stage(web, role, witness) == missions.ACCEPTED
            walk(case, game, client, role, b)
            clock.value += b.seconds + 1
            game.service_actions()
            case.barrier(client)
            assert stage(web, role, witness) == missions.ACCEPTED
            for stop in mission.observe_sequence:
                walk(case, game, client, role, stop)
                clock.value += stop.seconds + 1
                game.service_actions()
                case.barrier(client)
            assert stage(web, role, witness) == missions.COMPLETED
            walk(case, game, client, role, mission.turn_in_npc.area)
            report(case, client, witness)


@pytest.mark.parametrize(("keys", "level"), [((4339, 4340, 4341), 300), ((4348,), 250)])
def test_mounted_station_order_and_uninterrupted_wait(tmp_path, worlds, keys, level):
    """Settle distinct puzzles in their own copies with no out-of-order receipts."""
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    profile = select(worlds, "STATIONS")
    with serve_profile(profile, tmp_path / "stations.sqlite3", fixture.ACCOUNTS, clock=clock) as (web, game):
        mission = game.missions[keys[0]]
        role = create(case, web, game, f"Station{keys[0]}")
        prepare_source(game, web, role, mission, level)
        with connect(case, game, web, role, mission.scene_class) as client:
            for key in keys:
                if stage(web, role, key) is None:
                    accept(case, client, key)
                quest = game.missions[key]
                enter(case, client, key, quest.arrival_scene, role)
                stops = quest.area_prerequisite.areas

                def submit(state=missions.COMPLETED):
                    client.send(MISSION_STATE_REQUEST, integer(1, key) + integer(2, 0) + integer(3, state))
                    case.barrier(client)

                walk(case, game, client, role, stops[-1])
                submit()
                with web.transaction() as connection:
                    assert not missions.area_receipts(connection, role, key)

                for index, stop in enumerate(stops):
                    walk(case, game, client, role, stop)
                    if stop.seconds:
                        submit(missions.ACCEPTED)
                        clock.value += stop.seconds / 2
                        submit()
                        with web.transaction() as connection:
                            assert len(missions.area_receipts(connection, role, key)) == index
                        clock.value += stop.seconds / 2
                    submit()
                    with web.transaction() as connection:
                        assert len(missions.area_receipts(connection, role, key)) == index + 1
                assert stage(web, role, key) == missions.COMPLETED
                client.send(LEAVE_COPY_SCENE)
                assign(case, client, role, quest.scene_class)
                walk(case, game, client, role, quest.turn_in_npc.area)
                report(case, client, key)
                assert stage(web, role, key) == missions.TURNED_IN
