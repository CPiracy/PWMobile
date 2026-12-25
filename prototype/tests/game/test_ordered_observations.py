"""Verify native authored observation profiles are ordered and grounded."""

import struct
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from test_global_game import LAB_STARTING_STATS

from pwm.api.local_world import LocalWorldServer
from pwm.db import missions as mission_store
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import parse_missions
from pwm.game.navigation import PoleGrid


def definitions():
    """Provide a local guide and two authored viewpoints on the same public scene."""
    contact = {"data_id": 602, "position": [0.25, 4.0, 0.25], "radius": 0.2}
    return [
        {"mission_id": 60, "scene_class": 41, "npc": contact, "action": {"complete_on_accept": True}},
        {
            "mission_id": 61,
            "scene_class": 41,
            "npc": contact,
            "prerequisite_id": 60,
            "experience": 2,
            "silver": 3,
            "action": {
                "observe_sequence": [
                    {"position": [2.25, 4.0, 0.25], "radius": 0.3, "seconds": 3},
                    {"position": [4.25, 4.0, 0.25], "radius": 0.3, "seconds": 3},
                ]
            },
        },
    ]


def test_observation_profile_requires_distinct_positive_duration_areas():
    """Keep the phase order and reject overlap, zero duration or an alternate objective."""
    rows = definitions()
    quest = parse_missions(rows)[61]
    assert quest.prerequisites == (60,)
    assert [area.position for area in quest.observe_sequence] == [(2.25, 4.0, 0.25), (4.25, 4.0, 0.25)]
    assert [area.seconds for area in quest.observe_sequence] == [3, 3]
    cases = (
        {"observe_sequence": [{"position": [2.25, 4.0, 0.25], "radius": 0.3, "seconds": 3}]},
        {
            "observe_sequence": [
                {"position": [2.25, 4.0, 0.25], "radius": 0.3, "seconds": 0},
                {"position": [4.25, 4.0, 0.25], "radius": 0.3, "seconds": 3},
            ]
        },
        {
            "observe_sequence": [
                {"position": [2.25, 4.0, 0.25], "radius": 2.0, "seconds": 3},
                {"position": [4.25, 4.0, 0.25], "radius": 0.3, "seconds": 3},
            ]
        },
        rows[1]["action"] | {"speak": True},
    )
    for action in cases:
        invalid = deepcopy(rows)
        invalid[1]["action"] = action
        with pytest.raises(ValueError):
            parse_missions(invalid)


def saved_observation(world, role):
    """Return the durable stage and number of finished stops."""
    with world.transaction() as database:
        return next((stage, count) for mid, stage, count in mission_store.snapshot(database, role) if mid == 61)


def test_observation_requires_order_and_retains_finished_stops_across_sessions(tmp_path):
    """Give credit only for the current stationary phase and settle its reward once."""
    floor = struct.pack("<IBBHH", 0, 1, 0, 400, 350)
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 6.0, 0.5, 10, 12, 1)
    ground = PoleGrid(header + floor * 12)
    spawn = (0.25, 4.0, 0.25)
    scene = Scene(41, spawn, ground=ground, require_ground_contact=True, npcs=(SceneNpc(6002, 602, spawn, 1, 1),))
    clock = Mock(return_value=100)
    with (
        LocalWorldServer(tmp_path / "observations.db", port=0, accounts={"local": "x" * 32}) as world,
        GlobalGameServer(
            world, 0, scene, send_mask=b"x", quest=definitions(), starting_stats=LAB_STARTING_STATS
        ) as game,
    ):
        world.clock = clock
        role = game.create_role("local", "Observer", {2: 0, 3: 1}, [])["id"]
        parent, quest = game.missions[60], game.missions[61]
        assert game.change_mission("local", role, quest, commit=False) is None
        assert game.change_mission("local", role, parent, commit=False)
        assert game.change_mission("local", role, parent, commit=True)
        assert game.change_mission("local", role, quest, commit=False)
        assert not game.change_mission("local", role, quest, commit=True)

        def bind_handler(point):
            """Create a fresh local session facade without transferring pending attempts."""
            handler = object.__new__(GameHandler)
            handler.server, handler.scene, handler.role_id, handler.position = game, scene, role, point
            handler.account = SimpleNamespace(id="local")
            handler.scene_acknowledged, handler.role_selection_pending = True, False
            handler.practice_aircraft = handler.airbus_ride = handler.copy_mount = handler.jump_attempt = None
            handler.observation_attempts = ()
            handler.reply = Mock()
            handler.publish_completed_mission = Mock()
            return handler

        def walk(handler, point):
            """Save the new grounded position and restart outstanding stationary waits."""
            assert (
                game.save_position("local", role, point, scene=scene, ground_profile=scene.ground_profile) is not None
            )
            handler.position = point
            handler.observation_attempts = ()
            handler.begin_observations()

        first, second = [area.position for area in quest.observe_sequence]
        handler = bind_handler(spawn)
        with patch.object(game, "active_handler", return_value=handler):
            walk(handler, second)
            clock.return_value = 110
            handler.finish_observations()
            assert saved_observation(world, role) == (mission_store.ACCEPTED, 0)
            walk(handler, first)
            clock.return_value = 112
            handler.finish_observations()
            assert saved_observation(world, role) == (mission_store.ACCEPTED, 0)
            walk(handler, second)
            clock.return_value = 120
            handler.finish_observations()
            assert saved_observation(world, role) == (mission_store.ACCEPTED, 0)
            walk(handler, first)
            clock.return_value = 122
            handler.begin_observations()
            clock.return_value = 123
            handler.finish_observations()
            assert saved_observation(world, role) == (mission_store.ACCEPTED, 1)

        resumed = bind_handler(first)
        with patch.object(game, "active_handler", return_value=resumed):
            walk(resumed, second)
            clock.return_value = 126
            resumed.finish_observations()
            resumed.finish_observations()
            resumed.publish_completed_mission.assert_called_once_with(61)
        assert saved_observation(world, role) == (mission_store.COMPLETED, 2)
        assert game.save_position("local", role, spawn, scene=scene, ground_profile=scene.ground_profile) is not None
        assert game.change_mission("local", role, quest, commit=True)
        assert not game.change_mission("local", role, quest, commit=True)
        assert saved_observation(world, role) == (mission_store.TURNED_IN, 2)
