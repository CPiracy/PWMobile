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
        The contact interval, edge contacts, projected area and scaled
        endpoint height errors, or None for a face without contact.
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
    return interval, contacts, area, errors


def _crosses_triangle(face, start, end):
    """Check a transverse segment crossing of a closed nondegenerate triangle.

    Use exact arithmetic to distinguish contact with the actual triangle from
    contact with its bounding box. Movement starting on the plane or remaining
    in it may leave the wall or travel along it; arrival at the wall is blocked
    so a crossing cannot be split into two ordinary moves.

    Args:
        face: Three world-space obstacle vertices.
        start: Exact starting coordinate.
        end: Exact destination coordinate.
    Returns:
        Whether the segment reaches or crosses this obstacle after its start.
    """
    a, b, c = (tuple(map(Fraction, vertex)) for vertex in face)
    u = tuple(q - p for p, q in zip(a, b))
    v = tuple(q - p for p, q in zip(a, c))
    normal = (
        u[1] * v[2] - u[2] * v[1],
        u[2] * v[0] - u[0] * v[2],
        u[0] * v[1] - u[1] * v[0],
    )
    axis = max(range(3), key=lambda index: abs(normal[index]))
    if normal[axis] == 0:
        return False
    first, last = (
        sum(n * (coordinate - origin) for n, coordinate, origin in zip(normal, point, a)) for point in (start, end)
    )
    if first == 0 or first * last > 0:
        return False
    parameter = first / (first - last)
    point = tuple(p + parameter * (q - p) for p, q in zip(start, end))
    i, j = (axis + 1) % 3, (axis + 2) % 3
    for p, q in ((a, b), (b, c), (c, a)):
        area = (q[i] - p[i]) * (point[j] - p[j]) - (q[j] - p[j]) * (point[i] - p[i])
        if area * normal[axis] < 0:
            return False
    return True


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


def supports_mesh_move(
    triangles, start, end, *, height_tolerance, reference_heights=(None, None), require_descent=False
):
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
        require_descent: Require a unique supporting height at each end and a lower finish.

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
    supports = (set(), set()) if require_descent else None
    faces = []
    shared_edges = defaultdict(list)
    for vertices in triangles:
        if not all(math.isfinite(value) for vertex in vertices for value in vertex):
            continue
        face = tuple(tuple(map(Fraction, vertex)) for vertex in vertices)
        contact = _face_contact(face, start, end, tolerance)
        if contact is None:
            continue
        interval, edges, area, errors = contact
        index = len(faces)
        faces.append((interval, edges))
        if supports is not None:
            for endpoint, point in enumerate((start, end)):
                if interval[endpoint] == endpoint:
                    supports[endpoint].add(point[1] - errors[endpoint] / area)
        for edge, crossing in edges.items():
            shared_edges[edge].append((index, crossing))
        for endpoint, reference in enumerate(references):
            if interval[endpoint] == endpoint and (
                reference is None or _face_contact(face, reference, reference, tolerance) is not None
            ):
                reference_matches[endpoint] = True

    if not all(reference_matches):
        return False
    if supports is not None:
        origin, destination = supports
        if len(origin) != 1 or len(destination) != 1 or min(origin) <= min(destination):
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
    def _tile_ranges(points):
        """Return the four-unit column and row ranges containing these points."""
        x, _, z = zip(*points)
        return (
            range(math.floor(min(x) / 4), math.floor(max(x) / 4) + 1),
            range(math.floor(min(z) / 4), math.floor(max(z) / 4) + 1),
        )

    @classmethod
    def _tiles(cls, points):
        """Yield overlapping four-unit tiles for a local segment or triangle."""
        columns, rows = cls._tile_ranges(points)
        if len(columns) * len(rows) > 4096:
            raise ValueError("Ground mesh span too large")
        for column in columns:
            for row in rows:
                yield column, row

    def crosses_obstacle(self, start, end):
        """Check whether a segment reaches or crosses an actual obstacle face.

        Args:
            start: Last confirmed position.
            end: Proposed position.
        Returns:
            Whether a transverse obstacle intersection occurs after the start.
        """
        if not self.obstacles:
            return False
        columns, rows = self._tile_ranges((start, end))
        if len(columns) * len(rows) > 4096:
            tiles = ((column, row) for column, row in self.obstacles if column in columns and row in rows)
        else:
            tiles = ((column, row) for column in columns for row in rows)
        candidates = {face for tile in tiles for face in self.obstacles.get(tile, ())}
        bounds = tuple(sorted((a, b)) for a, b in zip(start, end))
        exact = None
        for face in candidates:
            if any(
                min(p[i] for p in face) > high or max(p[i] for p in face) < low for i, (low, high) in enumerate(bounds)
            ):
                continue
            if exact is None:
                exact = tuple(map(Fraction, start)), tuple(map(Fraction, end))
            if _crosses_triangle(face, *exact):
                return True
        return False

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

        Only a continuous downhill surface may extend the vertical step.
        The extra drop is bounded by the largest horizontal displacement.

        Args:
            grid: Base navigation grid for the scene.
            start: Last confirmed position.
            end: Proposed position, or start for a saved point.

        Returns:
            Whether the local mesh continuously supports the move.
        """
        horizontal = max(abs(start[0] - end[0]), abs(start[2] - end[2]))
        descent = start[1] - end[1]
        if horizontal > grid.step or not -grid.step <= descent <= grid.step + horizontal:
            return False
        limit = grid.mesh_height_limit(start, end)
        if limit is None or (math.isfinite(limit) and not self._clear_underpass(start, end, grid.step, limit)):
            return False
        if self.crosses_obstacle(start, end):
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
        return supports_mesh_move(
            candidates,
            start,
            end,
            height_tolerance=grid.step,
            reference_heights=references,
            require_descent=descent > grid.step,
        )
