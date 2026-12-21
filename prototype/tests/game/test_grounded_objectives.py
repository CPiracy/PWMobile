"""Check automatic position objectives against the same surface as movement."""

import struct

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.db.missions import ACCEPTED, COMPLETED, mission_stage
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_missions import MissionArea
from pwm.game.navigation import PoleGrid


@pytest.mark.parametrize(
    "obstacle, distance, expected",
    [(True, 0.49, ACCEPTED), (False, 0.49, COMPLETED), (False, 0.5, COMPLETED), (False, 0.99, ACCEPTED)],
)
def test_walk_objective_requires_ground_contact(tmp_path, obstacle, distance, expected):
    """Save a legal step even when an intervening ledge blocks its objective."""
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
            "open": (0.625, 1, 0.125),
            "outside": (1.115, 1, 0.125),
            "ledge": (0.615, 1, 0.125),
            "raised_contact": (0.375, 1.2, 0.125),
            "raised_support": (0.375, 1, 0.125),
        }[route]
    return Scene(41, spawn, ground=grid, require_ground_contact=True), point, target


@pytest.mark.parametrize("commit", [False, True])
@pytest.mark.parametrize("route", ["open", "outside", "ledge", "stacked", "raised_contact", "raised_support"])
def test_mission_npc_contact_after_saved_step(tmp_path, commit, route):
    """Require a reachable contact before accepting a mission or granting a reward.

    Args:
        tmp_path: Isolated world database.
        commit: Whether to request turn-in instead of acceptance.
        route: Synthetic terrain and target arrangement.
    """
    from math import dist
    from unittest.mock import Mock

    from pwm.db.missions import TURNED_IN
    from pwm.db.wallet import wallet_balance
    from pwm.game.global_game import MISSION_ACCEPT, MISSION_COMMIT, GameHandler
    from pwm.game.global_shop import SILVER_COIN
    from pwm.protocol.messages import message_type

    scene, point, target = npc_contact(route)
    allowed = route in ("open", "raised_contact", "raised_support")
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
        assert (dist(point, target) <= 0.5) is (route != "outside")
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
            reason = "out_of_range" if route == "outside" else "path_blocked"
            assert game.request_diagnostics.report.call_args.kwargs["reason"] == reason
        with world.transaction() as db:
            expected_stage = TURNED_IN if commit else COMPLETED
            if not allowed:
                expected_stage = COMPLETED if commit else None
            assert mission_stage(db, role, 701) == expected_stage
            assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == (
                initial_balance + (7 if commit and allowed else 0)
            )
