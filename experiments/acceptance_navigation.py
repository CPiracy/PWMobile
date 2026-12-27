"""Plan bounded walking routes for local acceptance and diagnostic scenarios."""

import heapq
import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from functools import partial, wraps
from itertools import pairwise
from time import sleep

from pwm.game.navigation import wire_height

MAX_SEARCH_POSITIONS = 150_000
GOAL_WEIGHT = 1.15


_ROUTE_CACHE = ContextVar("route_cache", default=None)


@contextmanager
def cache_route_searches():
    """Scope checked route reuse to one cumulative compiler invocation."""
    token = _ROUTE_CACHE.set({})
    try:
        yield
    finally:
        _ROUTE_CACHE.reset(token)


def dry_step(scene, start, end):
    """Check actual terrain movement and exclude segments needing swimming.

    Args:
        scene: Loaded public scene without changes to its terrain or actor settings.
        start: Last confirmed position.
        end: Next checked position.

    Returns:
        Whether the segment has continuous dry walking support.
    """
    ground = scene.ground
    if not scene.accepts_move(start, end) or not (
        ground.supports_grounded_move(start, end)
        or scene.ground_mesh is not None
        and scene.ground_mesh.supports(ground, start, end)
    ):
        return False
    samples = max(1, math.ceil(math.dist(start, end) * 2 / ground.step))
    return all(
        not ground.in_water(tuple(a + (b - a) * index / samples for a, b in zip(start, end, strict=True)))
        for index in range(samples + 1)
    )


def _cached_route(search):
    """Reuse a path only for the same checked terrain and current valid contacts."""

    @wraps(search)
    def cached(
        scene, start, area, *, require_step=False, pickup=False, dry_only=False, max_positions=None, cooperative=False
    ):
        cache = _ROUTE_CACHE.get()
        limit = MAX_SEARCH_POSITIONS if max_positions is None else min(max_positions, MAX_SEARCH_POSITIONS)
        options = dict(
            require_step=require_step, pickup=pickup, dry_only=dry_only, max_positions=limit, cooperative=cooperative
        )
        if cache is None or scene.ground_profile is None:
            return search(scene, start, area, **options)
        key = (
            scene.ground_profile,
            scene.ground_mesh,
            scene.allow_pole_swim,
            tuple(start),
            tuple(area.position),
            area.radius,
            require_step,
            pickup,
            dry_only,
            limit,
            GOAL_WEIGHT,
        )
        path = cache.get(key)
        contact = scene.reaches_pickup if pickup else scene.reaches_objective
        move = partial(dry_step, scene) if dry_only else scene.accepts_move
        if (
            path is not None
            and all(move(a, b) for a, b in pairwise((start, *path)))
            and contact(path[-1] if path else start, area, inclusive=False)
        ):
            return list(path)
        path = search(scene, start, area, **options)
        cache[key] = tuple(path)
        return path

    return cached


@_cached_route
def route_to(
    scene, start, area, *, require_step=False, pickup=False, dry_only=False, max_positions=None, cooperative=False
):
    """Find a bounded walking route ending at the objective.

    Use weighted A* to favor a feasible path within the search budget.
    Every returned step must pass the scene checks. Paths may be suboptimal.
    Check movement against the scene even if the change in height exceeds
    one cell, since adjacent ground layers may still provide continuous support.
    Try the ordinary dry terrain first when both endpoints have ground support.
    Extra water states must not exhaust the existing route search budget, and
    any dry candidate must still satisfy the actual swim-enabled scene.

    Args:
        scene: Scene with its mounted terrain and obstacle checks.
        start: Last confirmed character position.
        area: Objective with a position and contact radius.
        require_step: Trigger a walking objective even when already in its area.
        pickup: Use checked pickup contact within the original radius.
        dry_only: Reject submerged segments during search even on a solid river bed.
        max_positions: Optional smaller search budget for local placement candidates.
        cooperative: Yield periodically to server threads sharing the test process.

    Returns:
        Ordered checked positions, excluding the starting position.

    Raises:
        AssertionError: The sampled route could not reach the objective.
    """
    ground = scene.ground
    step = ground.step
    contact = scene.reaches_pickup if pickup else scene.reaches_objective
    target = scene.pickup_approach(area) if pickup else tuple(area.position)
    if target is None:
        raise AssertionError(f"No checked pickup approach in scene {scene.class_id}: {area}")
    wire_target = tuple(map(wire_height, target))

    move = partial(dry_step, scene) if dry_only else scene.accepts_move
    swim = scene.allow_pole_swim and not dry_only
    if swim and ground.on_surface(start) and ground.on_surface(target):
        try:
            dry_path = route_to(
                replace(scene, allow_pole_swim=False),
                start,
                area,
                require_step=require_step,
                pickup=pickup,
                max_positions=max_positions,
                cooperative=cooperative,
            )
        except AssertionError:
            dry_path = None
        if (
            dry_path is not None
            and all(move(a, b) for a, b in pairwise((start, *dry_path)))
            and contact(dry_path[-1] if dry_path else start, area, inclusive=False)
        ):
            return dry_path

    def reached(point):
        """Check a short final step at the precision received by the server."""
        if contact(point, area, inclusive=False) and (not dry_only or dry_step(scene, point, target)):
            return point
        distance = math.dist(point, target)
        if distance > 2 * step or not move(point, target):
            return None
        if move(point, wire_target) and contact(wire_target, area, inclusive=False):
            return wire_target
        if distance and wire_target != target:
            fraction = min(0.5, area.radius / (2 * distance))
            inside = tuple(wire_height(t + (p - t) * fraction) for p, t in zip(point, target, strict=True))
            if move(point, inside) and contact(inside, area, inclusive=False):
                return inside
        return None

    end = reached(start)
    if end is not None and end != start:
        return [end]
    if end == start:
        if not require_step:
            return []
        swimming = swim and ground.in_water(start)
        return_point = tuple(map(wire_height, start))
        for delta in (min(step / 2, area.radius / 2), step / 2):
            for dx, dz in ((delta, 0), (-delta, 0), (0, delta), (0, -delta)):
                x, y, z = start
                point = x + dx, y, z + dz
                if not swimming or not ground.in_water(point):
                    try:
                        point = ground.resolve_entry(point)
                    except ValueError:
                        continue
                point = tuple(map(wire_height, point))
                if point != start and move(start, point):
                    if contact(point, area, inclusive=False):
                        return [point]
                    if move(point, return_point) and contact(return_point, area, inclusive=False):
                        return [point, return_point]
        raise AssertionError(f"No checked walking step from scene {scene.class_id}: {start}")

    origin = ground.cell_at(start[0], start[2])
    if origin is None:
        raise AssertionError(f"Starting position outside checked cells in scene {scene.class_id}: {start}")
    queue, distance, previous = [], {}, {}
    expanded = set()

    def enqueue(point, parent, length):
        """Rank axis-only walks by horizontal steps and height, preferring deeper ties."""
        if point in expanded or length >= distance.get(point, math.inf):
            return
        distance[point], previous[point] = length, parent
        x, y, z = point
        tx, ty, tz = target
        heuristic = math.hypot(abs(x - tx) + abs(z - tz), y - ty)
        heapq.heappush(queue, (length + GOAL_WEIGHT * heuristic, -length, point))

    def neighbors(ix, iz):
        """Yield the floor and enabled water surfaces of one navigation cell."""
        x, z = (wire_height((index + 0.5) * step) for index in (ix, iz))
        for y in ground.surfaces_at(x, z):
            yield x, wire_height(y), z
        if swim:
            for _, surface in ground.water_layers(x, z):
                yield x, wire_height(surface), z

    if swim and ground.in_water(start):
        enqueue(start, None, 0)
    for dx, dz in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
        for point in neighbors(origin[0] + dx, origin[1] + dz):
            if point != start and move(start, point):
                enqueue(point, None, math.dist(start, point))
    while queue and len(distance) <= max_positions:
        _, negative_length, point = heapq.heappop(queue)
        length = -negative_length
        if length != distance[point]:
            continue
        expanded.add(point)
        if cooperative and len(expanded) % 16 == 0:
            sleep(0.001)
        end = reached(point)
        if end is not None:
            route = [] if end == point else [end]
            while point is not None and point != start:
                route.append(point)
                point = previous[point]
            return list(reversed(route))
        if swim:
            x, y, z = point
            for bed, surface in ground.water_layers(x, z):
                if not bed <= y <= surface:
                    continue
                near_goal = math.hypot(x - target[0], z - target[2]) <= 2 * step
                height = max(bed, min(surface, target[1])) if near_goal else surface
                candidate = tuple(map(wire_height, (x, max(y - step, min(y + step, height)), z)))
                if candidate != point and move(point, candidate):
                    enqueue(candidate, point, length + abs(y - candidate[1]))
        ix, iz = ground.cell_at(point[0], point[2])
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            for candidate in neighbors(ix + dx, iz + dz):
                if move(point, candidate):
                    enqueue(candidate, point, length + math.dist(point, candidate))
    raise AssertionError(f"No checked route found in scene {scene.class_id}: {start} -> {area}")
