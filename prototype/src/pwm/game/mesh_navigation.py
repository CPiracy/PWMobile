"""Check continuous walking support on an oriented world-space triangle mesh."""

import math
from collections import defaultdict
from fractions import Fraction
from heapq import heappop, heappush


def _projected_area(a, b, point):
    """Return the signed doubled XZ area, positive for an upward-facing triangle."""
    return (b[2] - a[2]) * (point[0] - a[0]) - (b[0] - a[0]) * (point[2] - a[2])


def _clip(inequalities):
    """Intersect the closed segment parameters where each linear expression is nonnegative.

    Args:
        inequalities: Pairs of expression values at parameters zero and one.

    Returns:
        The inclusive parameter interval, or None when no common interval exists.
    """
    left, right = Fraction(0), Fraction(1)
    for first, last in inequalities:
        if first < 0 and last < 0:
            return None
        if first < 0:
            left = max(left, first / (first - last))
        elif last < 0:
            right = min(right, first / (first - last))
        if left > right:
            return None
    return left, right


def _face_contact(face, start, end, tolerance):
    """Clip a segment to an upward face and find its contact with each full edge.

    The barycentric weights and signed height error are linear along a segment.
    Exact rational arithmetic keeps independently evaluated shared edges consistent
    with no geometric epsilon that could bridge a gap.

    Args:
        face: Three oriented world-space vertices.
        start: Exact starting coordinate.
        end: Exact destination coordinate.
        tolerance: Maximum permitted vertical offset from the face.

    Returns:
        A supported parameter interval and edge contact intervals, or None.
    """
    a, b, c = face
    area = _projected_area(a, b, c)
    if area <= 0:
        return None
    edges = ((b, c), (c, a), (a, b))
    weights = tuple((_projected_area(*edge, start), _projected_area(*edge, end)) for edge in edges)
    errors = tuple(
        point[1] * area - sum(vertex[1] * weight[index] for vertex, weight in zip(face, weights))
        for index, point in enumerate((start, end))
    )
    limit = tolerance * area
    interval = _clip((*weights, tuple(limit + error for error in errors), tuple(limit - error for error in errors)))
    if interval is None:
        return None
    contacts = {}
    for edge, (first, last) in zip(edges, weights):
        if first == last:
            if first == 0:
                contacts[tuple(sorted(edge))] = interval
        else:
            parameter = first / (first - last)
            if interval[0] <= parameter <= interval[1]:
                contacts[tuple(sorted(edge))] = (parameter, parameter)
    return interval, contacts


def supports_mesh_move(triangles, start, end, *, height_tolerance):
    """Check that a straight move stays supported by edge-connected upward-facing faces.

    Each candidate face must support the segment within the supplied vertical
    tolerance. A transition is possible only at the traversed common 3D edge.
    Reachability proceeds in increasing segment parameter order so disconnected
    overlaps, gaps, vertical walls and downward-facing ceilings cannot supply
    contact. Exact vertex coordinates identify edges; callers should supply a
    bounded local set of triangles with consistent world-space coordinates.

    Args:
        triangles: Iterable of oriented triples of finite world-space XYZ vertices.
        start: Movement origin in world coordinates.
        end: Movement destination in world coordinates.
        height_tolerance: Finite nonnegative maximum vertical error from a face.

    Returns:
        Whether continuous supported contact covers the entire movement segment.
    """
    if not math.isfinite(height_tolerance) or height_tolerance < 0 or not all(map(math.isfinite, (*start, *end))):
        return False
    start, end = tuple(map(Fraction, start)), tuple(map(Fraction, end))
    tolerance = Fraction(height_tolerance)
    faces = []
    shared_edges = defaultdict(list)
    frontier = []
    reachable = {}
    for vertices in triangles:
        if not all(math.isfinite(value) for vertex in vertices for value in vertex):
            continue
        face = tuple(tuple(map(Fraction, vertex)) for vertex in vertices)
        contact = _face_contact(face, start, end, tolerance)
        if contact is None:
            continue
        interval, edges = contact
        index = len(faces)
        faces.append(contact)
        for edge, crossing in edges.items():
            shared_edges[edge].append((index, crossing))
        if interval[0] == 0:
            reachable[index] = interval[0]
            heappush(frontier, (interval[0], index))

    while frontier:
        parameter, index = heappop(frontier)
        if parameter != reachable[index]:
            continue
        interval, edges = faces[index]
        if interval[1] == 1:
            return True
        for edge, (left, right) in edges.items():
            for neighbor, (next_left, next_right) in shared_edges[edge]:
                crossing = max(parameter, left, next_left)
                if crossing > min(right, next_right) or crossing >= reachable.get(neighbor, math.inf):
                    continue
                reachable[neighbor] = crossing
                heappush(frontier, (crossing, neighbor))
    return False


class GroundMesh:
    """Index additional walkable faces for a single scene."""

    def __init__(self, data, scene_class):
        """Validate an explicit mesh snapshot and bucket its faces by location.

        Args:
            data: Local JSON object containing oriented world-space triangles.
            scene_class: Expected owner of the mesh.

        Raises:
            ValueError: The snapshot is invalid or belongs to a different map.
        """
        if not isinstance(data, dict) or type(data.get("scene_class")) is not int or data["scene_class"] != scene_class:
            raise ValueError("Ground mesh scene mismatch")
        if not isinstance(data.get("triangles"), list) or not data["triangles"]:
            raise ValueError("Missing ground mesh triangles")
        self.tiles = defaultdict(list)
        for vertices in data["triangles"]:
            if (
                not isinstance(vertices, list)
                or len(vertices) != 3
                or not all(
                    isinstance(point, list)
                    and len(point) == 3
                    and all(type(value) in (float, int) and abs(value) <= 1e7 for value in point)
                    for point in vertices
                )
            ):
                raise ValueError("Invalid ground mesh triangle")
            if _projected_area(*vertices) <= 0:
                continue
            face = tuple(tuple(vertex) for vertex in vertices)
            for tile in self._tiles(face):
                self.tiles[tile].append(face)
        if not self.tiles:
            raise ValueError("No upward-facing ground mesh triangles")

    @staticmethod
    def _tiles(points):
        """Yield overlapping four-unit tiles for a local segment or triangle."""
        x, _, z = zip(*points)
        columns = range(math.floor(min(x) / 4), math.floor(max(x) / 4) + 1)
        rows = range(math.floor(min(z) / 4), math.floor(max(z) / 4) + 1)
        if len(columns) * len(rows) > 4096:
            raise ValueError("Ground mesh span too large")
        for column in columns:
            for row in rows:
                yield column, row

    def supports(self, grid, start, end):
        """Check short moves over unambiguous terrain only.

        Args:
            grid: Base navigation grid for the scene.
            start: Last confirmed position.
            end: Proposed position, or start for a saved point.

        Returns:
            Whether the local mesh continuously supports the move.
        """
        if any(abs(a - b) > grid.step for a, b in zip(start, end)):
            return False
        if not grid.has_simple_ground(start, end):
            return False
        faces = set()
        for tile in self._tiles((start, end)):
            faces.update(self.tiles.get(tile, ()))
        if not faces:
            return False
        candidates = (
            face
            for face in faces
            if all(
                min(p[i] for p in face) <= max(start[i], end[i]) and max(p[i] for p in face) >= min(start[i], end[i])
                for i in (0, 2)
            )
        )
        return supports_mesh_move(candidates, start, end, height_tolerance=grid.step)
