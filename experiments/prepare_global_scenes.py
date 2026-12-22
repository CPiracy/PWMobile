#!/usr/bin/env python3
"""Build scene profiles for the Global AppGallery 17990 map lab."""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from pwm.config.base import read_json_profile
from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid
from verify_cdn_cache import CATALOGS, index_entries


EXPERIMENTS = Path(__file__).resolve().parent
AUDIT = EXPERIMENTS.parent / "research/map-coverage.tsv"
TABLE_SHA256 = "4d12c20d6b4e756674bac47fd61ec74c1bd617a1f857adb51cf5cdee80774c7b"
READY = {"static_grounded_candidate", "recorded_native_entry"}


def client_tables(apk, dump):
    import UnityPy

    from inspect_dungeon_catalog import read_table
    from inspect_map_destinations import table_xyz
    from probe_resources import BUNDLE_PATH, sha256

    with ZipFile(apk) as archive:
        table_data = archive.read(BUNDLE_PATH)
    if sha256(table_data) != TABLE_SHA256:
        raise ValueError("The APK table bundle does not match the Global AppGallery 17990 map audit")
    source = UnityPy.load(table_data)
    schema = dump.read_text(encoding="utf-8-sig")
    scenes, _ = read_table(source, schema, "SceneClass", "JD")
    zones, _ = read_table(source, schema, "DarkShadowCopyscene", "JD")
    positions = {key: table_xyz(row, "Entry") for key, row in scenes.items()}
    environments = {row["m_SceneClassID"]: row["m_EnviromentId"] for row in zones.values()
                    if row["m_SceneClassID"] > 0 and row["m_EnviromentId"] > 0}
    return positions, environments


def poles_catalog(resources, names):
    files = {}
    for package, manifest in CATALOGS:
        base = resources / package
        for path, metadata in index_entries((base / manifest).read_bytes()):
            key = path.as_posix().casefold()
            if key not in names:
                continue
            previous = files.get(key)
            if previous is not None and previous[1] != metadata:
                raise ValueError(f"Conflicting POLE entries for {key}")
            files.setdefault(key, (base.joinpath(*path.parts), metadata))
    return files


def read_catalog_pole(root, source, metadata):
    """Load a POLE file after checking its path and catalogue entry."""
    source = source.resolve(strict=True)
    if not source.is_relative_to(root):
        raise ValueError(f"POLE file points outside the resource directory: {source.name}")
    body = source.read_bytes()
    digest = hashlib.md5(body, usedforsecurity=False).hexdigest()
    if len(body) != metadata["size"] or digest != metadata["md5"].casefold():
        raise ValueError(f"POLE size or MD5 mismatch: {source.name}")
    return source, PoleGrid(body)


def scene_profile(row, positions, environments, source, grid, archosaur):
    class_id = int(row["scene_class"])
    derive = row["entry_status"] == "static_grounded_candidate"
    if class_id == archosaur["class_id"]:
        spawn = archosaur["spawn"]
    else:
        spawn = positions[class_id]
    resolved = grid.resolve_entry(spawn) if derive else spawn
    exit_to = 11 if int(row["copy_scene"]) > 0 else None
    environment_id = environments.get(class_id)
    scene = Scene(class_id, resolved, player_data_ids={"4:0": 2}, move_speed=4.0, ground=grid,
                  require_ground_contact=True, exit_to=exit_to, environment_id=environment_id)
    return {"class_id": scene.class_id, "spawn": spawn, "ground_poles": source.as_posix(),
            "require_ground_contact": scene.require_ground_contact, "derive_spawn_height": derive,
            "player_data_ids": scene.player_data_ids, "move_speed": scene.move_speed,
            "exit_to": scene.exit_to, "environment_id": scene.environment_id}


def prepare(resources, audit, output, positions, environments):
    root = resources.resolve(strict=True)
    groups = defaultdict(list)
    with audit.open(encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        for row in rows:
            if row["entry_status"] in READY:
                groups[row["poles"]].append(row)
    catalog = poles_catalog(root, groups)
    archosaur = read_json_profile(EXPERIMENTS / "scene_profiles/global-archosaur-city.json")
    profiles = {}
    for name, group in groups.items():
        source, grid = read_catalog_pole(root, *catalog[name])
        for row in group:
            profile = scene_profile(row, positions, environments, source, grid, archosaur)
            profiles[profile["class_id"]] = profile
    output.mkdir(parents=True)
    for class_id, profile in sorted(profiles.items()):
        (output / f"{class_id}.json").write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    return len(profiles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", required=True, type=Path, help="original Global AppGallery 17990 APK")
    parser.add_argument("--dump", required=True, type=Path, help="local dump.cs from that APK")
    parser.add_argument("--resources", required=True, type=Path, help="Global ASTC 3715 snapshot directory")
    parser.add_argument("--out", required=True, type=Path, help="new output directory for scene profiles")
    args = parser.parse_args()
    try:
        positions, environments = client_tables(args.apk, args.dump)
        count = prepare(args.resources, AUDIT, args.out, positions, environments)
    except (OSError, ValueError, BadZipFile, KeyError, AssertionError) as error:
        parser.exit(1, f"Unable to prepare Global scene profiles: {error}\n")
    print(f"Prepared {count} scene profiles")


if __name__ == "__main__":
    main()
