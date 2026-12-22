"""Plan grounded walking segments for repeatable local acceptance scenarios."""

import heapq
import math


def route_to(scene, start, area, *, require_step=False):
    """Find a bounded walking route ending at the objective.

    Args:
        scene: Scene with its mounted terrain and obstacle checks.
        start: Last confirmed character position.
        area: Objective with a position and contact radius.
        require_step: Trigger a walking objective even when already in its area.

    Returns:
        Ordered checked positions, excluding the starting position.

    Raises:
        AssertionError: The sampled route could not reach the objective.
    """
    ground = scene.ground
    step = ground.step
    target = tuple(area.position)

    def reached(point):
        """Return a reached point or accept one short final step to the exact objective."""
        if scene.reaches_objective(point, area, inclusive=False):
            return point
        if (
            math.dist(point, target) <= 2 * step
            and scene.accepts_move(point, target)
            and scene.reaches_objective(target, area, inclusive=False)
        ):
            return target
        return None

    end = reached(start)
    if end is not None and end != start:
        return [end]
    if end == start:
        if not require_step:
            return []
        swimming = scene.allow_pole_swim and ground.in_water(start)
        for delta in (min(step / 2, area.radius / 2), step / 2):
            for dx, dz in ((delta, 0), (-delta, 0), (0, delta), (0, -delta)):
                x, y, z = start
                point = x + dx, y, z + dz
                if not swimming or not ground.in_water(point):
                    try:
                        point = ground.resolve_entry(point)
                    except ValueError:
                        continue
                if scene.accepts_move(start, point):
                    if scene.reaches_objective(point, area, inclusive=False):
                        return [point]
                    if scene.accepts_move(point, start):
                        return [point, start]
        raise AssertionError(f"No checked walking step from scene {scene.class_id}: {start}")

    origin = ground.cell_at(start[0], start[2])
    if origin is None:
        raise AssertionError(f"Starting position outside checked cells in scene {scene.class_id}: {start}")
    queue, distance, previous = [], {}, {}

    def enqueue(point, parent, length):
        """Retain the shortest known path to an accepted surface point."""
        if length >= distance.get(point, math.inf):
            return
        distance[point], previous[point] = length, parent
        heuristic = max(0, math.dist(point, area.position) - area.radius)
        heapq.heappush(queue, (length + heuristic, length, point))

    def neighbors(ix, iz):
        """Yield the floor and enabled water surfaces of one navigation cell."""
        x, z = (ix + 0.5) * step, (iz + 0.5) * step
        for y in ground.surfaces_at(x, z):
            yield x, y, z
        if scene.allow_pole_swim:
            for _, surface in ground.water_layers(x, z):
                yield x, surface, z

    if scene.allow_pole_swim and ground.in_water(start):
        enqueue(start, None, 0)
    for dx, dz in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
        for point in neighbors(origin[0] + dx, origin[1] + dz):
            if point != start and abs(point[1] - start[1]) <= step and scene.accepts_move(start, point):
                enqueue(point, None, math.dist(start, point))
    while queue and len(distance) <= 150_000:
        _, length, point = heapq.heappop(queue)
        if length != distance[point]:
            continue
        end = reached(point)
        if end is not None:
            route = [] if end == point else [end]
            while point is not None and point != start:
                route.append(point)
                point = previous[point]
            return list(reversed(route))
        if scene.allow_pole_swim:
            x, y, z = point
            for bed, surface in ground.water_layers(x, z):
                if not bed <= y <= surface:
                    continue
                near_goal = math.hypot(x - target[0], z - target[2]) <= 2 * step
                height = max(bed, min(surface, target[1])) if near_goal else surface
                candidate = x, max(y - step, min(y + step, height)), z
                if candidate != point and scene.accepts_move(point, candidate):
                    enqueue(candidate, point, length + abs(y - candidate[1]))
        ix, iz = ground.cell_at(point[0], point[2])
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            for candidate in neighbors(ix + dx, iz + dz):
                if abs(candidate[1] - point[1]) <= step and scene.accepts_move(point, candidate):
                    enqueue(candidate, point, length + math.dist(point, candidate))
    raise AssertionError(f"No checked route found in scene {scene.class_id}: {start} -> {area}")
