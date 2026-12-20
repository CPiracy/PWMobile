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
