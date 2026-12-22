"""Restore a saved position without assigning the client beyond its mapped ground."""

from dataclasses import replace
from functools import partial
from math import nextafter
from struct import pack, unpack

import pytest
import test_global_game as fixture
from loopback_client import integer
from sqlalchemy import update

from pwm.api.local_world import LocalWorldServer
from pwm.db import roles
from pwm.db.query import execute
from pwm.game.global_game import GlobalGameServer, Scene, parse_scene
from pwm.game.mesh_navigation import GroundMesh
from pwm.game.navigation import PoleGrid, wire_height


@pytest.mark.parametrize("entry", ["valid", "correctable", "isolated"])
@pytest.mark.parametrize("source", ["scene", "profile"])
def test_configured_ground_spawn_has_a_restorable_entry(tmp_path, entry, source):
    """Keep representable and correctable starts, but reject an unsafe fallback spawn.

    Args:
        tmp_path: Temporary authored terrain directory.
        entry: Whether the start is valid, correctable or unrepresentable on its floor.
        source: Direct scene creation or ordinary authored profile construction.
    """
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    gap = pack("<IBB", 0, 0, 0)
    if entry == "isolated":
        step = wire_height(0.009)
        header = pack("<4sI4fii", b"POLE", 2, step, step * 11, step, 10.0, 11, 1)
        terrain = header + cell + gap * 8 + cell + gap
        spawn = (nextafter(step * 10, 0), 2.5, step / 2)
    else:
        header = pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1)
        terrain = header + cell + gap
        spawn = (0.25 if entry == "valid" else nextafter(0.5, 0), 2.5, 0.25)
    grid = PoleGrid(terrain)
    assert grid.on_surface(spawn)
    assert grid.on_surface(tuple(map(wire_height, spawn))) is (entry == "valid")

    def load():
        """Construct the same grounded scene through the selected source.

        Returns:
            The validated scene for the configured spawn.
        """
        if source == "scene":
            return Scene(11, spawn, ground=grid, require_ground_contact=True)
        (tmp_path / "terrain.bin").write_bytes(terrain)
        return parse_scene(
            {
                "class_id": 11,
                "spawn": spawn,
                "ground_poles": "terrain.bin",
                "require_ground_contact": True,
                "derive_spawn_height": True,
            },
            directory=tmp_path,
        )

    if entry == "isolated":
        with pytest.raises(ValueError, match="restorable spawn"):
            load()
        return
    scene = load()
    assert tuple(scene.spawn) == spawn
    assert scene.accepts_entry_position(spawn, scene.ground_profile) is (entry == "valid")
    if entry == "correctable":
        corrected = scene.correct_saved_entry(spawn, scene.ground_profile)
        assert corrected is not None and scene.accepts_entry_position(corrected, scene.ground_profile)
    if source == "profile":
        with (
            LocalWorldServer(
                tmp_path / "spawn.db", port=0, accounts={"local": "synthetic-configured-spawn-account-key"}
            ) as web,
            GlobalGameServer(web, 0, scene, send_mask=b"synthetic") as game,
        ):
            role = game.create_role("local", "SpawnCheck", {2: 0, 3: 1}, ())
            assert role["scene_class"] == scene.class_id
            assert tuple(role[axis] for axis in "xyz") == spawn


@pytest.mark.parametrize("profile", ["current", "legacy", "legacy-hash"])
@pytest.mark.parametrize("unsafe", [True, False], ids=["unrepresentable-edge", "supported-edge"])
@pytest.mark.parametrize("adjacent", ["gap", "wall"])
def test_saved_role_assignment_respects_float32_surface(tmp_path, profile, unsafe, adjacent):
    """Existing saves must only be resumed at a supported assigned coordinate.

    Args:
        tmp_path: Isolated world database.
        profile: Ground profile stored in the old role record.
        unsafe: Whether float32 rounds across the unsupported edge.
        adjacent: Whether the new cell is unavailable or separated by a wall.
    """
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 10.0, 2, 2)
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    gap = pack("<IBB", 0, 0, 0)
    grid = PoleGrid(header + cell * 2 + (gap if adjacent == "gap" else cell) * 2)
    mesh = None
    if adjacent == "wall":
        x = 0.49999999995
        a, b, c, d = (x, 2, 0), (x, 3, 0), (x, 3, 1), (x, 2, 1)
        e, f, g, h = (0, 2.5, 0), (0, 2.5, 1), (1, 2.5, 1), (1, 2.5, 0)
        triangles = [[list(vertex) for vertex in face] for face in ((a, b, c), (a, c, d), (e, f, g), (e, g, h))]
        mesh = GroundMesh({"scene_class": 11, "triangles": triangles}, 11)
    spawn = (0.25, 2.5, 0.25)
    scene = Scene(11, spawn, ground=grid, ground_mesh=mesh, require_ground_contact=True, recovery_point=spawn)
    original = (0.4999999999 if unsafe else 0.4999999, 2.5, 0.25)
    assert scene.accepts_saved_position(original, scene.ground_profile)
    assert scene.accepts_entry_position(original, scene.ground_profile) is not unsafe
    if adjacent == "wall" and unsafe:
        encoded = tuple(map(wire_height, original))
        assert scene.accepts_legacy_saved_position(encoded)
        assert not scene.accepts_move(original, encoded)
    saved_profile = {
        "current": scene.ground_profile,
        "legacy": None,
        "legacy-hash": scene.legacy_ground_profile,
    }[profile]
    case = fixture.GlobalGameTest()
    with (
        LocalWorldServer(tmp_path / "roles.db", port=0, accounts={"local": fixture.TEST_KEY}) as web,
        GlobalGameServer(
            web, 0, scene, send_mask=fixture.SERVER_MASK, starting_stats=fixture.LAB_STARTING_STATS
        ) as game,
        fixture.running_listeners(web, game),
    ):
        web.game = game
        role = game.create_role("local", "OldRecovery", {2: 0, 3: 1}, [])["id"]
        with web.transaction(write=True) as db:
            assert roles.update_role_position(db, "local", role, original, scene, saved_profile) == 1
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            fixture.assert_game_config(case, client)
            assignment = case.take(client, 10954)
            assert (assignment[1], assignment[2]) == (scene.class_id, scene.instance)
            corrected = tuple(wire_height(value / 100) for value in scene.ground_correction(original))
            assert scene.ground.cell_at(*corrected[::2]) == scene.ground.cell_at(*original[::2])
            expected = corrected if unsafe else original
            assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == tuple(map(wire_height, expected))
        assert tuple(game.role("local", role)[axis] for axis in "xyz") == expected


@pytest.mark.parametrize("neighbor", ["walkable", "wall", "absent"])
def test_reentry_prefers_a_checked_neighbor_to_spawn(tmp_path, neighbor):
    """Keep the saved position close when a reversible neighboring centimetre exists.

    Args:
        tmp_path: Isolated world database.
        neighbor: Walkable neighboring floor, a blocking wall or unavailable ground.
    """
    step = wire_height(0.009)
    header = pack("<4sI4fii", b"POLE", 2, step, step * 11, step, 10.0, 11, 1)
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    gap = pack("<IBB", 0, 0, 0)
    grid = PoleGrid(header + cell + gap * 7 + (gap if neighbor == "absent" else cell) + cell + gap)
    mesh = None
    if neighbor == "wall":
        x = step * 9
        a, b, c, d = (x, 2.0, 0), (x, 3.0, 0), (x, 3.0, step), (x, 2.0, step)
        left, right = step * 8, step * 10
        e, f, g, h = (left, 2.5, 0), (left, 2.5, step), (right, 2.5, step), (right, 2.5, 0)
        triangles = [[list(vertex) for vertex in face] for face in ((a, b, c), (a, c, d), (e, f, g), (e, g, h))]
        mesh = GroundMesh({"scene_class": 11, "triangles": triangles}, 11)
    spawn = (step / 2, 2.5, step / 2)
    scene = Scene(11, spawn, ground=grid, ground_mesh=mesh, require_ground_contact=True)
    original = (nextafter(step * 10, 0), 2.5, step / 2)
    assert scene.accepts_saved_position(original, scene.ground_profile)
    assert not scene.accepts_saved_position(tuple(map(wire_height, original)), scene.ground_profile)
    corrected = tuple(wire_height(value / 100) for value in scene.ground_correction(original))
    assert scene.ground.cell_at(*corrected[::2]) != scene.ground.cell_at(*original[::2])
    close = (wire_height(0.08), 2.5, 0.0)
    if neighbor == "walkable":
        assert corrected == close and scene.accepts_move(original, close) and scene.accepts_move(close, original)
    elif neighbor == "wall":
        assert scene.accepts_saved_position(close, scene.ground_profile) and not scene.accepts_move(original, close)
    expected = corrected if neighbor == "walkable" else spawn
    case = fixture.GlobalGameTest()
    with (
        LocalWorldServer(tmp_path / "roles.db", port=0, accounts={"local": fixture.TEST_KEY}) as web,
        GlobalGameServer(
            web, 0, scene, send_mask=fixture.SERVER_MASK, starting_stats=fixture.LAB_STARTING_STATS
        ) as game,
        fixture.running_listeners(web, game),
    ):
        web.game = game
        role = game.create_role("local", "NoCentimeter", {2: 0, 3: 1}, [])["id"]
        with web.transaction(write=True) as db:
            assert roles.update_role_position(db, "local", role, original, scene, scene.ground_profile) == 1
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            fixture.assert_game_config(case, client)
            assignment = case.take(client, 10954)
            assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == tuple(map(wire_height, expected))
        assert tuple(game.role("local", role)[axis] for axis in "xyz") == expected


@pytest.mark.parametrize("legacy", [False, True])
def test_unavailable_saved_map_keeps_its_position_for_later_login(tmp_path, legacy):
    """Retain the saved map and coordinates when a profile cannot load it.

    Args:
        tmp_path: Persistent isolated database.
        legacy: Whether the old record lacks an instance number.
    """
    original = Scene(11, (1, 2, 3))
    other = Scene(12, (4, 5, 6))
    point = (1.25, 2.5, 3.75)
    accounts = {"local": fixture.TEST_KEY}
    world = partial(LocalWorldServer, tmp_path / "roles.db", port=0, accounts=accounts)
    launch = partial(GlobalGameServer, port=0, send_mask=fixture.SERVER_MASK, starting_stats=fixture.LAB_STARTING_STATS)
    case = fixture.GlobalGameTest()
    with world() as web, launch(web, scene=original) as game:
        role = game.create_role("local", "SavedMap", {2: 0, 3: 1}, [])["id"]
        with web.transaction(write=True) as db:
            assert roles.update_role_position(db, "local", role, point, original, original.ground_profile)
            if legacy:
                execute(db, update(roles.Role).where(roles.Role.character_id == role).values(scene_instance=None))
        saved = game.role("local", role)
    with world() as web, launch(web, scene=other) as game, fixture.running_listeners(web, game):
        web.game = game
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            assert case.take(client, 12354) == {1: 1}
        assert game.role("local", role) == saved
    with world() as web, launch(web, scene=original) as game, fixture.running_listeners(web, game):
        web.game = game
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            fixture.assert_game_config(case, client)
            assignment = case.take(client, 10954)
            assert (assignment[1], assignment[2]) == (original.class_id, original.instance)
            assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == point
        assert tuple(game.role("local", role)[axis] for axis in "xyz") == point


@pytest.mark.parametrize("removed", [False, True], ids=["same-line", "removed-line"])
def test_public_line_reentry_keeps_the_nearest_supported_centimetre(tmp_path, removed):
    """Repair a saved precision edge while retaining the public-line return rules.

    Args:
        tmp_path: Persistent isolated database.
        removed: Whether the saved public line is no longer configured.
    """
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 10.0, 2, 2)
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    gap = pack("<IBB", 0, 0, 0)
    grid = PoleGrid(header + cell * 2 + gap * 2)
    scene = Scene(11, (0.25, 2.5, 0.25), extra_lines=1, ground=grid, require_ground_contact=True)
    original = (0.4999999999, 2.5, 0.25)
    expected = tuple(wire_height(value / 100) for value in scene.ground_correction(original))
    world = partial(LocalWorldServer, tmp_path / "roles.db", port=0, accounts={"local": fixture.TEST_KEY})
    launch = partial(
        GlobalGameServer,
        port=0,
        send_mask=fixture.SERVER_MASK,
        starting_stats=fixture.LAB_STARTING_STATS,
        scene_players=True,
    )
    case = fixture.GlobalGameTest()
    with world() as web, launch(web, scene=scene) as game:
        role = game.create_role("local", "LineRecovery", {2: 0, 3: 1}, [])["id"]
        previous = game.public_line_scene(scene, 2)
        with web.transaction(write=True) as db:
            assert roles.update_role_position(db, "local", role, original, previous, previous.ground_profile)
            assert roles.has_public_line(db, role)
    current = replace(scene, extra_lines=0) if removed else scene
    instance = 1 if removed else 2
    with world() as web, launch(web, scene=current) as game, fixture.running_listeners(web, game):
        web.game = game
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            fixture.assert_game_config(case, client)
            assignment = case.take(client, 10954)
            assert (assignment[1], assignment[2]) == (scene.class_id, instance)
            assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == expected
        saved = game.role("local", role)
        assert (saved["scene_instance"], tuple(saved[axis] for axis in "xyz")) == (instance, expected)
        with web.transaction() as db:
            assert roles.has_public_line(db, role) is not removed
