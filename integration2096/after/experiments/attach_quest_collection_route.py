"""Publish the grounded public link to the native collection map."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from audit_mission_limits import load_tables
from pwm.config.mission_catalog import localized_rows
from pwm.config.scene_sources import terrain_file_index
from pwm.game.global_missions import MissionArea


def insert_collection_route(document, root, scenes, markers, *, city=11, collection=92, radius=5):
    """Keep installed scene fields and add only the two verified outgoing routes."""
    profiles = document["scenario"]["profiles"]
    inline = {row["class_id"]: row for row in (profiles["scene"], *profiles["extra_scene"]) if isinstance(row, dict)}
    if collection not in inline:
        grid_dir = root / "SubResPackage/Map"
        row = localized_rows(root, "SceneClass", {collection}, ("ScenePolesInfo",))[collection]
        (terrain,) = terrain_file_index(grid_dir)[Path(row["ScenePolesInfo"]).name.casefold()]
        if not terrain.resolve().is_relative_to(grid_dir.resolve()):
            raise ValueError(f"Collection map {collection} has terrain outside the mounted map directory")
        inline[collection] = tomlkit.item(
            {
                "class_id": collection,
                "spawn": list(scenes[collection].spawn),
                "ground_poles": str(terrain.resolve()),
                "require_ground_contact": True,
                "move_speed": 3.6,
            }
        )
        profiles["extra_scene"].append(inline[collection])
    endpoints = (city, collection)
    departures = {}
    with cache_route_searches():
        for key in endpoints:
            scene = scenes[key]
            if not scene.supports_public_return:
                raise ValueError(f"Collection travel requires a public map at {key}")
            hint = tuple(markers[key][f"m_TelePos{axis}"] for axis in "XYZ")
            point = scene.ground.resolve_entry(hint, recovery=True)
            walking = scene if scene.move_speed is not None else replace(scene, move_speed=3.6)
            route_to(walking, tuple(scene.spawn), MissionArea(point, radius), dry_only=True)
            departures[key] = point
    for source, target in (endpoints, endpoints[::-1]):
        installed = next((route for route in scenes[source].feitian_routes if route.destination_scene == target), None)
        if installed is not None:
            continue
        row = inline[source]
        row["feitian_routes"] = [
            *row.get("feitian_routes", []),
            {
                "destination_scene": target,
                "source": list(departures[source]),
                "radius": radius,
                "destination": list(scenes[target].spawn),
            },
        ]
    return endpoints


def attach_collection_route(config, apk, schema, output):
    """Check both departures and publish a new sibling world with existing support layers."""
    owner, *support = config
    if owner.parent != output.parent or output.exists():
        raise ValueError("Write the collection route to a new sibling world")
    settings, start, options = load_profile(config)
    root = settings["game_profession_cdn_root"]
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    markers = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ("TeleportFeiTian",))["TeleportFeiTian"][0]
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    endpoints = insert_collection_route(document, root, scenes, markers)
    with staged_toml(owner, document) as stage:
        _, start, options = load_profile([stage, *support])
        routes = {scene.class_id: scene.feitian_routes for scene in (start, *options["extra_scenes"])}
        for source, target in (endpoints, endpoints[::-1]):
            if not any(route.destination_scene == target for route in routes[source]):
                raise ValueError(f"Missing collection route {source} to {target}")
        with output.open("xb") as share:
            share.write(stage.read_bytes())
    return {"feitian": [endpoints, endpoints[::-1]]}


def main():
    """Compile the verified route from local terrain and numeric marker tables."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World, combat, then support files")
    for option in ("apk", "schema", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            attach_collection_route(
                [path.resolve() for path in args.config], args.apk, args.schema, args.output.resolve()
            )
        )
    )


if __name__ == "__main__":
    main()
