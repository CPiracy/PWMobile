"""Select standalone local scenes without creating copies or public lines."""

from pathlib import Path

from pwm.config.starter_missions import localized_rows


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
    rows = localized_rows(root, "SceneClass", None, fields, integers=True)
    sources = {
        key
        for key, row in rows.items()
        if int(row["Type"]) == 1
        and int(row["IsOriginalWorldLoad"]) == 1
        and int(row["CopySceneID"]) == 0
        and int(row["SourceSceneClass"]) == key
        and int(row["BlockID"]) == 0
    }
    return rows, sources


def discover_scenes(root, configured, grids):
    """Load unconfigured local scenes using shared terrain in deterministic order.

    Args:
        root: Mounted directory containing scene tables and navigation grids.
        configured: Scene profiles already loaded, including any home template.
        grids: Shared terrain cache for this world.

    Returns:
        Additional scenes, excluding instances, derivatives and external blocks.

    Raises:
        ValueError: A required entry or terrain file cannot be resolved.
    """
    from pwm.game.global_game import parse_scene

    directory = root / "SubResPackage/Map"
    if not directory.is_dir() or not any((root / "UpdateResPackage/ResData").glob("*/Table/SceneClass_JD.txt")):
        return []
    _, sources = local_scene_sources(root)
    missing = sources - {scene.class_id for scene in configured}
    if not missing:
        return []
    columns = ("Entry_x", "Entry_y", "Entry_z")
    rows = localized_rows(root, "SceneClass", missing, ("ScenePolesInfo", *columns))
    files = {}
    for path in directory.iterdir():
        if path.suffix.casefold() == ".poles" and path.is_file():
            files.setdefault(path.name.casefold(), []).append(path)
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
