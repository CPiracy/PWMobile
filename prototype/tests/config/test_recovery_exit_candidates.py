"""Check that recovery diagnostics recognize a uniquely supported exit from a safe point."""

import struct
from dataclasses import replace

import pytest

from pwm.config.documents import ConfigFiles
from pwm.config.recovery import inspect_point, resolve_recovery_points, valid_return
from pwm.config.scenario import resolve_scenario
from pwm.config.world import parse_options
from pwm.db import visits
from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid, wire_height


@pytest.mark.parametrize("arrival_only", [True, False])
@pytest.mark.parametrize("height, expected_x", [(3.5, 1.25), (2.5, 1.25), (-180, 0.25)])
def test_private_recovery_uses_the_same_height_limit_as_the_checked_entry(
    monkeypatch, height, expected_x, arrival_only
):
    """Keep local correction but reject a stale projection onto an unrelated floor.

    Args:
        monkeypatch: Replace the mounted scene table.
        height: Candidate return height in the table.
        expected_x: Selected catalog or mission entry coordinate.
        arrival_only: Admit only an arrival or allow a full private battle.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 0.0, 4, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    grid = PoleGrid(header + floor * 4)
    point = (0.25, 2.5, 0.25)
    scene = Scene(
        19,
        point,
        ground=grid,
        require_ground_contact=True,
        exit_to=17,
        arrival_only=arrival_only,
        safe_point_fallback=point,
    )
    table = {19: {"Safe_x": 1.25, "Safe_y": height, "Safe_z": 0.25}}
    monkeypatch.setattr("pwm.config.recovery.localized_rows", lambda *args, **kwargs: table)
    (resolved,) = resolve_recovery_points("mounted", [scene])
    assert resolved.recovery_point == (expected_x, 2.5, 0.25)
    assert resolved.spawn == point


@pytest.mark.parametrize(
    "spans, valid_count, expected_steps",
    (
        (((30501, 30400), (39954, 39000), (40148, 40000)), 1, ["+x"]),
        (((30490, 30400), (30510, 30505)), 2, []),
        (((30620, 30580), (39954, 39000)), 0, []),
        (((30580, 30540),), 1, []),
    ),
)
def test_recovery_exit_requires_one_reversible_floor(spans, valid_count, expected_steps):
    """Require one reachable floor for a verified exit from the safe point.

    Args:
        spans: Neighboring top and bottom heights in centimetres.
        valid_count: Restorable destinations before applying the entry tolerance.
        expected_steps: Directions permitted by the full recovery check.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 500.0, 2, 1)
    source_cell = struct.pack("<IBBHH", 0, 1, 0, 30500, 30400)
    target_cell = struct.pack("<IBB", 0, len(spans), 0)
    target_cell += b"".join(struct.pack("<HH", *span) for span in spans)
    grid = PoleGrid(header + source_cell + target_cell)
    point = (0.25, 305.0, 0.25)
    scene = Scene(34, point, ground=grid, require_ground_contact=True)
    possible = []
    for height in grid.surfaces_at(0.75, 0.25):
        target = (0.75, height, 0.25)
        if (
            scene.accepts_move(point, target)
            and scene.accepts_move(target, point)
            and scene.accepts_saved_position(target, scene.ground_profile)
            and valid_return(scene, target, scene.ground_correction(target))
        ):
            possible.append(target)
    assert len(possible) == valid_count
    report = inspect_point(scene, point, catalog=True)
    assert report["restorable"] and report["valid_return"]
    assert report["round_trip_steps"] == expected_steps
    configured = replace(scene, safe_point_fallback=point)
    if expected_steps:
        (resolved,) = resolve_recovery_points(None, [configured])
        assert resolved.recovery_point == point
    else:
        with pytest.raises(ValueError):
            resolve_recovery_points(None, [configured])


@pytest.mark.parametrize("source", ["fallback", "catalog", "catalog-with-fallback"])
def test_recovery_rejects_an_unsafe_float32_assignment(tmp_path, source):
    """Check that the position encoded on login stays on the supported side.

    Args:
        tmp_path: Private mounted table directory.
        source: Source of the invalid point and whether a second choice exists.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 10.0, 2, 2)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    gap = struct.pack("<IBB", 0, 0, 0)
    grid = PoleGrid(header + cell * 2 + gap * 2)
    good = (0.25, 2.5, 0.25)
    bad = (0.4999999999, 2.5, 0.25)
    fallback = bad if source == "fallback" else good if source == "catalog-with-fallback" else None
    scene = Scene(11, good, ground=grid, require_ground_contact=True, safe_point_fallback=fallback)
    assert scene.accepts_saved_position(bad, scene.ground_profile)
    encoded = tuple(wire_height(value) for value in bad)
    assert not scene.accepts_saved_position(encoded, scene.ground_profile)
    assert valid_return(scene, bad, scene.ground_correction(bad))
    report = inspect_point(scene, bad, catalog=source != "fallback")
    assert not report["restorable"]
    assert report["round_trip_steps"] == []

    if source == "fallback":
        with pytest.raises(ValueError, match="safe_point_fallback"):
            resolve_recovery_points(None, [scene])
    else:
        directory = tmp_path / "UpdateResPackage" / "ResData" / "en" / "Table"
        directory.mkdir(parents=True)
        (directory / "SceneClass_JD.txt").write_text("Id\tSafe_x\tSafe_y\tSafe_z\n11\t0.4999999999\t2.5\t0.25\n")
        (resolved,) = resolve_recovery_points(tmp_path, [scene])
        assert resolved.recovery_point == fallback


@pytest.mark.parametrize("fallback", [None, (0.25, 2.5, 0.25)])
def test_personal_group_origin_requires_a_supported_assignment(fallback):
    """Prefer Safe when rounding crosses a gap and repair precision only without Safe.

    Args:
        fallback: Recovery point available on the original instance.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 10.0, 2, 2)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    gap = struct.pack("<IBB", 0, 0, 0)
    grid = PoleGrid(header + cell * 2 + gap * 2)
    point = (0.4999999999, 2.5, 0.25)
    scene = Scene(11, (0.25, 2.5, 0.25), ground=grid, require_ground_contact=True, recovery_point=fallback)
    visit = {"origin": scene.class_id, "origin_instance": scene.instance, **dict(zip("xyz", point))}
    assert scene.accepts_saved_position(point, scene.ground_profile)
    assert not scene.accepts_saved_position(tuple(map(wire_height, point)), scene.ground_profile)
    assert visits.return_point(visit, scene) == (fallback or (wire_height(0.49), 2.5, 0.25))
    visit["x"] = 0.51
    assert visits.return_point(visit, scene) == fallback


@pytest.mark.parametrize("personal", [True, False])
def test_exact_personal_spawn_can_restore_on_a_checked_upper_surface(personal):
    """Use the declared personal spawn only when movement verifies its neighboring floor."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    grid = PoleGrid(header + floor * 2)
    grid.region_cells.update(((1, 1), (3, 1)))
    point = (0.25, 2.5, 0.25)
    scene = Scene(
        19,
        point,
        ground=grid,
        require_ground_contact=True,
        exit_to=17,
        safe_point_fallback=point,
        personal_copy=personal,
    )
    if personal:
        (resolved,) = resolve_recovery_points(None, [scene])
        assert resolved.recovery_point == point
        assert inspect_point(resolved, point, catalog=False)["round_trip_steps"] == ["+x"]
    else:
        with pytest.raises(ValueError, match="additional navigation intervals"):
            resolve_recovery_points(None, [scene])


@pytest.mark.parametrize(
    "setting, expected, error",
    (
        (None, (3.25, 2.5, 0.25), None),
        ('19 = "fallback"', (1.25, 2.5, 0.25), None),
        ("19 = [0.25, 2.5, 0.25]", (0.25, 2.5, 0.25), None),
        ("19 = [2.25, 2.5, 0.25]", None, "recovery_points for scene 19"),
        ('20 = "fallback"', None, "scene 20"),
    ),
)
def test_explicit_recovery_selection_preserves_the_catalog_default(monkeypatch, tmp_path, setting, expected, error):
    """Select a checked point on the arrival side of a gap only when configured."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 4.0, 0.5, 10.0, 8, 1)
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    gap = struct.pack("<IBB", 0, 0, 0)
    grid = PoleGrid(header + floor * 3 + gap * 2 + floor * 3)
    spawn = (0.75, 2.5, 0.25)
    scene = Scene(
        19, spawn, ground=grid, require_ground_contact=True, exit_to=17, safe_point_fallback=(1.25, 2.5, 0.25)
    )
    table = {19: {"Safe_x": 3.25, "Safe_y": 2.5, "Safe_z": 0.25}}
    monkeypatch.setattr("pwm.config.recovery.localized_rows", lambda *args, **kwargs: table)
    override = None
    if setting is not None:
        path = tmp_path / "recovery.toml"
        (tmp_path / "frame.bin").write_bytes(b"synthetic")
        path.write_text(
            '[scenario.inputs]\nsend_mask_file = "frame.bin"\n'
            "[scenario.profiles.scene]\nclass_id = 19\nspawn = [0.75, 2.5, 0.25]\n"
            f"[scenario.profiles.recovery_points]\n{setting}\n",
            encoding="utf-8",
        )
        _, args = parse_options(
            [],
            database=":memory:",
            api_port=0,
            game_port=0,
            allow_registration=False,
            require_game=False,
            scenario=resolve_scenario(ConfigFiles.load([path])),
        )
        override = args.game_recovery_points
    if error is not None:
        with pytest.raises(ValueError, match=error):
            resolve_recovery_points("mounted", [scene], overrides=override)
    else:
        (resolved,) = (
            resolve_recovery_points("mounted", [scene])
            if override is None
            else resolve_recovery_points("mounted", [scene], overrides=override)
        )
        assert resolved.recovery_point == expected
        assert resolved.spawn == spawn
        assert resolved.supports_public_return is scene.supports_public_return is False
