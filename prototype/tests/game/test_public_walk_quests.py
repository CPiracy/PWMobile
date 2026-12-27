"""Exercise automatic open-world arrival rewards over actual checked movement."""

import struct
from copy import deepcopy
from dataclasses import replace

import pytest
import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer, position
from sqlalchemy import event

from pwm.config.mission_rules import public_walk_point
from pwm.db import missions as mission_store
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import (
    MISSION_STATE,
    MISSION_STATE_REQUEST,
    mission_target_state,
    parse_missions,
    validate_public_walk,
)
from pwm.game.navigation import PoleGrid

PRIOR, WALK = 7401, 7402
SPAWN, TARGET = (0.25, 4.0, 0.25), (2.25, 4.0, 0.25)


def scene_profile(swim):
    """Provide one checked public scene with a shore and a target route.

    Args:
        swim: Replace the later ground cells with mapped water.

    Returns:
        A normal shared scene and its actual NPC contact.
    """
    shore = struct.pack("<IBBHH", 0, 1, 0, 400, 350)
    water = struct.pack("<IBBHH", 0, 0, 1, 400, 100)
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 10, 6, 1)
    ground = PoleGrid(header + shore * 2 + (water if swim else shore) * 4)
    return Scene(
        41,
        SPAWN,
        ground=ground,
        require_ground_contact=True,
        allow_pole_swim=swim,
        npcs=(SceneNpc(6002, 602, SPAWN, 1, 0),),
    )


def quest_profile():
    """Describe a manual objective with no delivery NPC and one movement reward."""
    giver = {"data_id": 602, "position": list(SPAWN), "radius": 0.2}
    return [
        {"scene_class": 41, "mission_id": PRIOR, "npc": giver, "action": {"complete_on_accept": True}},
        {
            "scene_class": 41,
            "mission_id": WALK,
            "npc": giver,
            "action": {"position": list(TARGET), "radius": 0.2},
            "turn_in_on_public_move": True,
            "experience": 3,
            "silver": 7,
            "can_abandon": True,
        },
    ]


def test_off_target_steps_leave_mission_history_unread(tmp_path):
    """Keep ordinary steps independent of the number of distant objectives.

    Check the real history table and also enter the objective without permission.
    Contact must still check the missing predecessor and leave the reward unpaid.

    Args:
        tmp_path: Temporary directory for the standalone world.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "walking.sqlite3"
    scene = scene_profile(False)
    with case.serve(scene, quest=quest_profile(), starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "WalkRoute", {2: 0, 3: 1}, ())["id"]
        reads = []
        event.listen(
            web.account_store.engine,
            "before_cursor_execute",
            lambda conn, cursor, statement, *args: reads.append(statement),
        )
        origin = SPAWN
        for x in (0.75, 1.25, 1.75, 2.25):
            point = (x, 4.0, 0.25)
            assert game.save_position(
                "local",
                role,
                point,
                scene=scene,
                ground_profile=scene.ground_profile,
                mission_progress=True,
                public_walk=True,
                move_from=origin,
            )
            assert any("global_missions" in query for query in reads) == (point == TARGET)
            origin = point
        with web.transaction() as database:
            assert not list(mission_store.snapshot(database, role))


@pytest.mark.parametrize("swim", [False, True], ids=["ground", "water-surface"])
def test_public_walk_requires_real_motion_and_rewards_once(tmp_path, swim):
    """Require the giver and valid continuous movement into the objective.

    Args:
        tmp_path: Isolated database reused after leaving the server.
        swim: Whether part of the checked route crosses an enabled water layer.
    """
    scene = scene_profile(swim)
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "journey.sqlite3"
    options = dict(quest=quest_profile(), starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(scene, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "WalkRoute")
            case.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(11257, integer(1, WALK))
            assert wait_for(client, 10482) == {2: 0}
            client.send(11257, integer(1, PRIOR))
            assert wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, PRIOR))
            assert wait_for(client, 12550) == {1: PRIOR, 2: 1}
            assert game.change_mission("local", role, game.missions[WALK], commit=False) is None
            client.send(13032, position((0.75, 4.0, 0.25)))
            client.send(1)
            wait_for(client, 2)
            client.send(11257, integer(1, WALK))
            assert wait_for(client, 10482) == {2: 0}
            client.send(13032, position(SPAWN))
            client.send(1)
            wait_for(client, 2)
            client.send(11257, integer(1, WALK))
            assert wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, WALK))
            assert wait_for(client, 12550) == {1: WALK, 2: 0}
            client.send(MISSION_STATE_REQUEST, mission_target_state(WALK, 2))
            client.send(1)
            wait_for(client, 2)
            client.send(13032, position((TARGET[0], 7.0, TARGET[2])))
            case.take(client, 10049)
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, WALK) == mission_store.ACCEPTED

            assert game.save_position(
                "local",
                role,
                TARGET,
                scene=scene,
                ground_profile=scene.ground_profile,
                mission_progress=True,
                move_from=SPAWN,
            )
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, WALK) == mission_store.ACCEPTED
            assert game.save_position("local", role, SPAWN, scene=scene, ground_profile=scene.ground_profile)
            for x in (0.75, 1.25, 1.75, 2.25):
                client.send(13032, position((x, 4.0, 0.25)))
            assert wait_for(client, MISSION_STATE) == {1: WALK, 2: 0, 3: 2}
            assert wait_for(client, 12550) == {1: WALK, 2: 1}
            client.send(13032, position((1.75, 4.0, 0.25)))
            client.send(13032, position(TARGET))
            client.send(12895, integer(1, WALK))
            assert wait_for(client, 12550) == {1: WALK, 2: 0}
            assert game.role("local", role)["experience"] == 3
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, WALK) == mission_store.TURNED_IN
    with case.serve(scene, **options) as (web, game):
        assert game.role("local", role)["experience"] == 3
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, WALK) == mission_store.TURNED_IN


@pytest.mark.parametrize(
    "change",
    [
        {"npc": None},
        {"turn_in_npc": {"data_id": 603, "position": list(TARGET), "radius": 0.2}},
        {"turn_in_on_move": True},
        {"action": {"position": list(TARGET), "radius": 0.2, "requires_interaction": True}},
        {"prerequisite_id": None},
    ],
)
def test_public_walk_rejects_nonmanual_or_conflicting_objectives(change):
    """Keep automatic rewards tied to a manually offered public movement task.

    Args:
        change: Conflicting authored mission setting.
    """
    quests = deepcopy(quest_profile())
    quests[1].update(change)
    with pytest.raises(ValueError):
        parse_missions(quests)


@pytest.mark.parametrize(
    "point,enabled",
    [((2.25, 4.05, 0.25), True), ((2.25, 3.95, 0.25), True), ((2.25, 4.05, 0.25), False)],
)
def test_public_walk_surface_is_mapped(point, enabled):
    """Snap a small mounted water offset to the actual enabled surface only.

    Args:
        point: Mounted target slightly above or below the mapped surface.
        enabled: Explicit local permission to swim in this scene.
    """
    scene = replace(scene_profile(True), allow_pole_swim=enabled)
    if not enabled:
        with pytest.raises(ValueError):
            public_walk_point(WALK, scene, point, 0.2)
        return
    assert public_walk_point(WALK, scene, point, 0.2) == list(TARGET)


@pytest.mark.parametrize("height", [2.0, 5.0, 10.0])
def test_public_walk_cannot_project_unreachable_height(height):
    """Require a surface waypoint, with deeper water reserved for its own activity.

    Args:
        height: An underwater or unsupported aerial target elevation.
    """
    scene = scene_profile(True)
    point = (TARGET[0], height, TARGET[2])
    with pytest.raises(ValueError):
        public_walk_point(WALK, scene, point, 0.2)
    profiles = quest_profile()
    profiles[1]["action"]["position"] = list(point)
    quest = parse_missions(profiles)[WALK]
    with pytest.raises(ValueError):
        validate_public_walk(quest, {scene.class_id: scene})


def test_public_walk_requires_registered_actor():
    """Reject an authored contact when the actual NPC is absent."""
    scene = replace(scene_profile(False), npcs=())
    quest = parse_missions(quest_profile())[WALK]
    with pytest.raises(ValueError):
        validate_public_walk(quest, {scene.class_id: scene})


def test_public_walk_in_another_scene_rewards_only_checked_movement(tmp_path):
    """Keep the objective active through a map change and award only checked movement.

    Args:
        tmp_path: Isolated database reused after reconnecting.
    """
    source = scene_profile(False)
    destination = replace(source, class_id=42, spawn=TARGET, npcs=())
    quests = quest_profile()
    quests[1]["public_walk_scene"] = destination.class_id
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "journey.sqlite3"
    options = dict(quest=quests, starting_stats=fixture.LAB_STARTING_STATS, extra_scenes=(destination,))
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "MapJourney")
            case.read_scene(client, role, class_id=source.class_id)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(11257, integer(1, PRIOR))
            assert wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, PRIOR))
            assert wait_for(client, 12550) == {1: PRIOR, 2: 1}
            client.send(11257, integer(1, WALK))
            assert wait_for(client, 10482)[2] == 1
            client.send(13032, position(TARGET))
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, WALK) == mission_store.ACCEPTED

            assert tuple(game.role("local", role)[axis] for axis in "xyz") == TARGET
            assert game.transfer_role("local", role, destination.class_id)
            case.read_scene(client, role, class_id=destination.class_id, include_config=False)
            client.send(13032, position((1.75, 4.0, 0.25)))
            client.send(13032, position(TARGET))
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, WALK) == mission_store.ACCEPTED

        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            assert case.take(client, 12354)[1] == 0
            case.read_scene(client, role, class_id=destination.class_id)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(12895, integer(1, WALK))
            assert wait_for(client, 12550) == {1: WALK, 2: 0}
            client.send(13032, position(TARGET))
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, WALK) == mission_store.ACCEPTED
            client.send(13032, position((1.75, 4.0, 0.25)))
            client.send(13032, position(TARGET))
            assert wait_for(client, MISSION_STATE) == {1: WALK, 2: 0, 3: 2}
            assert wait_for(client, 12550) == {1: WALK, 2: 1}
            client.send(13032, position((1.75, 4.0, 0.25)))
            client.send(13032, position(TARGET))
            client.send(12895, integer(1, WALK))
            assert wait_for(client, 12550) == {1: WALK, 2: 0}
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, WALK) == mission_store.TURNED_IN
            assert game.role("local", role)["experience"] == 3


@pytest.mark.parametrize("destination", [False, 0, -1, "42"])
def test_public_walk_requires_valid_destination(destination):
    """Reject invalid scene identifiers before registering the movement rule.

    Args:
        destination: Invalid explicit destination identifier.
    """
    profiles = quest_profile()
    profiles[1]["public_walk_scene"] = destination
    with pytest.raises(ValueError):
        parse_missions(profiles)


def test_public_walk_destination_requires_a_movement_objective():
    """Reject a destination on an unrelated mission action."""
    profiles = quest_profile()
    profiles[0]["public_walk_scene"] = 42
    with pytest.raises(ValueError):
        parse_missions(profiles)


def test_public_walk_requires_checked_public_destination():
    """Reject missing and ungrounded destination scenes."""
    source = scene_profile(False)
    profiles = quest_profile()
    profiles[1]["public_walk_scene"] = 42
    walk = parse_missions(profiles)[WALK]
    with pytest.raises(ValueError):
        validate_public_walk(walk, {source.class_id: source})
    target = replace(source, class_id=42, require_ground_contact=False)
    with pytest.raises(ValueError):
        validate_public_walk(walk, {source.class_id: source, target.class_id: target})
