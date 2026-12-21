"""Check that recovery diagnostics recognize a uniquely supported exit from a safe point."""

import struct
from dataclasses import replace

import pytest

from pwm.config.recovery import inspect_point, resolve_recovery_points, valid_return
from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid


@pytest.mark.parametrize(
    "spans, valid_count, expected_steps",
    (
        (((30501, 30400), (39954, 39000), (40148, 40000)), 1, ["+x"]),
        (((30490, 30400), (30510, 30505)), 2, []),
        (((30620, 30580), (39954, 39000)), 0, []),
        (((30580, 30540),), 1, []),
    ),
)
def test_recovery_exit_requires_one_reversible_floor(spans, valid_count, expected_steps):
    """Require one reachable floor for a verified exit from the safe point.

    Args:
        spans: Neighboring top and bottom heights in centimetres.
        valid_count: Restorable destinations before applying the entry tolerance.
        expected_steps: Directions permitted by the full recovery check.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 500.0, 2, 1)
    source_cell = struct.pack("<IBBHH", 0, 1, 0, 30500, 30400)
    target_cell = struct.pack("<IBB", 0, len(spans), 0)
    target_cell += b"".join(struct.pack("<HH", *span) for span in spans)
    grid = PoleGrid(header + source_cell + target_cell)
    point = (0.25, 305.0, 0.25)
    scene = Scene(34, point, ground=grid, require_ground_contact=True)
    possible = []
    for height in grid.surfaces_at(0.75, 0.25):
        target = (0.75, height, 0.25)
        if (
            scene.accepts_move(point, target)
            and scene.accepts_move(target, point)
            and scene.accepts_saved_position(target, scene.ground_profile)
            and valid_return(scene, target, scene.ground_correction(target))
        ):
            possible.append(target)
    assert len(possible) == valid_count
    report = inspect_point(scene, point, catalog=True)
    assert report["restorable"] and report["valid_return"]
    assert report["round_trip_steps"] == expected_steps
    configured = replace(scene, safe_point_fallback=point)
    if expected_steps:
        (resolved,) = resolve_recovery_points(None, [configured])
        assert resolved.recovery_point == point
    else:
        with pytest.raises(ValueError):
            resolve_recovery_points(None, [configured])
