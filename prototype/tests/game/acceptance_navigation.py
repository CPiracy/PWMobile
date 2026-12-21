"""Plan grounded walking segments for repeatable local acceptance scenarios."""

import heapq
import math


def route_to(scene, start, area):
    """Find a cardinal cell route whose final point reaches the objective.

    Args:
        scene: Scene with its mounted terrain and obstacle checks.
        start: Last confirmed character position.
        area: Objective with a position and contact radius.

    Returns:
        Ordered grounded cell centers, excluding the starting position.

    Raises:
        AssertionError: No checked movement route reaches the objective.
    """
    if scene.reaches_objective(start, area, inclusive=False):
        return []
    ground = scene.ground
    step = ground.step
    origin = ground.cell_at(start[0], start[2])
    queue, distance, previous = [], {}, {}

    def enqueue(point, parent, length):
        """Retain the shortest known path to an accepted surface point."""
        if length >= distance.get(point, math.inf):
            return
        distance[point], previous[point] = length, parent
        heuristic = max(0, math.dist(point, area.position) - area.radius)
        heapq.heappush(queue, (length + heuristic, length, point))

    def neighbors(ix, iz):
        """Yield the base surfaces of one navigation cell."""
        x, z = (ix + 0.5) * step, (iz + 0.5) * step
        for y in ground.surfaces_at(x, z):
            yield x, y, z

    for dx, dz in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
        for point in neighbors(origin[0] + dx, origin[1] + dz):
            if abs(point[1] - start[1]) <= step and scene.accepts_move(start, point):
                enqueue(point, None, math.dist(start, point))
    while queue and len(distance) <= 150_000:
        _, length, point = heapq.heappop(queue)
        if length != distance[point]:
            continue
        if scene.reaches_objective(point, area, inclusive=False):
            route = []
            while point is not None:
                route.append(point)
                point = previous[point]
            return list(reversed(route))
        ix, iz = ground.cell_at(point[0], point[2])
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            for candidate in neighbors(ix + dx, iz + dz):
                if abs(candidate[1] - point[1]) <= step and scene.accepts_move(point, candidate):
                    enqueue(candidate, point, length + math.dist(point, candidate))
    raise AssertionError(f"No accepted route in scene {scene.class_id}: {start} -> {area}")
