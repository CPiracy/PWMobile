"""Check that additional downhill support cannot authorize crossing a solid wall."""

import struct

import pytest

from pwm.game.global_game import Scene
from pwm.game.mesh_navigation import GroundMesh
from pwm.game.navigation import PoleGrid, wire_height

FLOOR = (
    ((0, 1.33, 0), (0, 1.33, 0.5), (1, 1.25, 0.5)),
    ((0, 1.33, 0), (1, 1.25, 0.5), (1, 1.25, 0)),
)
CROSSING_WALL = (
    ((0.5, 0.5, 0), (0.5, 2, 0), (0.5, 2, 0.5)),
    ((0.5, 0.5, 0), (0.5, 2, 0.5), (0.5, 0.5, 0.5)),
)
NEIGHBOR_WALL = (
    ((0, 0.5, 0.375), (0, 2, 0.375), (1, 2, 0.375)),
    ((0, 0.5, 0.375), (1, 2, 0.375), (1, 0.5, 0.375)),
)
NEAR_MISS_WALL = (
    ((0.5, 2.5, 0), (0.5, 3, 0), (0.5, 3, 0.5)),
    ((0.5, 2.5, 0), (0.5, 3, 0.5), (0.5, 0.5, 0.5)),
)


@pytest.mark.parametrize(
    "obstacles, start_x, end_x, accepted",
    (
        ((), 0.375, 0.625, True),
        (CROSSING_WALL, 0.375, 0.625, False),
        (NEIGHBOR_WALL, 0.375, 0.625, True),
        (NEAR_MISS_WALL, 0.375, 0.625, True),
        (CROSSING_WALL, 0.25, 0.5, False),
        (CROSSING_WALL, 0.5, 0.75, True),
    ),
)
def test_extended_descent_respects_the_actual_wall_intersection(obstacles, start_x, end_x, accepted):
    """Reject crossing a wall, but allow a nearby wall or departure from its boundary."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 4, 2, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 130, 0)
    grid = PoleGrid(header + floor * 2)
    start = (start_x, wire_height(1.6), 0.25)
    end = (end_x, wire_height(1.0), 0.25)
    triangles = [[list(v) for v in face] for face in FLOOR + obstacles]
    mesh = GroundMesh({"scene_class": 7, "triangles": triangles}, 7)
    scene = Scene(7, start, ground=grid, ground_mesh=mesh, require_ground_contact=True)
    assert grid.step < start[1] - end[1] <= grid.step + abs(end_x - start_x)
    assert not grid.supports_grounded_move(start, end)
    assert scene.accepts_move(start, end) is accepted
    assert not scene.accepts_move(end, start)


def test_departing_from_a_wall_can_move_along_it_or_away_but_not_return_through_it():
    """A pre-existing position on a wall can leave it without permitting a split crossing."""
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in FLOOR + CROSSING_WALL]}, 7)
    on_wall = (0.5, 1.3, 0.25)
    away = (0.75, 1.3, 0.25)
    along = (0.5, 1.3, 0.375)
    assert not mesh.crosses_obstacle(on_wall, away)
    assert mesh.crosses_obstacle(away, on_wall)
    assert not mesh.crosses_obstacle(on_wall, along)
    assert not mesh.crosses_obstacle(along, on_wall)


@pytest.mark.parametrize("mesh_fallback", [False, True])
@pytest.mark.parametrize(
    "obstacles, accepted",
    (((), True), (CROSSING_WALL, False), (NEIGHBOR_WALL, True), (NEAR_MISS_WALL, True)),
)
def test_ordinary_walk_respects_walls_in_both_grid_and_mesh_routes(mesh_fallback, obstacles, accepted):
    """The base-grid route must not bypass an intersecting authored obstacle."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 4, 2, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 130, 0)
    second = struct.pack("<IBBHH", 0, 1, 0, 230, 0) if mesh_fallback else floor
    grid = PoleGrid(header + floor + second)
    start = (0.375, wire_height(1.3), 0.25)
    end = (0.625, wire_height(1.3), 0.25)
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in FLOOR + obstacles]}, 7)
    scene = Scene(7, start, ground=grid, ground_mesh=mesh, require_ground_contact=True)
    assert grid.supports_grounded_move(start, end) is not mesh_fallback
    assert scene.accepts_move(start, end) is accepted
    assert scene.accepts_move(end, start) is accepted


def test_ordinary_walk_can_leave_or_follow_a_wall_but_not_approach_through_it():
    """Permit an old saved position on the wall to move along it or away from it."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 4, 2, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 130, 0)
    grid = PoleGrid(header + floor * 2)
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in FLOOR + CROSSING_WALL]}, 7)
    on_wall = (0.5, 1.3, 0.25)
    away = (0.75, 1.3, 0.25)
    along = (0.5, 1.3, 0.375)
    scene = Scene(7, on_wall, ground=grid, ground_mesh=mesh, require_ground_contact=True)
    assert scene.accepts_move(on_wall, away)
    assert not scene.accepts_move(away, on_wall)
    assert scene.accepts_move(on_wall, along)
    assert scene.accepts_move(along, on_wall)


def test_crosses_obstacle_checks_long_segments_without_expanding_empty_tiles():
    """A distant segment can cross a nearby obstacle but need not enumerate its empty tile rectangle."""
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in FLOOR + CROSSING_WALL]}, 7)
    assert mesh.crosses_obstacle((0, 1.3, 0), (1000, 1.3, 500))
    assert not mesh.crosses_obstacle((10, 1.3, 10), (1000, 1.3, 500))
