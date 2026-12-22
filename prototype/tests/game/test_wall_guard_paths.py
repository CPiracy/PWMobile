"""Verify that other grounded operations cannot bypass a checked wall."""

import struct
from dataclasses import replace
from unittest.mock import Mock

import pytest
import test_global_game as fixture

from pwm.config.recovery import inspect_point, resolve_recovery_points, valid_return
from pwm.game.global_game import GameHandler, RecoveryCast, Scene
from pwm.game.global_missions import MissionArea
from pwm.game.mesh_navigation import GroundMesh
from pwm.game.navigation import PoleGrid, wire_height


def plane(x, bottom, top, z0=0, z1=0.5):
    """Build a vertical wall with the given bounds."""
    a, b, c, d = (x, bottom, z0), (x, top, z0), (x, top, z1), (x, bottom, z1)
    return ((a, b, c), (a, c, d))


def scene_with_wall(nx, nz, heights, start, wall, strip_end=None):
    """Build a local checked floor with an explicit obstacle."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, nx * 0.5, nz * 0.5, 4, nx, nz)
    grid = PoleGrid(header + b"".join(struct.pack("<IBBHH", 0, 1, 0, height, 0) for height in heights))
    right = nx * 0.5 if strip_end is None else strip_end
    a, b, c, d = (0, 1, 0), (0, 1, nz * 0.5), (right, 1, nz * 0.5), (right, 1, 0)
    faces = ((a, b, c), (a, c, d)) + wall
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in faces]}, 7)
    return Scene(7, start, ground=grid, ground_mesh=mesh, require_ground_contact=True)


def test_wall_slide_checks_the_resulting_height_after_the_horizontal_projection():
    """The horizontal hint may clear a wall that blocks the projected slope."""
    start, end = (0.375, 1.0, 0.375), (0.625, 1.0, 0.625)
    scene = scene_with_wall(2, 2, [100, 100, 125, 310], start, plane(0.5, 1.1, 2), strip_end=0.5)
    assert not scene.accepts_move(start, end)
    assert scene.accepts_move(start, (0.625, 1, 0.375))
    assert not scene.accepts_move(start, (0.625, 1.25, 0.375))
    point = scene.wall_slide(start, end)
    assert point == (0.375, 1, 0.625)
    assert scene.accepts_move(point, start)
    assert valid_return(scene, point, scene.ground_correction(point))


@pytest.mark.parametrize("x, expected", [(0.504, True), (0.506, False), (0.508, True)])
def test_wall_slide_requires_a_reversible_centimetre_correction(x, expected):
    """Reject a projected step if its correction cannot return to the saved side."""
    x = wire_height(x)
    start, end = (x, 1, 0.25), (0.375, 1, 0.375)
    walls = plane(wire_height(0.506), 0.5, 2) + plane(0.45, 0.5, 2)
    scene = scene_with_wall(2, 2, [100] * 4, start, walls)
    projected = (x, 1, 0.375)
    assert not scene.accepts_move(start, end)
    assert scene.accepts_move(start, projected) and scene.accepts_move(projected, start)
    corrected = tuple(wire_height(value / 100) for value in scene.ground_correction(projected))
    assert scene.accepts_move(projected, corrected)
    assert scene.accepts_move(corrected, projected) is expected
    assert scene.wall_slide(start, end) == (projected if expected else None)


@pytest.mark.parametrize("x, requested_x, centimetre", [(0.001, -0.01, 0), (0.999, 1.01, 99)])
def test_wall_slide_keeps_short_steps_inside_the_outer_boundary(x, requested_x, centimetre):
    """Keep the allowed component while a short outward diagonal touches the map edge."""
    low = struct.pack("<IBBHH", 0, 1, 0, 100, 50)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 1, 4, 2, 2) + low * 4)
    start = (wire_height(x), 1, 0.25)
    scene = Scene(7, start, ground=ground, require_ground_contact=True)
    end = (requested_x, 1, 0.256)
    assert not scene.accepts_move(start, end)
    projected = scene.wall_slide(start, end)
    assert projected == (start[0], 1, end[2])
    correction = scene.ground_correction(projected)
    assert correction == (centimetre, 100, 26)
    assert valid_return(scene, projected, correction)
    corner = (start[0], 1, wire_height(0.999))
    assert scene.wall_slide(corner, (requested_x, 1, 1.01)) is None


@pytest.mark.parametrize("x, expected", [(0.506, 50), (0.508, 51)])
def test_ground_correction_keeps_the_nearest_walkable_centimetre_on_the_same_side(x, expected):
    """A centimetre of rounding cannot carry the actor across a thin obstacle."""
    start = (wire_height(x), 1, 0.25)
    scene = scene_with_wall(2, 1, [100, 100], start, plane(0.507, 0.5, 2))
    correction = scene.ground_correction(start)
    assert correction == (expected, 100, 25)
    restored = tuple(wire_height(value / 100) for value in correction)
    assert scene.accepts_move(start, restored)
    assert scene.accepts_move(restored, start)
    assert valid_return(scene, start, correction)


@pytest.mark.parametrize("upper, expected", [(0.507, None), (0.52, (51, 100, 25))])
def test_position_correction_does_not_leave_the_saved_wall_corridor(upper, expected):
    """Send the checked correction only when the corridor contains a representable coordinate.

    Args:
        upper: Upper wall coordinate bounding the corridor.
        expected: Safe centimetre correction, or None when none fits.
    """
    start = (wire_height(0.506), 1.0, 0.25)
    walls = plane(wire_height(0.505), 0.5, 2) + plane(wire_height(upper), 0.5, 2)
    scene = scene_with_wall(2, 1, [100, 100], start, walls)
    assert scene.accepts_entry_position(start, scene.ground_profile)
    assert scene.accepts_move(start, (start[0], 1, 0.375))
    handler = Mock(scene=scene, position=start, practice_aircraft=None, scene_acknowledged=True, role_id=1)
    assert GameHandler.send_position_correction(handler) == expected
    assert handler.position == start
    if expected is None:
        handler.reply.assert_not_called()
    else:
        assert valid_return(scene, start, expected)
        handler.reply.assert_called_once()


@pytest.mark.parametrize("upper, allowed", [(0.507, False), (0.52, True)])
def test_stuck_saves_only_a_point_with_a_checked_correction(tmp_path, upper, allowed):
    """Keep the old position when the recovery point cannot be safely corrected.

    Args:
        tmp_path: Isolated world database and restart location.
        upper: Upper wall coordinate bounding the recovery corridor.
        allowed: Whether the recovery point admits a centimetre correction.
    """
    spawn = (0.25, 1, 0.25)
    safe = (wire_height(0.506), 1, 0.25)
    walls = plane(wire_height(0.505), 0.5, 2) + plane(wire_height(upper), 0.5, 2)
    scene = replace(scene_with_wall(2, 1, [100, 100], spawn, walls), recovery_point=safe)
    assert scene.accepts_entry_position(safe, scene.ground_profile)
    assert valid_return(scene, safe, scene.ground_correction(safe)) is allowed
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "world.sqlite3"
    with harness.serve(scene) as (web, game):
        web.clock = lambda: 1000
        role = game.create_role("local", "RecoveryCheck", {2: 0, 3: 1}, [])
        restored = game.recover_stuck("local", RecoveryCast(role["id"], scene, spawn))
        assert (restored is not None) is allowed
        saved = game.role("local", role["id"])
        assert tuple(saved[k] for k in "xyz") == (safe if allowed else spawn)
        if not allowed:
            assert saved == role
    with harness.serve(scene) as (web, game):
        web.clock = lambda: 1000
        assert game.role("local", role["id"]) == saved


@pytest.mark.parametrize("blocked", [False, True])
def test_safe_point_requires_an_exit_that_does_not_cross_a_wall(blocked):
    """A supported point cannot serve as recovery if its only exit crosses an obstacle."""
    start = (0.25, 1, 0.25)
    wall = plane(0.5, 0.5, 2, z0=0 if blocked else 0.375)
    scene = scene_with_wall(2, 1, [100, 100], start, wall)
    report = inspect_point(scene, start, catalog=True)
    assert report["restorable"] and report["valid_return"]
    assert report["round_trip_steps"] == ([] if blocked else ["+x"])
    configured = replace(scene, safe_point_fallback=start)
    if blocked:
        with pytest.raises(ValueError):
            resolve_recovery_points(None, [configured])
    else:
        (resolved,) = resolve_recovery_points(None, [configured])
        assert resolved.recovery_point == start


@pytest.mark.parametrize("blocked", [False, True])
def test_objective_subdivision_does_not_split_a_wall_crossing_into_valid_segments(blocked):
    """A wall at a substep boundary still blocks a distant position objective."""
    start, target = (0.25, 1, 0.25), (1.75, 1, 0.25)
    wall = plane(0.625, 0.5, 2, z0=0 if blocked else 0.375)
    scene = scene_with_wall(4, 1, [100] * 4, start, wall)
    assert scene.reaches_objective(start, MissionArea(target, 2)) is not blocked


@pytest.mark.parametrize("blocked", [False, True])
def test_recovery_exit_uses_the_position_sent_in_the_correction(blocked):
    """Reject an exit which crosses a wall after centimetre rounding.

    Args:
        blocked: Whether the correction shifts the client into the wall's path.
    """
    z = 0.246 if blocked else 0.244
    start, target = (0.25, 1.0, z), (0.75, 1.0, z)
    scene = scene_with_wall(2, 1, [100, 100], start, plane(0.5, 0.5, 2, z0=z + 0.001))
    assert scene.accepts_move(start, target)
    corrected = tuple(wire_height(value / 100) for value in scene.ground_correction(start))
    wire_target = (wire_height(corrected[0] + 0.5), corrected[1], corrected[2])
    assert scene.accepts_move(corrected, wire_target) is not blocked
    report = inspect_point(scene, start, catalog=False)
    assert report["restorable"] and report["valid_return"]
    assert report["round_trip_steps"] == ([] if blocked else ["+x"])
    configured = replace(scene, safe_point_fallback=start)
    if blocked:
        with pytest.raises(ValueError, match="safe_point_fallback"):
            resolve_recovery_points(None, [configured])
    else:
        (resolved,) = resolve_recovery_points(None, [configured])
        assert resolved.recovery_point == start
