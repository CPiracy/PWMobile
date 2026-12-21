import math
import struct
import unittest

import pytest

from pwm.game.mesh_navigation import GroundMesh, supports_mesh_move
from pwm.game.navigation import PoleGrid


def strip(left, right, left_y=0.0, right_y=0.0):
    """Build two upward-facing triangles over a single strip."""
    a, b = (left, left_y, 0), (left, left_y, 1)
    c, d = (right, right_y, 1), (right, right_y, 0)
    return ((a, b, c), (a, c, d))


class MeshNavigationTest(unittest.TestCase):
    def test_move_crosses_shared_edges_and_a_continuous_slope(self):
        """Traverse a planar incline through adjacent faces in either direction."""
        faces = strip(0, 1, 0, 3) + strip(1, 2, 3, 6)
        start, end = (0.25, 0.75, 0.25), (1.75, 5.25, 0.75)
        for a, b in ((start, end), (end, start)):
            with self.subTest(start=a):
                self.assertTrue(supports_mesh_move(faces, a, b, height_tolerance=0.1))

    def test_move_requires_height_contact_throughout_the_segment(self):
        """Reject crossing an intermediate peak beyond the tolerance at equal endpoint heights."""
        faces = strip(0, 1, 0, 2) + strip(1, 2, 2, 0)
        start, end = (0.25, 0.5, 0.5), (1.75, 0.5, 0.5)
        self.assertFalse(supports_mesh_move(faces, start, end, height_tolerance=0.1))
        self.assertFalse(supports_mesh_move(strip(0, 2), (0.25, 0, 0.5), (1.75, 0.2, 0.5), height_tolerance=0.1))

    def test_move_does_not_cross_gaps_or_disconnected_overlaps(self):
        """Demand a shared three-dimensional edge instead of projected coverage alone."""
        start, end = (0.25, 0, 0.5), (1.75, 0, 0.5)
        cases = (
            strip(0, 1) + strip(1.00001, 2),
            strip(0, 1.2) + strip(0.8, 2),
            strip(0, 1) + strip(1, 2, 0.01, 0.01),
        )
        for faces in cases:
            with self.subTest(faces=faces):
                self.assertFalse(supports_mesh_move(faces, start, end, height_tolerance=0.1))

    def test_move_rejects_vertex_only_contact(self):
        """A shared vertex cannot connect two independent surface triangles."""
        faces = (((0, 0, 0), (0, 0, 1), (1, 0, 0.5)), ((1, 0, 0.5), (2, 0, 1), (2, 0, 0)))
        self.assertFalse(supports_mesh_move(faces, (0.25, 0, 0.5), (1.75, 0, 0.5), height_tolerance=0.1))

    def test_move_accepts_travel_on_an_edge_and_exactly_at_a_joint(self):
        """Keep contact along a shared edge and at either joint endpoint."""
        faces = strip(0, 1) + strip(1, 2)
        for start, end in (((1, 0, 0), (1, 0, 1)), ((0, 0, 0), (2, 0, 1)), ((0, 0, 0), (1, 0, 1))):
            with self.subTest(start=start, end=end):
                self.assertTrue(supports_mesh_move(faces, start, end, height_tolerance=0.1))

    def test_move_xz_overlap_cannot_switch_surfaces_without_touching_shared_edge(self):
        """An upward fold with projected overlap must not connect away from its actual common edge."""
        base = ((0, 0, 0), (0, 0, 2), (2, 0, 0))
        folded = ((0, 0, 0), (0, 0, 2), (2, 2, 2))
        self.assertFalse(supports_mesh_move((base, folded), (0.8, 0, 0.1), (0.8, 0.8, 1.9), height_tolerance=0.5))

    def test_move_rejects_ceiling_wall_and_absent_surfaces(self):
        """Only a surface whose normal has an upward component can support walking."""
        ceiling = tuple(tuple(reversed(face)) for face in strip(0, 2))
        wall = (((0, 0, 0), (0, 1, 0), (0, 1, 2)),)
        for faces in (ceiling, wall, ()):
            with self.subTest(faces=faces):
                self.assertFalse(supports_mesh_move(faces, (0, 0, 0.25), (0, 0, 0.75), height_tolerance=0.1))

    def test_move_includes_the_height_limit_without_extending_it(self):
        """Accept the exact vertical limit and reject its next floating-point value."""
        faces = strip(0, 1)
        for height, allowed in ((0.5, True), (math.nextafter(0.5, math.inf), False)):
            with self.subTest(height=height):
                self.assertEqual(
                    supports_mesh_move(faces, (0.25, height, 0.25), (0.75, height, 0.75), height_tolerance=0.5),
                    allowed,
                )

    def test_move_rejects_invalid_coordinates_and_tolerances(self):
        """Reject nonfinite and negative geometry inputs before considering support."""
        faces = strip(0, 1)
        for start, tolerance in (
            ((float("nan"), 0, 0.25), 0.1),
            ((0.25, 0, 0.25), float("inf")),
            ((0.25, 0, 0.25), -0.1),
        ):
            with self.subTest(start=start, tolerance=tolerance):
                self.assertFalse(supports_mesh_move(faces, start, (0.75, 0, 0.75), height_tolerance=tolerance))


def test_mesh_overlay_requires_simple_ground_and_matching_map():
    """Reject holes, conditional cells, wrong maps and steps beyond one cell."""
    data = {"scene_class": 7, "triangles": [[list(v) for v in face] for face in strip(0, 1)]}
    with pytest.raises(ValueError, match="scene mismatch"):
        GroundMesh(data, 8)
    mesh = GroundMesh(data, 7)
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10, 2, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 0, 0)
    start, end = (0.25, 0, 0.25), (0.75, 0, 0.25)
    grid = PoleGrid(header + floor * 2)
    assert mesh.supports(grid, start, end)
    assert not mesh.supports(grid, start, (0.76, 0, 0.25))
    grid.region_cells.add((3, 1))
    assert not mesh.supports(grid, start, end)
    for cell in (struct.pack("<IBB", 0, 0, 0), struct.pack("<IBBHHHH", 0, 1, 1, 10, 0, 50, 20)):
        assert not mesh.supports(PoleGrid(header + floor + cell), start, end)


def test_ground_mesh_does_not_allow_a_vertical_switch_between_exact_floors():
    """Two independent supports at the same XZ cannot authorize a vertical grounded move."""
    from pwm.game.global_game import Scene
    from pwm.game.navigation import wire_height

    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 4, 2, 1)
    cells = struct.pack("<IBBHHHH", 0, 2, 0, 100, 0, 140, 120) * 2
    grid = PoleGrid(header + cells)
    faces = strip(0, 1, 1, 1) + strip(0, 1, 1.4, 1.4)
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in faces]}, 7)
    lower, upper = (0.25, 1.0, 0.25), (0.25, wire_height(1.4), 0.25)
    scene = Scene(7, lower, ground=grid, ground_mesh=mesh, require_ground_contact=True)
    for start, end in ((lower, upper), (upper, lower)):
        assert scene.accepts_saved_position(start, scene.ground_profile)
        assert not scene.accepts_move(start, end)
        neighbor = (0.625, start[1], start[2])
        assert scene.accepts_move(start, neighbor)
        assert scene.accepts_move(neighbor, start)


def test_ground_move_can_reach_an_upper_step_from_an_adjacent_single_floor():
    """Keep a connected incline walkable near the boundary of a layered cell."""
    from pwm.game.global_game import Scene
    from pwm.game.navigation import wire_height

    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 4, 2, 1)
    single = struct.pack("<IBBHH", 0, 1, 0, 120, 0)
    layered = struct.pack("<IBBHHHH", 0, 2, 0, 100, 0, 160, 140)
    grid = PoleGrid(header + single + layered)
    faces = strip(0, 1, 0.85, 1.65)
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in faces]}, 7)
    lower, upper = (0.4375, wire_height(1.2), 0.25), (0.9375, wire_height(1.6), 0.25)
    scene = Scene(7, lower, ground=grid, ground_mesh=mesh, require_ground_contact=True)
    for start, end, references in ((lower, upper, (1.2, 1.6)), (upper, lower, (1.6, 1.2))):
        assert supports_mesh_move(faces, start, end, height_tolerance=grid.step, reference_heights=references)
        assert scene.accepts_move(start, end)
        assert scene.accepts_saved_position(end, scene.ground_profile)


def test_mesh_overlay_rejects_switch_between_disconnected_levels_across_short_steps():
    """Keep a POLE-supported origin on its own level, even when only the upper mesh is exported."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 0.5, 0.5, 10, 1, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 0, 0)
    grid = PoleGrid(header + floor)
    origin, middle, upper = (0.125, 0, 0.25), (0.25, 0.5, 0.25), (0.375, 1, 0.25)
    assert grid.supports_grounded_move(origin, middle)
    assert not grid.supports_grounded_move(middle, upper)
    upper_faces = strip(0, 0.5, 1, 1)
    for faces in (strip(0, 0.5) + upper_faces, upper_faces, strip(0, 0.5, -0.5, -0.5) + upper_faces):
        data = {"scene_class": 7, "triangles": [[list(v) for v in face] for face in faces]}
        mesh = GroundMesh(data, 7)
        assert not mesh.supports(grid, middle, upper)
        assert not mesh.supports(grid, upper, middle)


def test_mesh_move_rejects_endpoint_with_two_unrelated_mesh_supports():
    """A position in two height tolerance bands cannot initiate or terminate an ambiguous handoff."""
    faces = strip(0, 1, 2, 2) + strip(0, 1, 3, 3)
    lower, middle, upper = (0.125, 2, 0.25), (0.25, 2.5, 0.25), (0.375, 3, 0.25)
    for a, b in ((lower, middle), (middle, upper), (middle, lower), (upper, middle)):
        assert not supports_mesh_move(faces, a, b, height_tolerance=0.5)


@pytest.mark.parametrize("lower_intervals", [(200, 150, 1000, 900), (1000, 900, 200, 150)])
@pytest.mark.parametrize("merged_intervals", [(1000, 150, 1500, 1420), (1500, 1420, 1000, 150)])
def test_ground_mesh_underpass_requires_a_clear_lower_path_and_overhead_geometry(lower_intervals, merged_intervals):
    """Follow a terrain strip below a merged column regardless of layer order.

    Args:
        lower_intervals: Ordered ceiling and floor bounds in the first cell.
        merged_intervals: Ordered bounds for the adjacent merged column.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 20, 2, 1)
    lower = struct.pack("<IBBHHHH", 0, 2, 0, *lower_intervals)
    merged = struct.pack("<IBBHHHH", 0, 2, 0, *merged_intervals)
    grid = PoleGrid(header + lower + merged)
    a, b = (0.25, 2, 0.25), (0.625, 2, 0.25)
    floor = strip(0, 1, 2, 2)
    ceiling = ((0, 9, 0), (2, 9, 0), (0, 9, 2))
    wall = ((0.5, 1, 0), (0.5, 3, 0), (0.5, 3, 1))
    low = ((0, 2.4, 0), (2, 2.4, 0), (0, 2.4, 2))

    def overlay(*faces):
        """Create a scene with exactly the supplied collision faces."""
        return GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in faces]}, 7)

    mesh = overlay(*floor, ceiling)
    assert not grid.supports_grounded_move(a, b)
    for start, end in ((a, b), (b, a), (b, b)):
        assert mesh.supports(grid, start, end)
    seam = tuple(tuple(reversed(face)) for face in strip(0, 1, 9, 9))
    slanted = strip(0.5, 0.51, 1, 3)
    for start, end in (((0.25, 2, 0.4), (0.625, 2, 0.4)), ((0.625, 2, 0.4), (0.25, 2, 0.4))):
        assert overlay(*floor, *seam).supports(grid, start, end)
        assert not overlay(*floor, ceiling, *slanted).supports(grid, start, end)
    unrelated_roof = ((0, 50, 0), (2, 50, 0), (0, 50, 2))
    assert not overlay(*floor, unrelated_roof).supports(grid, a, b)
    assert not overlay(*floor).supports(grid, a, b)
    assert not overlay(*floor, ceiling, wall).supports(grid, a, b)
    assert not overlay(*floor, ceiling, low).supports(grid, a, b)
    assert not overlay(*strip(0, 0.45, 2, 2), *strip(0.55, 1, 2, 2), ceiling).supports(grid, a, b)
    assert not mesh.supports(grid, b, (0.625, 2.51, 0.25))
    unrelated_level = overlay(*floor, ceiling, *strip(0, 1, 2.5, 2.5))
    upper_point = (b[0], 2.5, b[2])
    assert not unrelated_level.supports(grid, a, upper_point)
    assert not unrelated_level.supports(grid, upper_point, a)
    near = struct.pack("<IBBHHHH", 0, 2, 0, 200, 150, 270, 230)
    assert not mesh.supports(PoleGrid(header + lower + near), a, b)
    wet = struct.pack("<IBBHHHHHH", 0, 2, 1, 1000, 150, 1500, 1420, 215, 150)
    assert not mesh.supports(PoleGrid(header + lower + wet), a, b)
    grid.region_cells.add((3, 1))
    assert not mesh.supports(grid, a, b)


def test_mesh_accepts_only_a_bounded_descent_on_connected_terrain():
    """Allow a short verified descent without authorizing the corresponding climb."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10, 2, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 100, 0)
    grid = PoleGrid(header + floor * 2)
    faces = strip(0, 1, 3, 0)
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in faces]}, 7)
    start, end = (0.125, 2.625, 0.25), (0.375, 1.875, 0.25)
    assert supports_mesh_move(faces, start, end, height_tolerance=grid.step)
    assert mesh.supports(grid, start, end)
    assert not mesh.supports(grid, end, start)
    assert not mesh.supports(grid, start, (end[0], math.nextafter(end[1], -math.inf), end[2]))


@pytest.mark.parametrize(
    ("faces", "start", "end"),
    [
        (strip(0, 1, 1, 1), (0.125, 1.375, 0.25), (0.375, 0.625, 0.25)),
        (strip(0, 1, 1, 1) + strip(0, 1, 1.75, 1.75), (0.125, 1.75, 0.25), (0.375, 1, 0.25)),
        (strip(0, 1, 1, 1), (0.25, 1.375, 0.25), (0.25, 0.625, 0.25)),
        (strip(0, 0.5, 10, 0), (0.125, 7.5, 0.25), (0.375, 2.5, 0.25)),
    ],
)
def test_mesh_rejects_artificial_or_unbounded_descent(faces, start, end):
    """Keep disconnected floors, flat surfaces and abrupt vertical moves closed.

    Args:
        faces: Synthetic walkable mesh triangles.
        start: Requested start coordinates.
        end: Requested destination coordinates.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10, 2, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 100, 0)
    grid = PoleGrid(header + floor * 2)
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in faces]}, 7)
    assert not mesh.supports(grid, start, end)
    assert not mesh.supports(grid, end, start)
