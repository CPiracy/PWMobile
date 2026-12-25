"""Attach authored private journeys that reward a confirmed public return."""

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import tomlkit
from acceptance_navigation import cache_route_searches
from attach_quest_dialogues import contact_point, load_profile
from prepare_mounted_copy_scene import copy_scene_profile
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows
from pwm.config.profile_fields import Balance, Id
from pwm.game.global_game import parse_scene
from pwm.game.global_missions import parse_missions, validate_arrival_scene
from pydantic import Field


class Journey(Model):
    """Local contacts, checked scene identities and authored reward."""

    mission_id: Id
    predecessor: Id
    source: Id
    destination: Id
    contact: Id | None = None
    safe_point_at_arrival: bool = False
    experience: Balance
    silver: Balance


class JourneyPack(Model):
    """Independent grounded arrival and return contracts."""

    journeys: list[Journey] = Field(min_length=1)


def build_journeys(root, rules, scenes, previous):
    """Resolve reviewed private destinations and keep the existing predecessor contacts.

    Args:
        root: Mounted scene tables and navigation grids.
        rules: Authoritative local assignments from the journey pack.
        scenes: Resolved base scenes indexed by class ID.
        previous: Resolved ordinary missions indexed by mission ID.

    Returns:
        Inline mission and scene additions for the same authored pack.

    Raises:
        ValueError: A contact, destination or declared public source is incompatible.
        AssertionError: A public approach cannot be made on dry ground.
    """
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
            if (
                contact is None
                or contact.scene_class != source.class_id
                or not source.supports_public_return
                or source_class not in (source.class_id, -1)
                or (source_class == -1 and int(row["Near_SceneID"]) != source.class_id)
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
            if rule.contact is not None:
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
            if rule.safe_point_at_arrival:
                profile["safe_point_fallback"] = profile["spawn"]
            destination = parse_scene(profile)
            if destination.ground.in_water(destination.spawn):
                raise ValueError(f"Journey {rule.mission_id} needs a dry private arrival")
            npc = {"data_id": actor.data_id, "position": list(actor.position), "radius": contact.area.radius}
            missions.append(
                {
                    "mission_id": rule.mission_id,
                    "scene_class": source.class_id,
                    "npc": npc,
                    "turn_in_npc": npc,
                    "prerequisite_id": rule.predecessor,
                    "action": {"arrival_scene": destination.class_id},
                    "turn_in_on_return": True,
                    "experience": rule.experience,
                    "silver": rule.silver,
                }
            )
            layouts.append(profile)
    return missions, layouts


@cache_catalog_reads()
def attach_journeys(configs, pack, output):
    """Produce a separate world with the complete set of checked journeys.

    Args:
        configs: Maps owner and its unchanged supporting launch layers.
        pack: Reviewed local journey definitions.
        output: New destination beside the maps owner to preserve relative paths.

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
    rows, layouts = build_journeys(Path(launch["game_profession_cdn_root"]), pack.journeys, scenes, original)
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    for key, additions in (("quest", rows), ("extra_scene", layouts)):
        for addition in additions:
            profiles[key].append(tomlkit.item(addition))
    with NamedTemporaryFile(dir=output.parent, suffix=".toml", delete=False) as stream:
        staging = Path(stream.name)
        stream.write(tomlkit.dumps(document).encode("utf-8"))
    try:
        _, start, composed = load_profile([staging, *configs[1:]])
        loaded = parse_missions(composed["quest"])
        if loaded.keys() - original.keys() != roots or any(loaded[key] != value for key, value in original.items()):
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
    args = parser.parse_args(argv)
    report = attach_journeys(
        [path.resolve() for path in args.config],
        JourneyPack.model_validate(read_profile_document(args.pack)),
        args.output.resolve(),
    )
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
