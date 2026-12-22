"""Inspect one catalog mission's first target on its own navigation grid.

Run from the checkout with the prototype environment:
    prototype/.venv/bin/python experiments/inspect_mission_target.py \
        --catalog-root local-tables --mission-id 11

This inspects target geometry only. Admission, objectives and movement mode
remain unverified, including for points outside the selected navigation grid.
"""

import argparse
import json
from pathlib import Path

from pwm.config.mission_catalog import localized_rows
from pwm.config.scene_sources import terrain_file_index
from pwm.config.starter_missions import grounded_objective
from pwm.game.navigation import PoleGrid


def inspect_target(root, mission_id):
    """Read one target and classify its position using the referenced scene grid.

    Args:
        root: Mounted numeric tables and terrain directory.
        mission_id: Mission whose first catalog target is inspected.

    Returns:
        Geometry diagnostics and an explicitly unverified objective status.

    Raises:
        ValueError: A target coordinate, table or navigation file is invalid.
        OSError: An existing input could not be read.
    """
    if type(mission_id) is not int or mission_id <= 0:
        raise ValueError("Mission ID must be positive")
    result = {"mission_id": mission_id, "objective_admission": "unverified"}
    tables = root / "UpdateResPackage/ResData"
    if not any(tables.glob("*/Table/MisDictionary_JD.txt")):
        return result | {"status": "missing_target_table"}
    columns = ("TarNpcSceneID0", "TarPosX0", "TarPosY0", "TarPosZ0")
    targets = localized_rows(root, "MisDictionary", {mission_id}, columns, optional=True)
    if mission_id not in targets:
        return result | {"status": "missing_target_metadata"}
    row = targets[mission_id]
    scene = int(row["TarNpcSceneID0"])
    result["scene_class"] = scene
    if scene <= 0:
        return result | {"status": "no_target_reference"}
    point = tuple(float(row[field]) for field in columns[1:])
    if not all(abs(axis) <= 1e7 for axis in point):
        raise ValueError("Invalid mission target coordinates")
    result["target"] = list(point)
    if not any(tables.glob("*/Table/SceneClass_JD.txt")):
        return result | {"status": "missing_scene_table"}
    rows = localized_rows(root, "SceneClass", {scene}, ("ScenePolesInfo",), optional=True)
    if scene not in rows:
        return result | {"status": "missing_scene_metadata"}
    directory = root / "SubResPackage/Map"
    name = Path(rows[scene]["ScenePolesInfo"]).name.casefold()
    try:
        candidates = terrain_file_index(directory).get(name, [])
    except FileNotFoundError:
        return result | {"status": "missing_grid"}
    if not candidates:
        return result | {"status": "missing_grid"}
    if len(candidates) != 1:
        return result | {"status": "ambiguous_grid"}
    poles = candidates[0].resolve(strict=True)
    if not poles.is_relative_to(directory.resolve(strict=True)):
        raise ValueError("Navigation grid points outside the mounted map directory")
    ground = PoleGrid(poles.read_bytes())
    return result | target_geometry(mission_id, scene, point, ground)


def target_geometry(mission_id, scene, point, ground):
    """Classify a finite target against one parsed server navigation grid.

    Args:
        mission_id: Mission ID used by the existing objective resolver.
        scene: Referenced scene class.
        point: Target coordinates in map units.
        ground: Parsed navigation grid for that scene.

    Returns:
        Geometric status, bounds and local surface evidence.
    """
    x, _, z = point
    result = {"world_size": [ground.width, ground.depth]}
    if (cell := ground.cell_at(x, z)) is None:
        return result | {"status": "outside_grid"}
    surfaces = sorted(set(ground.surfaces_at(x, z)))
    result.update(cell=list(cell), base_surfaces=surfaces, water_supported=ground.in_water(point))
    if not surfaces:
        return result | {"status": "no_base_surface"}
    if ground.on_surface(point):
        return result | {"status": "supported_surface"}
    try:
        corrected = grounded_objective(mission_id, scene, point, ground)
    except ValueError:
        return result | {"status": "height_mismatch"}
    return result | {"status": "height_correctable", "grounded_candidate": corrected}


def main(argv=None):
    """Print the selected target's geometry as one JSON document.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-root", type=Path, required=True, help="Local mounted table and map root")
    parser.add_argument("--mission-id", type=int, required=True, help="Mission whose first target is inspected")
    args = parser.parse_args(argv)
    try:
        result = inspect_target(args.catalog_root, args.mission_id)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
