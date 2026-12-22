"""Resolve profession starts from the mounted CDN before world construction."""

import csv
import math

CREATION_COLUMNS = ("OpenCreate0", "OpenCreate1", "ValidSex")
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
        Map, position, model IDs and optional creation flags keyed by profession.

    Raises:
        ValueError: A row is invalid or a profession is repeated.
    """
    starts = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        headers = reader.fieldnames or []
        flags = set(CREATION_COLUMNS).intersection(headers)
        if any(headers.count(name) != 1 for name in (*COLUMNS, *flags)):
            raise ValueError(f"Missing or duplicate profession columns in {path}")
        if flags and len(flags) != len(CREATION_COLUMNS):
            raise ValueError(f"Incomplete creation columns in {path}")
        for row in reader:
            key = row["Id"]
            if key == "INT" or (key and key.startswith("#")):
                continue
            if None in row:
                raise ValueError(f"Extra profession fields in {path}:{reader.line_num}")
            if not all(row[name] for name in COLUMNS):
                raise ValueError(f"Incomplete profession row in {path}:{reader.line_num}")
            profession = int(key)
            point = tuple(float(row[name]) for name in COLUMNS[2:5])
            if profession in starts or not 0 <= profession < 2**31 or not all(math.isfinite(v) for v in point):
                raise ValueError(f"Invalid or duplicate profession {key} in {path}")
            eligibility = None
            if flags:
                valid_open = all(row[name] in ("0", "1") for name in CREATION_COLUMNS[:2])
                if not valid_open or row["ValidSex"] not in ("0", "1", "2"):
                    raise ValueError(f"Invalid creation flags in {path}:{reader.line_num}")
                eligibility = tuple(int(row[name]) for name in CREATION_COLUMNS)
            models = (int(row["DataId0"]), int(row["DataId1"]))
            starts[profession] = int(row["DefaultSceneClassId"]), point, models, eligibility
    if not starts:
        raise ValueError(f"No professions in {path}")
    return starts


def profession_scenes(root, profiles):
    """Bind localized starts to inline scenes without modifying launch settings.

    Args:
        root: Mounted resource root containing UpdateResPackage.
        profiles: Primary and additional scene definitions in launch order.

    Returns:
        Resolved profiles and the permitted new models, or None for legacy tables without flags.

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
    creation_models = set()
    for profession, (scene, point, models, flags) in sorted(starts.items()):
        city = cities.setdefault(scene, {"spawn": point, "start_professions": [], "player_data_ids": {}})
        if city["spawn"] != point:
            raise ValueError(f"Multiple profession starts in scene {scene}")
        city["start_professions"].append(profession)
        for sex, model in enumerate(models):
            city["player_data_ids"][f"{profession}:{sex}"] = model
            if flags and flags[sex] and flags[2] in (sex, 2):
                creation_models.add((profession, sex))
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
    return result, frozenset(creation_models) if any(row[3] for row in starts.values()) else None
