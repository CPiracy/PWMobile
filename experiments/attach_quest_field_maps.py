"""Mount numeric public field maps with checked outbound and return markers."""

import argparse
import json
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import grounded_position, publish_profiles
from prepare_quest_world import relocate_document
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows
from pwm.config.mission_destinations import mounted_ground
from pwm.config.profile_fields import Id, Point
from pwm.game.global_game import Scene
from pwm.game.global_missions import MissionArea
from pydantic import Field


class FieldMap(Model):
    """Describe a checked entrance to a newly mounted public field."""

    source: Id
    scene: Id
    entrance: Point
    landing: Point
    exact_landing: bool = False


class FieldMaps(Model):
    """Batch independent public field entrances."""

    maps: list[FieldMap] = Field(min_length=1)


def mount_map(root, profiles, scenes, layout_index, entry):
    """Preserve existing transfers and link a reachable public field both ways."""
    source = scenes[entry.source]
    field = scenes.get(entry.scene)
    if not source.supports_public_return or entry.scene == entry.source:
        raise ValueError(f"Field {entry.scene} needs a separate public origin")
    row = localized_rows(
        root,
        "SceneClass",
        {entry.scene},
        ("Type", "CopySceneID", "SourceSceneClass", "ScenePolesInfo"),
    )[entry.scene]
    if (
        row["Type"] not in ("0", "1")
        or int(row["CopySceneID"])
        or int(row["SourceSceneClass"]) != entry.scene
    ):
        raise ValueError(f"Field {entry.scene} is not a native public terrain")
    source_point = grounded_position(source, entry.entrance)
    route_to(source, source.spawn, MissionArea(source_point, 1.5), dry_only=True)
    poles, terrain = mounted_ground(root, row, entry.scene)
    if field is None:
        field = Scene(
            entry.scene,
            entry.landing,
            ground=terrain,
            require_ground_contact=True,
            move_speed=3.6,
        )
    if not field.supports_public_return or field.ground.payload != terrain.payload:
        raise ValueError(f"Field {field.class_id} has incompatible mounted terrain")
    if entry.exact_landing:
        landing = entry.landing
        if not field.ground.on_surface(landing) or not field.accepts_entry_position(landing, field.ground_profile):
            raise ValueError(f"Field {field.class_id} lacks the selected landing surface")
    else:
        landing = grounded_position(field, entry.landing)
    source_routes = layout_index[entry.source].setdefault("feitian_routes", [])
    if entry.scene not in layout_index:
        profiles["extra_scene"].append(
            tomlkit.item(
                {
                    "class_id": entry.scene,
                    "spawn": list(field.spawn),
                    "ground_poles": str(poles),
                    "require_ground_contact": True,
                    "safe_point_fallback": list(field.recovery_point or landing),
                    **(
                        {"move_speed": field.move_speed}
                        if field.move_speed is not None
                        else {}
                    ),
                }
            )
        )
        layout_index[entry.scene] = profiles["extra_scene"][-1]
    field_routes = layout_index[entry.scene].setdefault("feitian_routes", [])
    if any(
        route["destination_scene"] == field.class_id for route in source_routes
    ) or any(route["destination_scene"] == source.class_id for route in field_routes):
        raise ValueError(f"Field {field.class_id} already has the requested connection")
    source_routes.append(
        {
            "destination_scene": field.class_id,
            "source": list(source_point),
            "radius": 1.5,
            "destination": list(landing),
        }
    )
    field_routes.append(
        {
            "destination_scene": source.class_id,
            "source": list(landing),
            "radius": 1.5,
            "destination": list(source_point),
        }
    )


@cache_catalog_reads()
def attach(configs, policy, output):
    """Load both directions normally before publishing the expanded world."""
    pack = FieldMaps.model_validate(read_profile_document(policy))
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    owner, *layers = configs
    world = relocate_document(owner, output.parent, arguments=launch)
    profiles = world["scenario"]["profiles"]
    layouts = {
        row["class_id"]: row
        for row in (profiles["scene"], *profiles["extra_scene"])
        if isinstance(row, dict)
    }
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    destinations = {entry.scene for entry in pack.maps}
    if len({(entry.source, entry.scene) for entry in pack.maps}) != len(pack.maps):
        raise ValueError("Field routes must not repeat")
    with cache_route_searches():
        for entry in pack.maps:
            mount_map(root, profiles, scenes, layouts, entry)
    with staged_toml(output, world) as stage:
        _, reloaded, options = load_profile((stage, *layers))
        after = {
            scene.class_id: scene for scene in (reloaded, *options["extra_scenes"])
        }
        if after.keys() != scenes.keys() | destinations:
            raise ValueError("The field package changed the configured registry")
        for entry in pack.maps:
            if (
                sum(
                    route.destination_scene == entry.scene
                    for route in after[entry.source].feitian_routes
                )
                != 1
                or sum(
                    route.destination_scene == entry.source
                    for route in after[entry.scene].feitian_routes
                )
                != 1
            ):
                raise ValueError(f"Field {entry.scene} lost either public transfer")
        publish_profiles(((stage, output),))
    return sorted(destinations)


def main():
    """Mount the selected public fields without retaining local source assets."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps({"public_fields": attach(args.config, args.pack, args.output)}))


if __name__ == "__main__":
    main()
