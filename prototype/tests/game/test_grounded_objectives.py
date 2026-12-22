"""Check mission contacts against the same surface as movement."""

import math
import struct
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import Mock

import pytest
from protocol.fixture_fields import integer

from pwm.api.local_world import LocalWorldServer
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, current_copy_event, mission_stage
from pwm.db.wallet import wallet_balance
from pwm.events import RequestDiagnostics
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene
from pwm.game.global_missions import MissionArea
from pwm.game.global_shop import SILVER_COIN
from pwm.game.navigation import PoleGrid


@pytest.mark.parametrize(
    "obstacle, distance, expected",
    [
        (True, 0.49, ACCEPTED),
        (False, 0.49, COMPLETED),
        (False, 0.5, COMPLETED),
        (False, 0.51, ACCEPTED),
        (False, 0.99, ACCEPTED),
    ],
)
def test_walk_objective_requires_ground_contact(tmp_path, obstacle, distance, expected):
    """Save a legal step even when an intervening ledge blocks its objective.

    Args:
        tmp_path: Isolated world database.
        obstacle: Whether a high ledge blocks contact.
        distance: Horizontal distance between saved point and target.
        expected: Mission stage after the confirmed step.
    """
    low = struct.pack("<IBBHH", 0, 1, 0, 100, 50)
    high = struct.pack("<IBBHH", 0, 1, 0, 400, 50)
    grid = PoleGrid(
        struct.pack("<4sI4fii", b"POLE", 2, 0.25, 1.25, 0.25, 10, 5, 1) + low + (high if obstacle else low) + low * 3
    )
    scene = Scene(41, (0.0625, 1, 0.125), ground=grid, require_ground_contact=True)
    point = (0.125, 1, 0.125)
    target = [point[0] + distance, 1, 0.125]
    quest = {
        "scene_class": 41,
        "mission_id": 701,
        "start_professions": [1],
        "npc": None,
        "turn_in_npc": {"data_id": 5, "position": target, "radius": 2},
        "action": {"position": target, "radius": 0.5},
    }
    with (
        LocalWorldServer(tmp_path / "test.db", port=0, accounts={"local": "x" * 32}) as world,
        GlobalGameServer(world, 0, scene, send_mask=b"x", quest=quest) as game,
    ):
        role = game.create_role("local", "Ridge", {2: 0, 3: 1}, [])["id"]
        assert scene.accepts_move(scene.spawn, point)
        assert scene.accepts_move(point, target) is not obstacle
        game.save_position("local", role, point, mission_progress=True, move_from=scene.spawn)
        assert tuple(game.role("local", role)[axis] for axis in "xyz") == point
        with world.transaction() as database:
            assert mission_stage(database, role, 701) == expected


@pytest.mark.parametrize("gap", [False, True])
def test_objective_across_multiple_mesh_steps(gap):
    """Allow a continuous platform and reject a gap between safe endpoints."""
    from pwm.game.mesh_navigation import GroundMesh

    floor = struct.pack("<IBBHH", 0, 1, 0, 100, 50)
    grid = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10, 3, 1) + floor * 3)
    triangles = []
    for left, right in [(0, 0.6), (0.7, 1.5)] if gap else [(0, 1.5)]:
        a, b, c, d = [left, 2, 0], [left, 2, 0.5], [right, 2, 0.5], [right, 2, 0]
        triangles.extend([[a, b, c], [a, c, d]])
    mesh = GroundMesh({"scene_class": 41, "triangles": triangles}, 41)
    scene = Scene(41, (0.25, 1, 0.25), ground=grid, ground_mesh=mesh, require_ground_contact=True)
    point, target = (0.25, 2, 0.25), (1.25, 2, 0.25)
    assert not scene.accepts_move(point, target)
    assert scene.reaches_objective(point, MissionArea(target, 1.1)) is not gap


def npc_contact(route):
    """Build a legal first step and a nearby contact on synthetic terrain.

    Args:
        route: Arrangement of the floor and contact point.

    Returns:
        Scene, saved position and NPC coordinates.
    """
    low = struct.pack("<IBBHH", 0, 1, 0, 100, 50)
    high = struct.pack("<IBBHH", 0, 1, 0, 400, 50)
    if route == "stacked":
        cell = struct.pack("<IBBHHHH", 0, 2, 0, 100, 50, 140, 130)
        grid = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.1, 0.3, 0.1, 10, 3, 1) + cell * 3)
        spawn, point, target = (0.025, 1, 0.05), (0.075, 1, 0.05), (0.075, 1.4, 0.05)
    else:
        floor = struct.pack("<IBBHH", 0, 1, 0, 120, 50) if route == "raised_support" else low
        grid = PoleGrid(
            struct.pack("<4sI4fii", b"POLE", 2, 0.25, 1.25, 0.25, 10, 5, 1)
            + floor
            + (high if route == "ledge" else floor)
            + floor * 3
        )
        height = 1.2 if route == "raised_support" else 1
        spawn, point = (0.0625, height, 0.125), (0.125, height, 0.125)
        target = {
            "inside": (0.615, 1, 0.125),
            "boundary": (0.625, 1, 0.125),
            "near_outside": (0.635, 1, 0.125),
            "outside": (1.115, 1, 0.125),
            "ledge": (0.615, 1, 0.125),
            "raised_contact": (0.375, 1.2, 0.125),
            "raised_outside": (0.595, 1.2, 0.125),
            "raised_support": (0.375, 1, 0.125),
        }[route]
    return Scene(41, spawn, ground=grid, require_ground_contact=True), point, target


@pytest.mark.parametrize("commit", [False, True])
@pytest.mark.parametrize(
    "route",
    [
        "inside",
        "boundary",
        "near_outside",
        "outside",
        "ledge",
        "stacked",
        "raised_contact",
        "raised_outside",
        "raised_support",
    ],
)
def test_mission_npc_contact_after_saved_step(tmp_path, commit, route):
    """Require a reachable contact before accepting a mission or granting a reward.

    Args:
        tmp_path: Isolated world database.
        commit: Whether to request turn-in instead of acceptance.
        route: Synthetic terrain and target arrangement.
    """
    from math import dist

    from pwm.game.global_game import MISSION_ACCEPT, MISSION_COMMIT
    from pwm.protocol.messages import message_type

    scene, point, target = npc_contact(route)
    allowed = route in ("inside", "boundary", "raised_contact", "raised_support")
    outside = route in ("near_outside", "outside", "raised_outside")
    quest = {
        "scene_class": 41,
        "mission_id": 701,
        "npc": {"data_id": 5, "position": list(target), "radius": 0.5},
        "action": {"complete_on_accept": True},
        "silver": 7,
    }
    with (
        LocalWorldServer(tmp_path / "npc-contact.db", port=0, accounts={"local": "x" * 32}) as world,
        GlobalGameServer(world, 0, scene, send_mask=b"x", quest=quest) as game,
    ):
        role = game.create_role("local", "Ridge", {2: 0, 3: 1}, [])["id"]
        assert scene.accepts_move(scene.spawn, point)
        assert scene.reaches_objective(point, MissionArea(target, 0.5)) is allowed
        assert (dist(point, target) <= 0.5) is not outside
        if route == "raised_outside":
            assert dist((point[0], point[2]), (target[0], target[2])) < 0.5
            assert scene.accepts_move(point, target)
        game.save_position(
            "local", role, point, scene=scene, ground_profile=scene.ground_profile, move_from=scene.spawn
        )
        assert tuple(game.role("local", role)[axis] for axis in "xyz") == point
        with world.transaction(write=True) as db:
            if commit:
                assert game.missions[701].accept(db, role)
            initial_balance = wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])

        game.request_diagnostics = Mock()
        handler = object.__new__(GameHandler)
        handler.server, handler.scene = game, scene
        handler.account, handler.role_id = world.accounts["local"], role
        handler.position = point
        handler.scene_acknowledged = True
        handler.reply = Mock()
        handler.publish_mission_acceptance = Mock()
        handler.publish_mission_turn_in = Mock()
        request = message_type("CommitMission" if commit else "AcceptMission")(mission_id=701).SerializeToString()
        message = MISSION_COMMIT if commit else MISSION_ACCEPT
        handler.mission_request(message, request)
        handler.mission_request(message, request)
        if not allowed:
            reason = "out_of_range" if outside else "path_blocked"
            assert game.request_diagnostics.report.call_args.kwargs["reason"] == reason
        missing = message_type("CommitMission" if commit else "AcceptMission")(mission_id=702).SerializeToString()
        handler.mission_request(message, missing)
        assert game.request_diagnostics.report.call_args.kwargs["reason"] == "mission_not_found"
        with world.transaction() as db:
            assert mission_stage(db, role, 702) is None
            expected_stage = TURNED_IN if commit else COMPLETED
            if not allowed:
                expected_stage = COMPLETED if commit else None
            assert mission_stage(db, role, 701) == expected_stage
            assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == (
                initial_balance + (7 if commit and allowed else 0)
            )


@contextmanager
def accepted_mission(directory, source, point, quest, *, destination=None):
    """Move a role to a saved step with an active mission.

    Args:
        directory: Disposable database directory.
        source: Scene accepting the step.
        point: Confirmed contact coordinates.
        quest: Mission or ordered list ending at the active mission.
        destination: Optional destination for a copy entry.

    Yields:
        Request handler, accepted mission and pre-interaction silver balance.
    """
    extras = () if destination is None else (destination,)
    with (
        LocalWorldServer(directory / "mission-routes.db", port=0, accounts={"local": "x" * 32}) as world,
        GlobalGameServer(world, 0, source, extra_scenes=extras, send_mask=b"x", quest=quest) as game,
    ):
        role = game.create_role("local", "Ridge", {2: 0, 3: 1}, [])["id"]
        assert source.accepts_move(source.spawn, point)
        game.save_position(
            "local", role, point, scene=source, ground_profile=source.ground_profile, move_from=source.spawn
        )
        assert tuple(game.role("local", role)[axis] for axis in "xyz") == point
        mission = game.missions[701]
        with world.transaction(write=True) as db:
            if 700 in game.missions:
                first = game.missions[700]
                assert first.accept(db, role)
                assert first.advance(db, role, COMPLETED, TURNED_IN)
            assert mission.accept(db, role)
            balance = wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])

        handler = object.__new__(GameHandler)
        handler.server, handler.scene = game, source
        handler.account, handler.role_id = world.accounts["local"], role
        handler.position = point
        handler.scene_acknowledged = True
        handler.enter_scene = Mock()
        handler.publish_completed_mission = Mock()
        handler.publish_mission_turn_in = Mock()
        yield handler, mission, balance


@pytest.mark.parametrize(
    "route", ["inside", "boundary", "near_outside", "outside", "ledge", "stacked", "raised_contact", "raised_outside"]
)
@pytest.mark.parametrize("operation", ["complete", "turn_in", "saved_turn_in"])
def test_interaction_requires_a_reachable_target_strictly_inside_radius(tmp_path, monkeypatch, route, operation):
    """Check both interaction completion and a reward committed from the saved position.

    Args:
        tmp_path: Isolated world database.
        route: Contact terrain and distance.
        operation: Completion, immediate turn-in or a direct storage check.
        monkeypatch: Capture diagnostic events independently of the world log.
    """
    source, point, target = npc_contact(route)
    allowed = route in ("inside", "raised_contact")
    quest = {
        "scene_class": source.class_id,
        "mission_id": 701,
        "npc": {"data_id": 5, "position": list(source.spawn), "radius": 0.5},
        "action": {"position": list(target), "radius": 0.5, "requires_interaction": True},
        "turn_in_on_interaction": operation != "complete",
        "silver": 7,
    }
    with accepted_mission(tmp_path, source, point, quest) as (handler, mission, balance):
        game, role = handler.server, handler.role_id
        if operation == "saved_turn_in":
            result = game.change_mission("local", role, mission, commit=True, from_interaction=True)
            assert (result is not None) is allowed
        else:
            payload = integer(1, mission.mission_id) + integer(2, 0) + integer(3, COMPLETED)
            events = Mock()
            monkeypatch.setattr("pwm.events.record", events)
            game.request_diagnostics = RequestDiagnostics()
            handler.complete_mission_interaction(payload)
            handler.complete_mission_interaction(payload)
            reason = "path_blocked" if route in ("ledge", "stacked") else "out_of_range"
            events.assert_called_once_with(
                "game_request_rejected",
                operation="mission_interaction",
                result="rejected",
                reason="mission_not_available" if allowed else reason,
                **({} if allowed else {"distance": round(math.dist(point, target), 5), "radius": 0.5}),
            )

        with game.world.transaction() as db:
            expected = COMPLETED if operation == "complete" else TURNED_IN
            assert mission_stage(db, role, mission.mission_id) == (expected if allowed else ACCEPTED)
            assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == (
                balance + (7 if allowed and expected == TURNED_IN else 0)
            )


@pytest.mark.parametrize(
    ("route", "allowed"),
    [
        ("inside", True),
        ("raised_contact", True),
        ("boundary", False),
        ("near_outside", False),
        ("ledge", False),
        ("stacked", False),
    ],
)
def test_scripted_copy_interaction_requires_the_same_ground_contact(tmp_path, route, allowed):
    """Advance a copy event only at a reachable interaction position.

    Args:
        tmp_path: Isolated world database.
        route: Synthetic terrain and target arrangement.
        allowed: Whether the ordinary strict interaction accepts the same contact.
    """
    source, point, target = npc_contact(route)
    destination = Scene(
        42,
        point,
        ground=source.ground,
        require_ground_contact=True,
        exit_to=source.class_id,
        environment_id=9,
    )
    quest = {
        "scene_class": source.class_id,
        "mission_id": 701,
        "npc": {"data_id": 5, "position": list(source.spawn), "radius": 0.5},
        "action": {
            "copy_scene": {
                "scene_class": destination.class_id,
                "min_level": 1,
                "profession": 1,
                "excluded_missions": [],
                "return_position": list(source.spawn),
                "events": [{"interaction": {"position": list(target), "radius": 0.5}}],
            }
        },
    }
    with (
        LocalWorldServer(tmp_path / "copy-contact.db", port=0, accounts={"local": "x" * 32}) as world,
        GlobalGameServer(world, 0, source, extra_scenes=(destination,), send_mask=b"x", quest=quest) as game,
    ):
        role = game.create_role("local", "Ridge", {2: 0, 3: 1}, [])["id"]
        mission = game.missions[701]
        (event,) = mission.copy_scene.events
        assert destination.accepts_saved_position(target, destination.ground_profile)
        assert destination.reaches_objective(point, event.interaction, inclusive=False) is allowed
        if route in ("ledge", "stacked"):
            assert event.interaction.contains(point, inclusive=False)
        entered = game.change_mission("local", role, mission, commit=False)
        assert entered["scene_class"] == destination.class_id
        assert tuple(entered[axis] for axis in "xyz") == point
        result = game.advance_copy_event("local", role, mission, event.request)
        assert (result is not None) is allowed
        with world.transaction() as db:
            assert mission_stage(db, role, 701) == (COMPLETED if allowed else ACCEPTED)
            if not allowed:
                assert current_copy_event(db, role, 701) == 0
        saved = game.role("local", role)
        assert saved["scene_class"] == (source.class_id if allowed else destination.class_id)
        assert tuple(saved[axis] for axis in "xyz") == (source.spawn if allowed else point)


@pytest.mark.parametrize("route", ["inside", "boundary", "outside", "ledge", "stacked", "raised_contact"])
@pytest.mark.parametrize("entry_area", [False, True])
@pytest.mark.parametrize("unconfirmed_aircraft", [None, 867401])
def test_mission_entry_checks_contact_from_saved_point(tmp_path, route, entry_area, unconfirmed_aircraft):
    """Require reachable copy entry through an NPC or an independent portal.

    Args:
        tmp_path: Isolated world database.
        route: Contact terrain and distance.
        entry_area: Whether an automatic follow-up uses an independent portal.
        unconfirmed_aircraft: Optional flight flag absent from the saved role.
    """
    source, point, target = npc_contact(route)
    if unconfirmed_aircraft is not None:
        source = replace(source, practice_flight={"aircraft_id": unconfirmed_aircraft, "profession": 1})
    destination = Scene(42, source.spawn, ground=source.ground, require_ground_contact=True, exit_to=source.class_id)
    area = {"position": list(target), "radius": 0.5}
    guide = {"data_id": 5, "position": list(source.spawn), "radius": 0.5}
    copy = {"scene_class": destination.class_id, "min_level": 1, "profession": 1, "excluded_missions": []}
    quest = {
        "scene_class": source.class_id,
        "mission_id": 701,
        "npc": {"data_id": 5} | area,
        "action": {"copy_scene": copy},
        "silver": 7,
    }
    if entry_area:
        predecessor = dict(quest, mission_id=700, npc=guide, action={"complete_on_accept": True}, auto_accept_next=701)
        copy["entry_area"] = area
        quest = [predecessor, dict(quest, npc=None, prerequisite_id=700, turn_in_npc=guide)]

    with accepted_mission(tmp_path, source, point, quest, destination=destination) as (handler, mission, _):
        handler.practice_aircraft = unconfirmed_aircraft
        handler.enter_mission_copy_scene(mission.mission_id)
        assert handler.enter_scene.called is (route in ("inside", "boundary", "raised_contact"))
        with handler.server.world.transaction() as db:
            assert mission_stage(db, handler.role_id, mission.mission_id) == ACCEPTED


@pytest.mark.parametrize("radius", [1.99, 2.0, 3.0])
def test_confirmed_flight_keeps_three_dimensional_copy_entry_radius(tmp_path, radius):
    """Allow a real saved flight to enter only within the configured contact radius.

    Args:
        tmp_path: Isolated world database.
        radius: Contact radius compared with the two metre lift.
    """
    aircraft = 867401
    floor = struct.pack("<IBBHH", 0, 1, 0, 100, 50)
    grid = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10, 2, 1) + floor * 2)
    source = Scene(
        41,
        (0.25, 1, 0.25),
        ground=grid,
        require_ground_contact=True,
        practice_flight={"aircraft_id": aircraft, "profession": 1},
    )
    destination = Scene(42, (0.75, 1, 0.25), ground=grid, require_ground_contact=True, exit_to=41)
    quest = {
        "scene_class": 41,
        "mission_id": 701,
        "npc": {"data_id": 5, "position": list(source.spawn), "radius": radius},
        "action": {
            "copy_scene": {"scene_class": 42, "min_level": 1, "profession": 1, "excluded_missions": []},
        },
    }
    with (
        LocalWorldServer(tmp_path / "flight-contact.db", port=0, accounts={"local": "x" * 32}) as world,
        GlobalGameServer(
            world,
            0,
            source,
            extra_scenes=(destination,),
            send_mask=b"x",
            quest=quest,
            starting_stats={
                "1:0": {"max_hp": 49, "max_mp": 61, "strength": 7, "dexterity": 9, "vitality": 8, "magic": 6}
            },
        ) as game,
    ):
        role = game.create_role("local", "Ridge", {2: 0, 3: 1}, [])["id"]
        with world.transaction(write=True) as db:
            assert game.missions[701].accept(db, role)
        position = game.change_practice_flight("local", role, source, aircraft, source.spawn, takeoff=True)
        assert position == (0.25, 3, 0.25)
        handler = object.__new__(GameHandler)
        handler.server, handler.scene = game, source
        handler.account, handler.role_id = world.accounts["local"], role
        handler.position, handler.practice_aircraft = position, aircraft
        handler.enter_scene = Mock()
        handler.enter_mission_copy_scene(701)
        assert handler.enter_scene.called is (radius >= 2.0)


@pytest.mark.parametrize("route", ["inside", "ledge", "outside", "raised_outside"])
def test_acceptance_near_a_walk_objective_requires_a_confirmed_step(tmp_path, route):
    """Keep dialogue separate from a walk and grant the reward just once.

    Args:
        tmp_path: Isolated world database.
        route: Synthetic terrain and target arrangement.
    """
    scene, point, target = npc_contact(route)
    quest = {
        "scene_class": scene.class_id,
        "mission_id": 701,
        "npc": {"data_id": 5, "position": list(point), "radius": 0.5},
        "action": {"position": list(target), "radius": 0.5},
        "silver": 7,
    }
    with accepted_mission(tmp_path, scene, point, quest) as (handler, mission, balance):
        game, role = handler.server, handler.role_id
        message = integer(1, mission.mission_id) + integer(2, 0) + integer(3, COMPLETED)
        handler.complete_mission_interaction(message)
        game.save_position("local", role, point, scene=scene, ground_profile=scene.ground_profile)
        assert game.change_mission("local", role, mission, commit=True) is None
        with game.world.transaction() as db:
            assert mission_stage(db, role, mission.mission_id) == ACCEPTED
            assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == balance

        step = (point[0] + 0.01, *point[1:])
        assert scene.accepts_move(point, step)
        game.save_position(
            "local",
            role,
            step,
            scene=scene,
            ground_profile=scene.ground_profile,
            mission_progress=True,
            move_from=point,
        )
        eligible = route == "inside"
        with game.world.transaction() as db:
            assert mission_stage(db, role, mission.mission_id) == (COMPLETED if eligible else ACCEPTED)
        assert (game.change_mission("local", role, mission, commit=True) is not None) is eligible
        assert game.change_mission("local", role, mission, commit=True) is None
        with game.world.transaction() as db:
            assert mission_stage(db, role, mission.mission_id) == (TURNED_IN if eligible else ACCEPTED)
            assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == balance + (
                7 if eligible else 0
            )
