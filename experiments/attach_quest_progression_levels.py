"""Attach grounded training camps and travel to an exact catalog XP curve."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from shutil import copyfileobj
from typing import Annotated

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile
from audit_mission_limits import load_tables
from prepare_catalog_progression import catalog_experience, extend_catalog_progression
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows
from pwm.config.profile_fields import Amount, Distance, Id, Point
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions
from pwm.game.navigation import wire_height
from pydantic import Field


class TrainingTarget(Model):
    """One placed training target using an existing numeric creature model."""

    server_id: Id
    data_id: Id
    position: Point


class TrainingCamp(Model):
    """A set of distinct opponents and one experience pace for its level range."""

    scene_class: Id
    levels: Annotated[list[Id], Field(min_length=2, max_length=2)]
    health: Id
    experience: Amount
    targets: Annotated[list[TrainingTarget], Field(min_length=1)]


class TravelLinks(Model):
    """Public departure markers and reachable arrival points around one hub."""

    hub: Id
    destinations: Annotated[list[Id], Field(min_length=1)]
    radius: Distance


class ProgressionPack(Model):
    """Local experience sources and travel around a catalog-backed level ceiling."""

    maximum_level: Id
    respawn_ms: Id
    travel: TravelLinks | None = None
    camps: Annotated[list[TrainingCamp], Field(min_length=1)]


def training_budget(pack, level_rows, start):
    """Compute the maximum solo victories needed to move between adjacent camps.

    Args:
        pack: Reviewed training policy in level order.
        level_rows: Exact experience costs from the mounted APK.
        start: Previous automatic cap and first training level.

    Returns:
        Required victories from zero retained experience in each band.

    Raises:
        ValueError: A gap, overlap or extra camp makes the path inconsistent.
    """
    counts = []
    for camp in pack.camps:
        low, high = camp.levels
        if low != start or not low <= high < pack.maximum_level:
            raise ValueError(f"Invalid training range {low}–{high}, expected a camp starting at {start}")
        cost = sum(catalog_experience(level_rows, level) for level in range(low, high + 1))
        counts.append((cost + camp.experience - 1) // camp.experience)
        start = high + 1
    if start != pack.maximum_level:
        raise ValueError("The final training camp must carry roles to the new cap")
    return counts


def grounded_position(scene, hint):
    """Resolve one authored point to an unambiguous, dry public surface.

    Args:
        scene: Loaded public or personal map whose ground profile will be used.
        hint: Authored position or numeric native marker.

    Returns:
        Exact wire coordinates on the selected ground.

    Raises:
        ValueError: The map has no checked ground or the point lacks a dry surface.
    """
    if not scene.require_ground_contact or scene.ground is None:
        raise ValueError(f"Scene {scene.class_id} requires grounded movement")
    point = tuple(map(wire_height, scene.ground.resolve_entry(hint)))
    if scene.ground.in_water(point) or not scene.accepts_entry_position(point, scene.ground_profile):
        raise ValueError(f"Scene {scene.class_id} has no dry floor at {hint}")
    return point


def place_camps(pack, scenes, root, used_models):
    """Bind training targets to reachable ground and current hostile CDN models.

    Args:
        pack: Author policy with levels, positions and combat prices.
        scenes: Resolved map profiles keyed by scene class.
        root: Mounted CDN containing numeric creature rows.
        used_models: Creature models already assigned to combat objectives.

    Returns:
        New actors grouped by scene and combat rules for their respawning slots.

    Raises:
        ValueError: A model, level, target identity, or walking route is invalid.
    """
    model_ids = {target.data_id for camp in pack.camps for target in camp.targets}
    models = localized_rows(root, "NpcAttr", model_ids, ("Level", "NpcType", "ForceId"), canonical_integers=True)
    occupied_ids = {npc.server_id for scene in scenes.values() for npc in scene.npcs}
    occupied_points = {scene.class_id: {npc.position for npc in scene.npcs} for scene in scenes.values()}
    actors, combat = defaultdict(list), []
    for camp in pack.camps:
        scene = scenes[camp.scene_class]
        start = tuple(scene.spawn)
        if not scene.supports_public_return:
            raise ValueError(f"Training camp requires public scene {camp.scene_class}")
        for target in camp.targets:
            source = models[target.data_id]
            level, kind, force = (int(source[field]) for field in ("Level", "NpcType", "ForceId"))
            try:
                point = grounded_position(scene, target.position)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid ground for target {target.server_id} in scene {scene.class_id}: {target.position}"
                ) from exc
            if (
                target.server_id in occupied_ids
                or point in occupied_points[scene.class_id]
                or target.data_id in used_models
                or not camp.levels[0] <= level <= camp.levels[1]
                or kind != 2
                or force not in (2, 3)
            ):
                raise ValueError(f"Incompatible training target {target.server_id} in scene {scene.class_id}")
            path = route_to(scene, start, MissionArea(point, 0.8), require_step=True, dry_only=True)
            start = path[-1]
            occupied_ids.add(target.server_id)
            occupied_points[scene.class_id].add(point)
            actors[scene.class_id].append(SceneNpc(target.server_id, target.data_id, point, level, force))
            combat.append(
                {
                    "scene_class": scene.class_id,
                    "server_id": target.server_id,
                    "hp": camp.health,
                    "experience": camp.experience,
                    "experience_levels": camp.levels,
                    "shared_respawn_ms": pack.respawn_ms,
                }
            )
    return actors, combat


def travel_routes(policy, scenes, source_rows):
    """Build two-way public routes using native departure markers and checked spawns.

    Args:
        policy: One hub, distinct destinations, and the interaction radius.
        scenes: Resolved public terrain keyed by scene class.
        source_rows: Numeric TeleportFeiTian markers by source scene.

    Returns:
        New route entries grouped by their originating map.

    Raises:
        ValueError: A route duplicates an existing link or cannot be walked.
    """
    cities = [policy.hub, *policy.destinations]
    if len(cities) != len(set(cities)):
        raise ValueError("Each progression travel endpoint must be distinct")
    departures, arrivals = {}, {}
    for key in cities:
        scene, row = scenes[key], source_rows[key]
        if not scene.supports_public_return:
            raise ValueError(f"Progression travel needs public scene {key}")
        point = grounded_position(scene, tuple(row[f"m_TelePos{axis}"] for axis in "XYZ"))
        arrival = tuple(scene.spawn)
        walking = scene if scene.move_speed is not None else replace(scene, move_speed=3.6)
        route_to(walking, arrival, MissionArea(point, policy.radius), dry_only=True)
        arrivals[key], departures[key] = list(arrival), list(point)
    combined = defaultdict(list)
    for target in policy.destinations:
        for start, end in ((policy.hub, target), (target, policy.hub)):
            if any(route.destination_scene == end for route in scenes[start].feitian_routes):
                raise ValueError(f"Progression travel would replace route {start} to {end}")
            combined[start].append(
                {
                    "destination_scene": end,
                    "source": departures[start],
                    "radius": policy.radius,
                    "destination": arrivals[end],
                }
            )
    return combined


def publish_profiles(staged):
    """Publish validated new files and clean up this invocation if either write fails.

    Args:
        staged: Pairs of temporary input and final output in the respective owners' directories.

    Raises:
        OSError: An output exists or could not be written.
    """
    created = []
    try:
        for source, output in staged:
            with source.open("rb") as incoming, output.open("xb") as outgoing:
                created.append(output)
                copyfileobj(incoming, outgoing)
    except OSError:
        for output in created:
            output.unlink(missing_ok=True)
        raise


@cache_catalog_reads()
def attach(configs, pack, apk, schema, world_output, combat_output):
    """Compose new local map and combat profiles while preserving loaded quest rules.

    Args:
        configs: Original map file followed by the normal launch inputs.
        pack: Checked author policy.
        apk: Local APK containing the matching Global JD data bundle.
        schema: Local numeric schema for the same APK.
        world_output: New profile beside the original map.
        combat_output: New profile beside the original combat document.

    Returns:
        Level cap, exact training budgets, and installed travel directions.

    Raises:
        ValueError: Inputs, sources, or resolved rules are incompatible.
        FileExistsError: A destination is already in use.
    """
    owner = configs[0]
    combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
    outputs = ((owner, world_output), (combat_owner, combat_output))
    if owner == combat_owner or world_output == combat_output:
        raise ValueError("Training needs distinct map and combat profiles")
    for source, output in outputs:
        if output.parent != source.parent or output in configs:
            raise ValueError("Each output must be a new sibling of its input profile")
        if output.exists():
            raise FileExistsError(output)

    launch, primary, options = load_profile(configs)
    world, combat = (tomlkit.parse(path.read_text(encoding="utf-8-sig")) for path in (owner, combat_owner))
    overlay = combat["scenario"]["profiles"]
    missions = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    root = Path(launch["game_profession_cdn_root"])
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ("LevelUp", "TeleportFeiTian"))
    levels, markers = (tables[name][0] for name in ("LevelUp", "TeleportFeiTian"))
    current = options["progression"]["automatic"]["max_auto_level"]
    budget = training_budget(pack, levels, current)
    overlay["progression"] = extend_catalog_progression(options["progression"], levels, pack.maximum_level)
    used_models = {quest.loot.npc_data_id for quest in missions.values() if quest.loot is not None}
    used_models.update(
        quest.item_operation.source_id
        for quest in missions.values()
        if quest.item_operation is not None and quest.item_operation.kind == "pickup"
    )
    with cache_route_searches():
        actors, targets = place_camps(pack, scenes, root, used_models)
        routes = travel_routes(pack.travel, scenes, markers) if pack.travel else {}
    append_scene_actors(world, actors)
    profiles = world["scenario"]["profiles"]
    for row in [profiles["scene"], *profiles["extra_scene"]]:
        if isinstance(row, dict) and (additions := routes.get(row["class_id"])):
            row["feitian_routes"] = [*row.get("feitian_routes", []), *additions]
    overlay["combat"]["targets"].extend(targets)
    with staged_toml(owner, world) as map_path, staged_toml(combat_owner, combat) as combat_path:
        staged = {owner: map_path, combat_owner: combat_path}
        _, primary, final = load_profile([staged.get(path, path) for path in configs])
        if parse_missions(final["quest"]) != missions:
            raise ValueError("Training and public travel changed an existing mission")
        final_scenes = {scene.class_id: scene for scene in (primary, *final["extra_scenes"])}
        parse_combat(final["combat"], final_scenes, missions)
        publish_profiles(((map_path, world_output), (combat_path, combat_output)))
    return {
        "max_level": pack.maximum_level,
        "training": [
            {"levels": camp.levels, "solo_victories": count} for camp, count in zip(pack.camps, budget, strict=True)
        ],
        "targets": len(targets),
        "routes": [[start, link["destination_scene"]] for start, links in routes.items() for link in links],
    }


def main(argv=None):
    """Write new map and combat profiles against the local operator's source files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True, help="Map first, then launch support")
    for name in ("pack", "apk", "schema", "world-output", "combat-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        ProgressionPack.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
        args.combat_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
