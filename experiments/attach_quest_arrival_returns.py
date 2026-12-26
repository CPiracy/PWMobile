"""Attach authored private journeys that reward a confirmed public return."""

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_dialogues import contact_point, load_profile
from audit_mission_limits import load_tables
from prepare_mounted_copy_scene import copy_scene_profile
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    predecessor_links,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Area, Balance, Id, Point
from pwm.game.global_game import parse_scene
from pwm.game.global_missions import MissionArea, parse_missions, validate_arrival_scene
from pydantic import Field


class Journey(Model):
    """Local contacts, checked scene identities and authored reward."""

    mission_id: Id
    predecessor: Id
    other_predecessors: list[Id] = Field(default_factory=list)
    source: Id
    native_source: Id | None = None
    destination: Id
    minimum_level: Id | None = None
    followup: Id | None = None
    contact: Id | None = None
    safe_point_at_arrival: bool = False
    safe_point: Point | None = None
    return_area: Area | None = None
    experience: Balance
    silver: Balance


class JourneyPack(Model):
    """Independent grounded arrival and return contracts."""

    journeys: list[Journey] = Field(min_length=1)


def validate_native_journeys(root, rules, apk, schema):
    """Check relocated joins against their original numbered copy and sequence."""
    native = [rule for rule in rules if rule.native_source is not None]
    if not native:
        return
    if apk is None or schema is None:
        raise ValueError("Relocated journeys require the local client package and matching table schema")
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ("MisCopyScene", "MisLimit"))
    rows, limits = (tables[table][0] for table in ("MisCopyScene", "MisLimit"))
    graph = read_mission_links(root)
    incoming = predecessor_links(graph, {rule.mission_id for rule in native})
    base = read_mission_server_rows(root)
    for rule in native:
        key = rule.mission_id
        parents = {rule.predecessor, *rule.other_predecessors}
        native_parents = set(incoming[key])
        client, paths, (_, objective) = graph[key]
        entries = [int(base[key][f"LogicID{i}"]) for i in range(3) if int(base[key][f"LogicID{i}"]) > 0]
        entry = rows.get(entries[0], {}) if len(entries) == 1 else {}
        limit = limits.get(int(base[key]["LimitID"]), {})
        required_parents = {value for value in limit.get("m_PreMisIDOr", ()) if value > 0}
        if (
            client
            or objective != 7
            or parents != native_parents
            or parents != required_parents
            or max(1, limit.get("m_LowLevel", 1)) != rule.minimum_level
            or entry.get("m_SceneID") != rule.destination
            or entry.get("m_EnterSceneID") != rule.native_source
            or (rule.followup is not None and rule.followup not in paths.values())
        ):
            raise ValueError(f"Journey {key} does not match the mounted copy and transitions")


def public_feitian_reaches(scenes, origin, destination):
    """Find a public path to an explicit cross-map departure contact."""
    pending = [origin]
    visited = {origin}
    for key in pending:
        if key == destination:
            return True
        for route in scenes[key].feitian_routes:
            neighbor = route.destination_scene
            if neighbor not in visited and scenes[neighbor].supports_public_return:
                pending.append(neighbor)
                visited.add(neighbor)
    return False


def build_journeys(root, rules, scenes, previous, *, apk=None, schema=None):
    """Resolve reviewed private destinations and keep the existing predecessor contacts.

    Args:
        root: Mounted scene tables and navigation grids.
        rules: Authoritative local assignments from the journey pack.
        scenes: Resolved base scenes indexed by class ID.
        previous: Resolved ordinary missions indexed by mission ID.
        apk: Optional local client package for relocated copy definitions.
        schema: Matching numeric table definitions for the package.

    Returns:
        Inline mission and scene additions for the same authored pack.

    Raises:
        ValueError: A contact, destination or declared public source is incompatible.
        AssertionError: A public approach cannot be made on dry ground.
    """
    if any((rule.other_predecessors or rule.followup is not None) and rule.native_source is None for rule in rules):
        raise ValueError("A journey with new story links requires its verified native entrance")
    validate_native_journeys(root, rules, apk, schema)
    columns = ("SourceSceneClass", "Near_SceneID")
    destinations = localized_rows(root, "SceneClass", {rule.destination for rule in rules}, columns)
    missions, layouts = [], []
    with cache_route_searches():
        for rule in rules:
            if rule.mission_id in previous or rule.destination in scenes:
                raise ValueError(f"Journey {rule.mission_id} must have an unused mission and destination")
            source = scenes[rule.source]
            contact = previous[rule.predecessor].turn_in_npc
            row = destinations[rule.destination]
            source_class = int(row["SourceSceneClass"])
            natural_source = rule.native_source or source.class_id
            parents = (rule.predecessor, *rule.other_predecessors)
            local = contact is not None and contact.scene_class == source.class_id
            accessible = local or (
                contact is not None
                and rule.contact is not None
                and rule.return_area is not None
                and public_feitian_reaches(scenes, contact.scene_class, source.class_id)
            )
            if (
                not accessible
                or not source.supports_public_return
                or source_class not in (source.class_id, -1)
                or (source_class == -1 and int(row["Near_SceneID"]) != natural_source)
                or len(parents) != len(set(parents))
                or any(previous[parent].turn_in_npc != contact for parent in rule.other_predecessors)
            ):
                raise ValueError(f"Journey {rule.mission_id} needs its reviewed public source and predecessor contact")
            actors = [
                npc
                for npc in source.npcs
                if npc.force in (0, 1)
                and npc.recovery_silver is None
                and (
                    npc.data_id == contact.data_id
                    and npc.position[::2] == contact.area.position[::2]
                    and source.reaches_objective(npc.position, contact.area)
                    if rule.contact is None
                    else npc.server_id == rule.contact
                )
            ]
            if len(actors) != 1:
                raise ValueError(f"Journey {rule.mission_id} has no unique grounded public contact")
            (actor,) = actors
            contact_point(source, source.spawn, actor, contact.area.radius)
            if rule.contact is not None and local:
                contact_point(source, contact.area.position, actor, contact.area.radius)
            profile = copy_scene_profile(
                root,
                {
                    "class_id": rule.destination,
                    "exit_to": source.class_id,
                    "move_speed": 3.6,
                    "arrival_only": True,
                    "return_to_source": source_class == source.class_id,
                },
            )
            profile["exit_position"] = list(actor.position)
            if rule.safe_point is not None:
                profile["safe_point_fallback"] = list(rule.safe_point)
            elif rule.safe_point_at_arrival:
                profile["safe_point_fallback"] = profile["spawn"]
            destination = parse_scene(profile)
            if destination.ground.in_water(destination.spawn):
                raise ValueError(f"Journey {rule.mission_id} needs a dry private arrival")
            action = {"arrival_scene": destination.class_id}
            if (area := rule.return_area) is not None:
                route_to(
                    destination,
                    destination.spawn,
                    MissionArea(tuple(area.position), area.radius),
                    require_step=True,
                    dry_only=True,
                )
                action["return_area"] = area.model_dump()
            npc = {"data_id": actor.data_id, "position": list(actor.position), "radius": contact.area.radius}
            mission = {
                "mission_id": rule.mission_id,
                "scene_class": source.class_id,
                "npc": npc,
                "turn_in_npc": npc,
                "action": action,
                "turn_in_on_return": True,
                "experience": rule.experience,
                "silver": rule.silver,
            }
            if rule.other_predecessors:
                mission["prerequisite_any_of"] = list(parents)
            else:
                mission["prerequisite_id"] = rule.predecessor
            if rule.minimum_level is not None:
                mission["access"] = {"min_level": rule.minimum_level}
            missions.append(mission)
            layouts.append(profile)
    return missions, layouts


def add_journey_followups(quests, rules):
    """Add the verified journey as an alternative to an existing public objective."""
    profiles = {row["mission_id"]: row for row in quests}
    for rule in rules:
        if rule.followup is None:
            continue
        row = profiles[rule.followup]
        previous = set(row.get("prerequisite_any_of", []))
        if isinstance(direct := row.pop("prerequisite_id", None), int):
            previous.add(direct)
        if not previous:
            raise ValueError(f"Journey {rule.mission_id} cannot preserve the admission of {rule.followup}")
        row["prerequisite_any_of"] = sorted(previous | {rule.mission_id})


@cache_catalog_reads()
def attach_journeys(configs, pack, output, *, apk=None, schema=None):
    """Produce a separate world with the complete set of checked journeys.

    Args:
        configs: Maps owner and its unchanged supporting launch layers.
        pack: Reviewed local journey definitions.
        output: New destination beside the maps owner to preserve relative paths.
        apk: Optional local client package for relocated copy definitions.
        schema: Matching numeric table definitions for the package.

    Returns:
        Counts of original rules, attached journeys and configured private scenes.

    Raises:
        ValueError: The composed world changes existing rules or cannot support its journeys.
        FileExistsError: The destination already exists.
    """
    owner = configs[0]
    if output.parent != owner.parent:
        raise ValueError("Write the new profile beside the original maps profile")
    if output.exists():
        raise FileExistsError(output)
    fields = ConfigFiles.load(configs).owners
    if any(fields.get(("scenario", "profiles", key)) != owner for key in ("quest", "extra_scene")):
        raise ValueError("Pass the world that owns both the quest and extra scene lists first")
    launch, primary, options = load_profile(configs)
    original = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    roots = {rule.mission_id for rule in pack.journeys}
    destinations = {rule.destination for rule in pack.journeys}
    if min(len(roots), len(destinations)) != len(pack.journeys):
        raise ValueError("Each journey needs a distinct mission and private destination")
    rows, layouts = build_journeys(
        Path(launch["game_profession_cdn_root"]), pack.journeys, scenes, original, apk=apk, schema=schema
    )
    followups = {rule.followup for rule in pack.journeys if rule.followup is not None}
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    add_journey_followups(profiles["quest"], pack.journeys)
    for key, additions in (("quest", rows), ("extra_scene", layouts)):
        for addition in additions:
            profiles[key].append(tomlkit.item(addition))
    with NamedTemporaryFile(dir=output.parent, suffix=".toml", delete=False) as stream:
        staging = Path(stream.name)
        stream.write(tomlkit.dumps(document).encode("utf-8"))
    try:
        _, start, composed = load_profile([staging, *configs[1:]])
        loaded = parse_missions(composed["quest"])
        if loaded.keys() - original.keys() != roots or any(
            loaded[key] != value for key, value in original.items() if key not in followups
        ):
            raise ValueError("The new journey profile changed existing missions")
        cities = {scene.class_id: scene for scene in (start, *composed["extra_scenes"])}
        for mission_id in roots:
            validate_arrival_scene(loaded[mission_id], cities)
        if os.name == "nt":
            staging.rename(output)
        else:
            output.hardlink_to(staging)
    finally:
        staging.unlink(missing_ok=True)
    return {"base": len(original), "added": len(roots), "loaded": len(loaded), "arrival_scenes": sorted(destinations)}


def main(argv=None):
    """Compose the authored journeys using the existing launch layers.

    Args:
        argv: Optional local command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", type=Path, action="append", required=True, help="Maps owner, then supporting profiles"
    )
    parser.add_argument("--pack", type=Path, required=True, help="Authored private arrival routes")
    parser.add_argument("--output", type=Path, required=True, help="New sibling of the maps profile")
    parser.add_argument("--apk", type=Path, help="Local client package for relocated copy definitions")
    parser.add_argument("--schema", type=Path, help="Matching numeric schema for relocated copy definitions")
    args = parser.parse_args(argv)
    report = attach_journeys(
        [path.resolve() for path in args.config],
        JourneyPack.model_validate(read_profile_document(args.pack)),
        args.output.resolve(),
        apk=args.apk,
        schema=args.schema,
    )
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
