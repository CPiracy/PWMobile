"""Select standalone local scenes without creating copies or public lines."""

from pathlib import Path

from pwm.config.mission_catalog import localized_rows


def scene_route(key, row):
    """Classify a routing row by the first condition excluding automatic loading.

    Args:
        key: Catalog scene ID.
        row: Validated integer routing fields.

    Returns:
        The selection reason shared by discovery and the acceptance report.
    """
    if int(row["CopySceneID"]) > 0:
        return "copy"
    if int(row["CopySceneID"]) < 0:
        return "unknown_copy"
    if int(row["Type"]) != 1:
        return "other_type"
    if int(row["IsOriginalWorldLoad"]) != 1:
        return "not_original_world"
    if int(row["SourceSceneClass"]) != key:
        return "derived"
    if int(row["BlockID"]) != 0:
        return "other_block"
    return "local_source"


def local_scene_sources(root):
    """Read routing metadata and identify original unblocked local source rows.

    Args:
        root: Mounted resource directory.

    Returns:
        All routing rows and the set of locally loadable source IDs.

    Raises:
        ValueError: Localized routing records are incomplete or inconsistent.
    """
    fields = ("Type", "IsOriginalWorldLoad", "CopySceneID", "SourceSceneClass", "BlockID")
    rows = localized_rows(root, "SceneClass", None, fields, canonical_integers=True)
    sources = {key for key, row in rows.items() if scene_route(key, row) == "local_source"}
    return rows, sources


def derivative_selection_reason(key, rows, sources):
    """Classify eligibility for the existing explicit local derivative selection.

    Args:
        key: Catalog scene ID.
        rows: Validated numeric routing records by scene ID.
        sources: Locally loadable primary source IDs.

    Returns:
        Local-source eligibility or the first condition preventing selection.
    """
    row = rows.get(key)
    if row is None or scene_route(key, row) != "derived":
        return "not_derivative"
    if int(row["BlockID"]) != 0:
        return "other_block"
    source = int(row["SourceSceneClass"])
    if source not in rows:
        return "missing_source"
    return "local_source" if source in sources else "nonlocal_source"


def terrain_file_index(directory):
    """Group available navigation files by their case-insensitive name.

    Args:
        directory: Mounted map directory containing local navigation files.

    Returns:
        File paths grouped by case-folded basename, retaining ambiguous matches.

    Raises:
        OSError: The map directory cannot be read.
    """
    files = {}
    for path in directory.iterdir():
        if path.suffix.casefold() == ".poles" and path.is_file():
            files.setdefault(path.name.casefold(), []).append(path)
    return files


def discover_scenes(root, configured, grids, *, derivatives=()):
    """Load unconfigured local scenes using shared terrain in deterministic order.

    Args:
        root: Mounted directory containing scene tables and navigation grids.
        configured: Scene profiles already loaded, including any home template.
        grids: Shared terrain cache for this world.
        derivatives: Explicitly selected local variants of primary scenes.

    Returns:
        Additional scenes, excluding instances, unselected derivatives and external blocks.

    Raises:
        ValueError: A required entry or terrain file cannot be resolved.
    """
    from pwm.game.global_game import parse_scene

    directory = root / "SubResPackage/Map"
    if not directory.is_dir() or not any((root / "UpdateResPackage/ResData").glob("*/Table/SceneClass_JD.txt")):
        if derivatives:
            raise ValueError("Local derivatives require mounted scene tables and terrain")
        return []
    rows, sources = local_scene_sources(root)
    existing = {scene.class_id for scene in configured}
    if len(set(derivatives)) != len(derivatives) or existing.intersection(derivatives):
        raise ValueError("Duplicate local derivative")
    for key in derivatives:
        if derivative_selection_reason(key, rows, sources) != "local_source":
            raise ValueError(f"Invalid local derivative {key}")
    missing = (sources | set(derivatives)) - existing
    if not missing:
        return []
    columns = ("Entry_x", "Entry_y", "Entry_z")
    rows = localized_rows(root, "SceneClass", missing, ("ScenePolesInfo", *columns))
    files = terrain_file_index(directory)
    scenes = []
    for key in sorted(missing):
        row = rows[key]
        candidates = files.get(Path(row["ScenePolesInfo"]).name.casefold(), [])
        if len(candidates) != 1 or not candidates[0].resolve().is_relative_to(directory.resolve()):
            raise ValueError(f"Missing or ambiguous terrain for scene {key}, configure an explicit scene")
        try:
            profile = {
                "class_id": key,
                "spawn": [float(row[name]) for name in columns],
                "ground_poles": str(candidates[0].resolve()),
                "derive_spawn_height": True,
                "require_ground_contact": True,
            }
            scenes.append(parse_scene(profile, grids=grids))
        except ValueError as error:
            raise ValueError(f"Invalid entry for scene {key}, configure an explicit scene: {error}") from error
    return scenes
