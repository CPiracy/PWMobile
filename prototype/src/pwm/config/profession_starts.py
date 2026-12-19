"""Resolve profession starts from the mounted CDN before world construction."""

import csv
import math

COLUMNS = (
    "Id",
    "DefaultSceneClassId",
    "DefaultScenePosX",
    "DefaultScenePosY",
    "DefaultScenePosZ",
    "DataId0",
    "DataId1",
)


def read_starts(path):
    """Read gameplay fields while ignoring translated descriptions.

    Args:
        path: Localized tab-separated profession table.

    Returns:
        Map, position and both model identifiers keyed by profession.

    Raises:
        ValueError: A row is invalid or a profession is repeated.
    """
    starts = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if not reader.fieldnames or not set(COLUMNS) <= set(reader.fieldnames):
            raise ValueError(f"Missing profession columns in {path}")
        for row in reader:
            key = row["Id"]
            if key == "INT" or (key and key.startswith("#")):
                continue
            if not all(row[name] for name in COLUMNS):
                raise ValueError(f"Incomplete profession row in {path}:{reader.line_num}")
            profession = int(key)
            point = tuple(float(row[name]) for name in COLUMNS[2:5])
            if profession in starts or not 0 <= profession < 2**31 or not all(math.isfinite(v) for v in point):
                raise ValueError(f"Invalid or duplicate profession {key} in {path}")
            starts[profession] = int(row["DefaultSceneClassId"]), point, (int(row["DataId0"]), int(row["DataId1"]))
    if not starts:
        raise ValueError(f"No professions in {path}")
    return starts


def profession_scenes(root, profiles):
    """Bind localized starts to inline scenes without modifying launch settings.

    Args:
        root: Mounted resource root containing UpdateResPackage.
        profiles: Primary and additional scene definitions in launch order.

    Returns:
        Updated profiles with complete profession and model mappings.

    Raises:
        ValueError: Tables disagree or a start is missing or ambiguous.
    """
    tables = sorted((root / "UpdateResPackage/ResData").glob("*/Table/ProfessionConfig_Com_JD.txt"))
    if not tables:
        raise ValueError(f"No profession table under {root}")
    starts = read_starts(tables[0])
    for path in tables[1:]:
        if read_starts(path) != starts:
            raise ValueError(f"Profession starts differ between {tables[0]} and {path}")
    cities = {}
    for profession, (scene, point, models) in sorted(starts.items()):
        city = cities.setdefault(scene, {"spawn": point, "start_professions": [], "player_data_ids": {}})
        if city["spawn"] != point:
            raise ValueError(f"Multiple profession starts in scene {scene}")
        city["start_professions"].append(profession)
        for sex, model in enumerate(models):
            city["player_data_ids"][f"{profession}:{sex}"] = model
    result = []
    for profile in profiles:
        if not isinstance(profile, dict) or profile.get("spawn") not in ("cdn", "cdn-surface"):
            result.append(profile)
            continue
        scene = profile["class_id"]
        if scene not in cities or {"start_professions", "player_data_ids", "derive_spawn_height"} & profile.keys():
            raise ValueError(f"Missing or conflicting CDN start in scene {scene}")
        height = "surface" if profile["spawn"] == "cdn-surface" else True
        result.append(profile | cities.pop(scene) | {"derive_spawn_height": height})
    if cities:
        raise ValueError(f"Missing CDN scenes: {sorted(cities)}")
    return result
