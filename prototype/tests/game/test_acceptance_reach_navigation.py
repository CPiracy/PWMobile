"""Cover reachable off-center objectives and the automatic mission completion signal."""

from dataclasses import replace
from struct import pack

import pytest
import test_global_game as fixture
from acceptance_navigation import route_to
from acceptance_starts import check_reach_after_walk, wait_for
from loopback_client import integer, position

from pwm.db import missions as mission_store
from pwm.db import roles
from pwm.game.global_game import Scene
from pwm.game.global_missions import MISSION_STATE, MissionArea
from pwm.game.mesh_navigation import GroundMesh
from pwm.game.navigation import PoleGrid, wire_height


def flat_scene(cells, *, gap=False):
    """Create checked terrain whose cells have one floor.

    Args:
        cells: Number of cells along the horizontal route.
        gap: Whether the second cell is missing its ground surface.

    Returns:
        A walking scene with the spawn on the first cell.
    """
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    terrain = cell + pack("<IBB", 0, 0, 0) + cell * (cells - 2) if gap else cell * cells
    ground = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 0.5 * cells, 0.5, 10, cells, 1) + terrain)
    return Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)


@pytest.mark.parametrize(
    "cells, target",
    [(1, (0.1, 2.5, 0.1)), (4, (1.9, 2.5, 0.1))],
    ids=["same-cell", "after-walking"],
)
def test_route_reaches_an_off_center_objective(cells, target):
    """Accept an exact final step when no cell center lies inside the objective.

    Args:
        cells: Width of the terrain.
        target: Supported point away from the cell centers.
    """
    scene = flat_scene(cells)
    area = MissionArea(target, 0.1)
    assert scene.accepts_move(scene.spawn, target)
    assert scene.reaches_objective(target, area, inclusive=False)
    assert not scene.reaches_objective(scene.spawn, area, inclusive=False)
    path = route_to(scene, scene.spawn, area)
    assert path
    assert all(scene.accepts_move(start, end) for start, end in zip((scene.spawn, *path[:-1]), path, strict=True))
    assert scene.reaches_objective(path[-1], area, inclusive=False)


@pytest.mark.parametrize("problem", ["none", "radius", "gap", "wall", "ceiling", "below_floor", "layers"])
def test_route_to_pickup_above_checked_ground(problem):
    """Allow a collection within its authored radius only over a clear supported surface."""
    scene = flat_scene(4, gap=problem == "gap")
    center = (1.25, 3.01, 0.25)
    radius = 0.5 if problem == "radius" else 1.5
    if problem == "below_floor":
        center = (center[0], 1.99, center[2])
    if problem == "layers":
        header = pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 10, 4, 1)
        floor = pack("<IBBHH", 0, 1, 0, 250, 200)
        layered = pack("<IBBHHHH", 0, 2, 0, 250, 200, 400, 350)
        scene = replace(scene, ground=PoleGrid(header + floor * 2 + layered + floor))
    if problem in ("wall", "ceiling"):
        faces = [
            [[0, 2.5, 0], [0, 2.5, 0.5], [2, 2.5, 0.5]],
            [[0, 2.5, 0], [2, 2.5, 0.5], [2, 2.5, 0]],
        ]
        if problem == "wall":
            faces.extend(
                [
                    [[0.5, 2, 0], [0.5, 4, 0], [0.5, 4, 0.5]],
                    [[0.5, 2, 0], [0.5, 4, 0.5], [0.5, 2, 0.5]],
                ]
            )
        else:
            faces.extend(
                [
                    [[0, 2.8, 0], [2, 2.8, 0], [2, 2.8, 0.5]],
                    [[0, 2.8, 0], [2, 2.8, 0.5], [0, 2.8, 0.5]],
                ]
            )
        scene = replace(
            scene, ground_mesh=GroundMesh({"scene_class": scene.class_id, "triangles": faces}, scene.class_id)
        )
    area = MissionArea(center, radius)
    assert not scene.reaches_objective(scene.spawn, area)
    if problem == "none":
        assert scene.reaches_pickup(scene.spawn, area)
        assert route_to(scene, scene.spawn, area, pickup=True) == []
        narrow = MissionArea((1.49, 3.01, 0.49), 0.52)
        route = route_to(scene, scene.spawn, narrow, pickup=True)
        assert route
        assert scene.reaches_pickup(route[-1], narrow, inclusive=False)
        assert narrow.position == (1.49, 3.01, 0.49)
        assert not scene.reaches_pickup((1.49, 2.5, 0.25), narrow)
        assert all(scene.accepts_move(start, end) for start, end in zip((scene.spawn, *route[:-1]), route, strict=True))
    else:
        assert not scene.reaches_pickup(scene.spawn, area)
        with pytest.raises(AssertionError, match="No checked"):
            route_to(scene, scene.spawn, area, pickup=True)


def test_route_finishes_inside_the_map_after_movement_rounding():
    """Reach a valid goal whose nearest float32 center falls outside the map."""
    scene = flat_scene(4)
    area = MissionArea((1.99999997, 2.5, 0.25), 0.1)
    assert scene.reaches_objective(area.position, area, inclusive=False)
    assert wire_height(area.position[0]) == scene.ground.width
    previous = scene.spawn
    for point in route_to(scene, previous, area):
        received = tuple(map(wire_height, point))
        assert scene.accepts_move(previous, received)
        previous = received
    assert scene.reaches_objective(previous, area, inclusive=False)


@pytest.mark.parametrize("swim, gap", [(True, False), (False, False), (True, True)])
def test_checked_route_to_submerged_objective(swim, gap):
    """Dive at a water objective without skipping dry gaps or enabling swimming implicitly.

    Args:
        swim: Enable the configured water layer.
        gap: Interrupt the only route with an unsupported cell.
    """
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 10, 6, 1)
    shore = pack("<IBBHH", 0, 1, 0, 400, 350)
    water = pack("<IBBHH", 0, 0, 1, 400, 100)
    middle = pack("<IBB", 0, 0, 0) if gap else water
    grid = PoleGrid(header + shore + water + middle + water * 3)
    scene = Scene(11, (0.25, 4.0, 0.25), ground=grid, require_ground_contact=True, allow_pole_swim=swim)
    area = MissionArea((2.65, 1.75, 0.2), 0.05)
    if not swim or gap:
        with pytest.raises(AssertionError, match="No checked route"):
            route_to(scene, scene.spawn, area)
        return
    route = route_to(scene, scene.spawn, area)
    assert scene.reaches_objective(route[-1], area)
    back = route_to(scene, route[-1], MissionArea(scene.spawn, 0.05))
    assert back[-1] == scene.spawn and back[0] != route[-1]
    for start, end in zip([scene.spawn, *route[:-1]], route, strict=True):
        assert scene.accepts_move(start, end)
        assert scene.accepts_move(end, start)


def submerged_scene(swim):
    """Create a shore and a water-only area with no unconditional base floor."""
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10, 3, 1)
    shore = pack("<IBBHH", 0, 1, 0, 400, 350)
    water = pack("<IBBHH", 0, 0, 1, 400, 100)
    grid = PoleGrid(header + shore + water * 2)
    return Scene(11, (0.25, 4.0, 0.25), ground=grid, require_ground_contact=True, allow_pole_swim=swim)


@pytest.mark.parametrize("swim", [False, True])
def test_required_step_from_submerged_objective(swim):
    """Trigger the objective with a real supported movement at the saved water depth."""
    scene = submerged_scene(swim)
    grid = scene.ground
    point = (1.25, 1.75, 0.25)
    area = MissionArea(point, 0.1)
    if not swim:
        with pytest.raises(AssertionError, match="No checked route"):
            route_to(scene, point, area, require_step=True)
        return
    assert scene.reaches_objective(point, area, inclusive=False)
    assert route_to(scene, point, area) == []
    route = route_to(scene, point, area, require_step=True)
    assert route and route[0] != point
    assert all(candidate[1] == point[1] for candidate in route)
    assert all(grid.in_water(candidate) for candidate in route)
    assert all(scene.accepts_move(start, end) for start, end in zip((point, *route[:-1]), route, strict=True))
    assert scene.reaches_objective(route[-1], area, inclusive=False)


def test_route_does_not_skip_a_ground_gap():
    """Reject the exact final step when an unsupported cell separates both floors."""
    scene = flat_scene(3, gap=True)
    target = (1.25, 2.5, 0.25)
    area = MissionArea(target, 0.1)
    assert scene.accepts_saved_position(target, scene.ground_profile)
    assert not scene.accepts_move(scene.spawn, target)
    with pytest.raises(AssertionError, match="No checked route"):
        route_to(scene, scene.spawn, area)


@pytest.mark.parametrize("height", [325, 360])
@pytest.mark.parametrize("lower_cells", [1, 3])
def test_route_checks_the_actual_support_across_height_changes(height, lower_cells):
    """Find a continuously supported slope while rejecting a larger height gap.

    Args:
        height: Height of the adjacent cells in centimeters.
        lower_cells: Number of lower cells before the elevation changes.
    """
    first = pack("<IBBHH", 0, 1, 0, 250, 200)
    upper = pack("<IBBHH", 0, 1, 0, height, height - 50)
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 10, 6, 1)
    grid = PoleGrid(header + first * lower_cells + upper * (6 - lower_cells))
    scene = Scene(11, (0.25, 2.5, 0.25), ground=grid, require_ground_contact=True)
    area = MissionArea((2.75, height / 100, 0.25), 0.05)
    before = ((lower_cells - 0.5) * grid.step, 2.5, 0.25)
    adjacent = ((lower_cells + 0.5) * grid.step, wire_height(height / 100), 0.25)
    assert abs(adjacent[1] - before[1]) > grid.step
    assert scene.accepts_move(before, adjacent) is (height == 325)
    if height == 360:
        with pytest.raises(AssertionError, match="No checked route"):
            route_to(scene, scene.spawn, area)
    else:
        route = route_to(scene, scene.spawn, area)
        assert all(scene.accepts_move(a, b) for a, b in zip([scene.spawn, *route[:-1]], route, strict=True))
        assert scene.reaches_objective(route[-1], area, inclusive=False)


@pytest.mark.parametrize(
    "interaction, start_inside, turn_in_on_interaction, submerged",
    [
        (False, False, False, False),
        (False, True, False, False),
        (True, False, False, False),
        (True, False, True, False),
        (False, True, False, True),
    ],
    ids=["walk", "walk-already-inside", "interact", "interact-and-turn-in", "swim-already-inside"],
)
def test_wait_for_a_reached_mission_after_heartbeat(
    tmp_path, interaction, start_inside, turn_in_on_interaction, submerged
):
    """A walking objective is complete before the heartbeat; interaction still needs a request.

    Args:
        tmp_path: Isolated world database.
        interaction: Whether the authored objective requires a separate interaction.
        start_inside: Whether an accepted walking mission already contains the spawn.
        turn_in_on_interaction: Whether interaction includes the reward.
        submerged: Whether the saved role starts inside a water objective.
    """
    scene = submerged_scene(True) if submerged else flat_scene(3)
    start = (1.25, 1.75, 0.25) if submerged else scene.spawn
    target = start if start_inside else (0.75, 2.5, 0.25)
    quest = {
        "scene_class": scene.class_id,
        "mission_id": 701,
        "start_professions": [1],
        "npc": None,
        "turn_in_npc": {"data_id": 5, "position": list(target), "radius": 0.5},
        "action": {"position": list(target), "radius": 0.1, "requires_interaction": interaction},
        "turn_in_on_interaction": turn_in_on_interaction,
    }
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reach.db"
    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "ReachReview", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        mission = game.missions[701]
        if submerged:
            with web.transaction(write=True) as db:
                assert roles.update_role_position(db, "local", role, start, scene, scene.ground_profile) == 1
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == start
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            path = route_to(scene, start, mission.action, require_step=not interaction)
            assert path and path[0] != start
            for point in path:
                client.send(13032, position(point))
            if not interaction:
                assert wait_for(client, MISSION_STATE) == {1: 701, 2: 0, 3: 2}
            client.send(1)
            wait_for(client, 2)
            saved = game.role("local", role)
            assert tuple(saved[axis] for axis in "xyz") == pytest.approx(path[-1], abs=1e-6)
            with web.transaction() as db:
                expected = mission_store.ACCEPTED if interaction else mission_store.COMPLETED
                assert mission_store.mission_stage(db, role, 701) == expected
            check_reach_after_walk(client, mission, web, role)
            with web.transaction() as db:
                expected = mission_store.TURNED_IN if turn_in_on_interaction else mission_store.COMPLETED
                assert mission_store.mission_stage(db, role, 701) == expected
            if not turn_in_on_interaction:
                client.send(12895, integer(1, 701))
            assert wait_for(client, 12550) == {1: 701, 2: 1}
            client.send(12895, integer(1, 701))
            assert wait_for(client, 12550) == {1: 701, 2: 0}


def test_water_layers_do_not_exhaust_the_dry_search(monkeypatch):
    """Preserve the dry route when optional water states would saturate its budget."""
    import acceptance_navigation

    cells = 20
    cell = pack("<IBBHHHH", 0, 1, 1, 250, 200, 300, 250)
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 0.5 * cells, 0.5, 10, cells, 1)
    scene = Scene(11, (0.25, 2.5, 0.25), ground=PoleGrid(header + cell * cells), require_ground_contact=True)
    area = MissionArea((9.75, 2.5, 0.25), 0.05)
    monkeypatch.setattr(acceptance_navigation, "MAX_SEARCH_POSITIONS", 20)
    dry_route = route_to(scene, scene.spawn, area)
    scene = replace(scene, allow_pole_swim=True)
    wet_route = route_to(scene, scene.spawn, area)
    assert wet_route == dry_route
    assert scene.reaches_objective(wet_route[-1], area, inclusive=False)
    assert all(scene.accepts_move(a, b) for a, b in zip([scene.spawn, *wet_route[:-1]], wet_route, strict=True))


@pytest.mark.parametrize("gap", [False, True])
def test_walk_between_dry_endpoints_can_use_water(gap):
    """Fall back to water when the dry endpoints have no continuous dry route.

    Args:
        gap: Interrupt the only water route with an unsupported cell.
    """
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 0.5, 10, 5, 1)
    shore = pack("<IBBHH", 0, 1, 0, 400, 350)
    water = pack("<IBBHH", 0, 0, 1, 400, 100)
    middle = pack("<IBB", 0, 0, 0) if gap else water
    grid = PoleGrid(header + shore + water + middle + water + shore)
    scene = Scene(11, (0.25, 4.0, 0.25), ground=grid, require_ground_contact=True, allow_pole_swim=True)
    area = MissionArea((2.25, 4.0, 0.25), 0.05)
    with pytest.raises(AssertionError):
        route_to(replace(scene, allow_pole_swim=False), scene.spawn, area)
    if gap:
        with pytest.raises(AssertionError):
            route_to(scene, scene.spawn, area)
        return
    route = route_to(scene, scene.spawn, area)
    assert route
    assert any(grid.in_water(point) for point in route)
    assert all(scene.accepts_move(a, b) for a, b in zip([scene.spawn, *route[:-1]], route, strict=True))
    assert scene.reaches_objective(route[-1], area, inclusive=False)


def test_dry_candidate_cannot_cross_a_swim_barrier():
    """Revalidate the candidate against solid spans in the actual enabled water layer."""
    cell = pack("<IBBHHHH", 0, 1, 1, 300, 280, 400, 100)
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 0.5, 0.5, 10, 1, 1)
    grid = PoleGrid(header + cell)
    scene = Scene(11, (0.25, 2.7, 0.25), ground=grid, require_ground_contact=True)
    area = MissionArea((0.25, 3.1, 0.25), 0.05)
    assert route_to(scene, scene.spawn, area)
    scene = replace(scene, allow_pole_swim=True)
    assert not scene.accepts_move(scene.spawn, area.position)
    with pytest.raises(AssertionError, match="No checked route"):
        route_to(scene, scene.spawn, area)


def test_short_slot_search_does_not_change_the_budget_for_public_routes():
    """Keep local opponent placement bounded even when a longer cached route exists."""
    import acceptance_navigation as navigation

    scene = flat_scene(20)
    area = MissionArea((9.75, 2.5, 0.25), 0.05)
    with navigation.cache_route_searches():
        path = route_to(scene, scene.spawn, area)
        with pytest.raises(AssertionError):
            route_to(scene, scene.spawn, area, max_positions=3)
        assert route_to(scene, scene.spawn, area) == path


def test_route_cache_scopes_validated_terrain_and_copied_paths(monkeypatch):
    """Reuse a completed search only inside one scope and the same terrain profile."""
    import acceptance_navigation as navigation

    scene = flat_scene(20)
    area = MissionArea((9.75, 2.5, 0.25), 0.05)
    original_pop = navigation.heapq.heappop
    pops = []

    def track(queue):
        pops.append(1)
        return original_pop(queue)

    monkeypatch.setattr(navigation.heapq, "heappop", track)
    with navigation.cache_route_searches():
        path = route_to(scene, scene.spawn, area)
        assert pops
        count = len(pops)
        first = path[0]
        path.clear()
        second = route_to(scene, scene.spawn, area)
        assert second[0] == first
        assert len(pops) == count
        changed = flat_scene(20, gap=True)
        with pytest.raises(AssertionError):
            route_to(changed, changed.spawn, area)
    with navigation.cache_route_searches():
        before = len(pops)
        assert route_to(scene, scene.spawn, area) == second
        assert len(pops) > before


def test_threaded_planning_yields_without_changing_the_verified_path(monkeypatch):
    """Keep long client searches cooperative while the server handles other roles.

    Compare the same checked route in both modes. Reusing the result should
    require no more search work, even for an in-process network client.

    Args:
        monkeypatch: Record scheduling points without depending on wall time.
    """
    import acceptance_navigation as navigation

    scene = flat_scene(128)
    area = MissionArea((63.75, 2.5, 0.25), 0.2)
    yields = []
    monkeypatch.setattr(navigation, "sleep", yields.append, raising=False)
    path = route_to(scene, scene.spawn, area)
    assert not yields
    with navigation.cache_route_searches():
        assert route_to(scene, scene.spawn, area, cooperative=True) == path
        assert yields and all(0 < delay <= 0.001 for delay in yields)
        yields.clear()
        assert route_to(scene, scene.spawn, area, cooperative=True) == path
        assert not yields


@pytest.mark.parametrize("rise", [0, 4], ids=["flat", "uneven"])
def test_long_diagonal_preserves_the_checked_search_budget(monkeypatch, rise):
    """Plan a long diagonal with axis-only steps, without flooding the whole square."""
    import acceptance_navigation as navigation

    cells = 44
    terrain = b"".join(
        pack("<IBBHH", 0, 1, 0, 250 + (x + z) % 2 * rise, 200) for z in range(cells) for x in range(cells)
    )
    grid = pack("<4sI4fii", b"POLE", 2, 0.5, 0.5 * cells, 0.5 * cells, 10, cells, cells)
    scene = Scene(298, (0.25, 2.5, 0.25), ground=PoleGrid(grid + terrain), require_ground_contact=True)
    area = MissionArea((20.25, 2.5, 20.25), 0.5)
    monkeypatch.setattr(navigation, "MAX_SEARCH_POSITIONS", 300)
    path = route_to(scene, scene.spawn, area)
    assert path and scene.reaches_objective(path[-1], area, inclusive=False)
    assert all(scene.accepts_move(a, b) for a, b in zip([scene.spawn, *path[:-1]], path, strict=True))
