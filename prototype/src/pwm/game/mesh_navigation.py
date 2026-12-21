"""Check continuous walking support on an oriented world-space triangle mesh."""

import math
from collections import defaultdict
from fractions import Fraction
from itertools import pairwise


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


def _connected_faces(faces, shared_edges, parameter):
    """Find one unambiguous group of faces supporting a segment position.

    Args:
        faces: Contact intervals and edge crossings for each supporting face.
        shared_edges: Faces indexed by their exact shared 3D edges.
        parameter: Exact position along the segment.

    Returns:
        Face indices if all active supports are connected at that point, otherwise an empty set.
    """
    candidates = {index for index, (interval, _) in enumerate(faces) if interval[0] <= parameter <= interval[1]}
    if not candidates:
        return set()
    connected = {next(iter(candidates))}
    pending = list(connected)
    for index in pending:
        for edge, (left, right) in faces[index][1].items():
            if left <= parameter <= right:
                for neighbor, (next_left, next_right) in shared_edges[edge]:
                    if neighbor not in connected and next_left <= parameter <= next_right:
                        connected.add(neighbor)
                        pending.append(neighbor)
    return connected if connected == candidates else set()


def supports_mesh_move(triangles, start, end, *, height_tolerance, reference_heights=(None, None)):
    """Check that a straight move stays supported by edge-connected upward-facing faces.

    Each candidate face must support the segment within the supplied vertical
    tolerance. A transition is possible only at the traversed common 3D edge.
    The active faces only change at contact boundaries. Check every boundary
    and each open interval between them for one connected support. This
    rejects unrelated surfaces crossing an otherwise continuous path even
    when both endpoints have a unique floor.

    Args:
        triangles: Iterable of oriented triples of finite world-space XYZ vertices.
        start: Movement origin in world coordinates.
        end: Movement destination in world coordinates.
        height_tolerance: Finite nonnegative maximum vertical error from a face.
        reference_heights: Optional base-surface heights at the origin and destination.
            A chosen endpoint face must support the corresponding height at the same XZ.

    Returns:
        Whether continuous supported contact covers the entire movement segment.
    """
    if not math.isfinite(height_tolerance) or height_tolerance < 0 or not all(map(math.isfinite, (*start, *end))):
        return False
    if len(reference_heights) != 2 or any(
        height is not None and not math.isfinite(height) for height in reference_heights
    ):
        return False
    start, end = tuple(map(Fraction, start)), tuple(map(Fraction, end))
    tolerance = Fraction(height_tolerance)
    references = tuple(
        None if height is None else (point[0], Fraction(height), point[2])
        for point, height in zip((start, end), reference_heights)
    )
    reference_matches = [False, False]
    faces = []
    shared_edges = defaultdict(list)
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
        for endpoint, reference in enumerate(references):
            if interval[endpoint] == endpoint and (
                reference is None or _face_contact(face, reference, reference, tolerance) is not None
            ):
                reference_matches[endpoint] = True

    if not all(reference_matches):
        return False
    boundaries = sorted({value for interval, _ in faces for value in interval})
    return all(_connected_faces(faces, shared_edges, t) for t in boundaries) and all(
        _connected_faces(faces, shared_edges, (left + right) / 2) for left, right in pairwise(boundaries)
    )


class GroundMesh:
    """Index additional walkable faces for a single scene."""

    def __init__(self, data, scene_class, *, additional=()):
        """Validate local mesh parts and jointly bucket their faces by location.

        Args:
            data: Local JSON object containing oriented world-space triangles.
            scene_class: Expected owner of each mesh part.
            additional: Additional JSON objects for the same scene. A part may
                contain only obstacles, but the complete mesh needs a walkable face.

        Raises:
            ValueError: A part is invalid or belongs to a different map.
        """
        self.tiles = defaultdict(list)
        self.obstacles = defaultdict(list)
        for part in (data, *additional):
            if (
                not isinstance(part, dict)
                or type(part.get("scene_class")) is not int
                or part["scene_class"] != scene_class
            ):
                raise ValueError("Ground mesh scene mismatch")
            if not isinstance(part.get("triangles"), list) or not part["triangles"]:
                raise ValueError("Missing ground mesh triangles")
            for vertices in part["triangles"]:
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
                index = self.tiles if _projected_area(*vertices) > 0 else self.obstacles
                face = tuple(tuple(vertex) for vertex in vertices)
                for tile in self._tiles(face):
                    index[tile].append(face)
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

    def _clear_underpass(self, start, end, step, limit):
        """Require a continuous roof and no intersecting wall bounds.

        Args:
            start: Last confirmed position.
            end: Proposed position.
            step: Grid height tolerance.
            limit: Highest mapped roof over this segment.

        Returns:
            Whether the collision mesh distinguishes the lower passage.
        """
        roof = set()
        for tile in self._tiles((start, end)):
            for face in self.obstacles.get(tile, ()):
                if any(
                    min(p[i] for p in face) > max(start[i], end[i]) or max(p[i] for p in face) < min(start[i], end[i])
                    for i in (0, 2)
                ):
                    continue
                bottom = min(p[1] for p in face)
                if bottom > max(start[1], end[1]) + 2 * step:
                    if _projected_area(*face) < 0 and max(p[1] for p in face) <= limit:
                        roof.add(tuple(reversed(face)))
                elif max(p[1] for p in face) >= min(start[1], end[1]) - step:
                    return False
        if not roof:
            return False
        clearance = max(p[1] for face in roof for p in face) - min(start[1], end[1])
        return supports_mesh_move(roof, start, end, height_tolerance=clearance)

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
        limit = grid.mesh_height_limit(start, end)
        if limit is None or (math.isfinite(limit) and not self._clear_underpass(start, end, grid.step, limit)):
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
        references = tuple(
            grid.base_surface(point[0], point[2]) if grid.on_surface(point) else None for point in (start, end)
        )
        return supports_mesh_move(candidates, start, end, height_tolerance=grid.step, reference_heights=references)
