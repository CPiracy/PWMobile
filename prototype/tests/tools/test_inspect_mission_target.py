"""Classify one target against synthetic local tables and navigation."""

import json
import struct

import inspect_mission_target as tool
import pytest


def write_table(root, table, columns, rows, *, language="EN"):
    """Write a small synthetic localized table.

    Args:
        root: Test directory.
        table: Table basename.
        columns: Ordered field names.
        rows: Matching synthetic rows.
        language: Localized variant used for consistency checks.
    """
    path = root / f"UpdateResPackage/ResData/{language}/Table/{table}_JD.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\t".join(columns) + "\n" + "".join("\t".join(map(str, row)) + "\n" for row in rows),
        encoding="utf-8",
    )


def target_table(root, point, *, scene=41, mission=11, language="EN"):
    """Provide one mission target in the selected localized variant.

    Args:
        root: Test directory.
        point: Target coordinates.
        scene: Referenced scene class.
        mission: Mission ID.
        language: Localized variant.
    """
    write_table(
        root,
        "MisDictionary",
        ("Id", "TarNpcSceneID0", "TarPosX0", "TarPosY0", "TarPosZ0"),
        [(mission, scene, *point)],
        language=language,
    )


def scene_table(root, *, scene=41):
    """Provide a scene's case-insensitive grid basename.

    Args:
        root: Test directory.
        scene: Scene ID to publish.
    """
    write_table(root, "SceneClass", ("Id", "ScenePolesInfo"), [(scene, "Map.POLES")])


def make_grid(root, *, water=False, layered=False):
    """Create one two-cell grid and an unrelated invalid navigation file.

    Args:
        root: Test directory.
        water: Include a water interval in the cell with no base surface.
        layered: Include a second base surface in the first cell.

    Returns:
        Path of the selected grid.
    """
    directory = root / "SubResPackage/Map"
    directory.mkdir(parents=True, exist_ok=True)
    grid = directory / "map.poles"
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10, 2, 1)
    first = struct.pack("<IBBHHHH", 0, 2, 0, 100, 50, 400, 390) if layered else struct.pack("<IBBHH", 0, 1, 0, 100, 50)
    second = struct.pack("<IBBHH", 0, 0, 1, 200, 50) if water else struct.pack("<IBB", 0, 0, 0)
    grid.write_bytes(header + first + second)
    (directory / "unrelated.poles").write_bytes(b"invalid")
    return grid


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        ("target_table", "missing_target_table"),
        ("target_row", "missing_target_metadata"),
        ("target_reference", "no_target_reference"),
        ("scene_table", "missing_scene_table"),
        ("scene_row", "missing_scene_metadata"),
        ("grid", "missing_grid"),
    ],
)
def test_missing_inputs_are_distinguished(tmp_path, missing, expected):
    """Separate absent inputs from a geometric rejection.

    Args:
        tmp_path: Disposable catalog directory.
        missing: Unavailable input at the selected stage.
        expected: Diagnostic status specific to that input.
    """
    if missing != "target_table":
        target_table(
            tmp_path,
            (0.25, 1, 0.25),
            mission=12 if missing == "target_row" else 11,
            scene=-1 if missing == "target_reference" else 41,
        )
    if missing != "scene_table":
        scene_table(tmp_path, scene=42 if missing == "scene_row" else 41)
    report = tool.inspect_target(tmp_path, 11)
    assert report["status"] == expected
    assert report["objective_admission"] == "unverified"


@pytest.mark.parametrize(
    ("point", "water", "layered", "expected"),
    [
        ((0.25, 1, 0.25), False, False, "supported_surface"),
        ((0.25, 1, 0.5), False, False, "outside_grid"),
        ((0.75, 1, 0.25), False, False, "no_base_surface"),
        ((0.75, 1, 0.25), True, False, "no_base_surface"),
        ((0.25, 1.8, 0.25), False, False, "height_correctable"),
        ((0.25, 3, 0.25), False, False, "height_mismatch"),
        ((0.25, 2.5, 0.25), False, True, "height_mismatch"),
    ],
)
def test_one_grid_classifies_point_without_claiming_objective(tmp_path, point, water, layered, expected):
    """Read the selected grid and leave other map files untouched.

    Args:
        tmp_path: Disposable catalog and grid directory.
        point: Target coordinates.
        water: Whether the empty base cell has a water interval.
        layered: Whether the first cell contains multiple base layers.
        expected: Specific geometry status for the selected point.
    """
    target_table(tmp_path, point)
    scene_table(tmp_path)
    make_grid(tmp_path, water=water, layered=layered)
    report = tool.inspect_target(tmp_path, 11)
    assert report["status"] == expected
    assert report["objective_admission"] == "unverified"
    assert report["target"] == list(point)
    assert report["world_size"] == [1, 0.5]
    if expected == "outside_grid":
        assert "cell" not in report
    else:
        assert report["water_supported"] is water
        assert report["base_surfaces"] == ([1, 4] if layered else [] if point[0] == 0.75 else [1])
    if expected == "height_correctable":
        assert report["grounded_candidate"] == [0.25, 1, 0.25]
    else:
        assert "grounded_candidate" not in report


def test_missing_or_ambiguous_grid_in_existing_directory(tmp_path):
    """Distinguish a missing name from multiple case-insensitive matches.

    Args:
        tmp_path: Disposable catalog and map directory.
    """
    target_table(tmp_path, (0.25, 1, 0.25))
    scene_table(tmp_path)
    grid = make_grid(tmp_path)
    renamed = grid.with_name("other.poles")
    grid.rename(renamed)
    assert tool.inspect_target(tmp_path, 11)["status"] == "missing_grid"
    renamed.rename(grid)
    alternate = grid.with_name("MAP.POLES")
    if alternate.exists():
        pytest.skip("Case-insensitive filesystem")
    alternate.write_bytes(grid.read_bytes())
    assert tool.inspect_target(tmp_path, 11)["status"] == "ambiguous_grid"


def test_invalid_target_or_partial_table_is_an_error(tmp_path):
    """Keep malformed coordinates and incomplete schema as input errors.

    Args:
        tmp_path: Disposable catalog directory.
    """
    target_table(tmp_path, (0.25, float("nan"), 0.25))
    with pytest.raises(ValueError, match="Invalid mission target coordinates"):
        tool.inspect_target(tmp_path, 11)
    write_table(tmp_path, "MisDictionary", ("Id", "TarNpcSceneID0", "TarPosX0"), [(11, 41, 0.25)])
    with pytest.raises(ValueError, match="Missing or duplicate MisDictionary columns"):
        tool.inspect_target(tmp_path, 11)


def test_catalog_conflicts_and_invalid_grid_remain_errors(tmp_path):
    """Refuse inconsistent localized coordinates and malformed grid data.

    Args:
        tmp_path: Disposable catalog and map directory.
    """
    target_table(tmp_path, (0.25, 1, 0.25))
    target_table(tmp_path, (0.25, 1, 0.5), language="RU")
    scene_table(tmp_path)
    grid = make_grid(tmp_path)
    with pytest.raises(ValueError, match="inconsistent MisDictionary"):
        tool.inspect_target(tmp_path, 11)
    target_table(tmp_path, (0.25, 1, 0.25), language="RU")
    grid.write_bytes(b"bad")
    with pytest.raises(ValueError):
        tool.inspect_target(tmp_path, 11)


def test_cli_reads_one_target_without_a_world_profile(tmp_path, capsys):
    """Print JSON geometry without loading a server configuration or other maps.

    Args:
        tmp_path: Disposable catalog and grid directory.
        capsys: Capture the diagnostic CLI output.
    """
    target_table(tmp_path, (0.25, 1, 0.5))
    scene_table(tmp_path)
    make_grid(tmp_path)
    tool.main(["--catalog-root", str(tmp_path), "--mission-id", "11"])
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "outside_grid"
    assert result["objective_admission"] == "unverified"
