"""Install checked movement passages and their private maps in a local world."""

import argparse
import json
from math import dist
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import route_to
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_movement_routes import SCENE_FIELDS, rebase_owner_paths
from attach_quest_progression_levels import publish_profiles
from audit_mission_limits import limit_fields, load_tables
from build_global_quest_reward_profile import fixed_rewards
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_destinations import mounted_ground
from pwm.config.profile_fields import Id, Point
from pwm.config.quests import MissionId
from pwm.game.global_game import parse_scene
from pwm.game.global_missions import MissionArea, parse_missions, validate_arrival_scene
from pydantic import Field


class Passage(Model):
    """Admission at a checked public contact and one numbered private destination."""

    mission_id: MissionId
    parent: MissionId
    minimum_level: Id
    source: Id
    destination: Id
    native_source: Id
    native_npc: Id
    npc: Id | None = None
    actor: Id | None = None
    contact: Point | None = None
    spawn: Point | None = None
    return_area: Point | None = None


class Pack(Model):
    """One or more reviewable native copy passages."""

    legs: Annotated[list[Passage], Field(min_length=1)]


def travel_mission(leg, contact, return_position):
    """Construct an ordinary private arrival or a checked activation and return.

    Args:
        leg: Passage admission and exact private destination.
        contact: Resolved public NPC and checked interaction area.
        return_position: Grounded activation location if the passage needs a return.

    Returns:
        Mission rule in the accepted profile representation.
    """
    quest = {
        "mission_id": leg.mission_id,
        "prerequisite_id": leg.parent,
        "scene_class": leg.source,
        "npc": contact,
        "access": {"min_level": leg.minimum_level},
        "action": {"arrival_scene": leg.destination},
    }
    if return_position is not None:
        quest["action"]["return_area"] = {
            "position": list(return_position),
            "radius": 0.6,
        }
        quest["turn_in_npc"] = contact
        quest["turn_in_on_return"] = True
    return quest


def verify_passages(root, pack, apk, schema):
    """Check that the configured admissions match the mounted copy table.

    The selected passages carry no fixed positive awards. Each terminal
    transition is verified by the server's ordinary private arrival path.

    Args:
        root: Mounted numeric resource tree.
        pack: Reviewed local passage layout.
        apk: Local numeric table source.
        schema: Table declarations for the matching client.

    Raises:
        ValueError: A passage's IDs, source, admission or awards require review.
    """
    tables = {
        name: rows
        for name, (rows, _) in load_tables(
            apk,
            schema.read_text(encoding="utf-8-sig"),
            ("MisCopyScene", "MisLimit", "MisBonus"),
        ).items()
    }
    links, references = read_mission_links(root), read_mission_server_rows(root)
    for leg in pack.legs:
        key = leg.mission_id
        reference = references[key]
        is_client, _, (_, objective) = links[key]
        copy = tables["MisCopyScene"][int(reference["LogicID0"])]
        limit = tables["MisLimit"][int(reference["LimitID"])]
        bonus = tables["MisBonus"][int(reference["BonusID"])]
        reward = fixed_rewards(int(reference["BonusID"]), bonus)
        if (
            is_client
            or objective != 7
            or key not in links[leg.parent][1].values()
            or (copy["m_EnterSceneID"], copy["m_EnterNpcDataID"], copy["m_SceneID"])
            != (leg.native_source, leg.native_npc, leg.destination)
            or limit_fields(limit)
            != {"PreMisIDOr": [leg.parent], "LowLevel": leg.minimum_level}
            or reward["items"]
            or any(
                reward.get(field, 0) > 0
                for field in ("experience", "silver", "skill_soul")
            )
            or bonus["m_TitleID"] > 0
            or leg.actor is not None and leg.contact is None
        ):
            raise ValueError(f"Passage {key} has incompatible source or admission")


def public_contact(root, leg, source, raw_source, *, origin=None):
    """Resolve the installed actor or place a reviewed local guide.

    Args:
        root: Numeric resource root used to verify an added guide.
        leg: Authored passage with contact identity and optional coordinates.
        source: Effective public scene template.
        raw_source: Editable public scene document if a guide needs to be added.
        origin: Checked public location of the earlier report, when it is on this map.

    Returns:
        Checked mission contact and the optional new scene actor.

    Raises:
        ValueError: The requested guide cannot be placed in its public scene.
    """
    actor_id = leg.npc or leg.native_npc
    actors = [
        actor
        for actor in source.npcs
        if actor.data_id == actor_id and actor.force in (0, 1)
    ]
    if leg.contact is not None and leg.actor is None:
        actors = [actor for actor in actors if dist(actor.position[::2], leg.contact[::2]) < 0.001]
    added = None
    positions = {actor.position for actor in actors}
    if len(positions) == 1 and leg.actor is None:
        point = positions.pop()
    elif not actors and leg.actor is not None and leg.contact is not None and raw_source is not None:
        attrs = localized_rows(
            root, "NpcAttr", {actor_id}, ("NpcType", "Level", "ForceId", "CombatNPC")
        )[actor_id]
        if (attrs["NpcType"], attrs["ForceId"], attrs["CombatNPC"]) != (
            "0",
            "1",
            "0",
        ) or any(actor.server_id == leg.actor for actor in source.npcs):
            raise ValueError(f"Invalid public guide for passage {leg.mission_id}")
        point = source.ground.resolve_entry(leg.contact)
        added = {
            "server_id": leg.actor,
            "data_id": actor_id,
            "position": list(point),
            "level": int(attrs["Level"]),
            "force": 1,
        }
    else:
        raise ValueError(
            f"Passage {leg.mission_id} has no unique grounded public guide"
        )
    area = MissionArea(tuple(point), 0.8)
    route_to(source, origin or source.spawn, area)
    return {"data_id": actor_id, "position": list(point), "radius": area.radius}, added


def private_copy(root, leg, existing, contact):
    """Reuse a checked copy or prepare its mounted POLE scene.

    Args:
        root: Mounted scene tables and navigation grids.
        leg: Passage whose copy is resolved.
        existing: Registered copy if already available.
        contact: Checked public exit contact.

    Returns:
        Parsed copy, optional new scene profile and optional activation point.

    Raises:
        ValueError: An existing copy, source map or grounded entry is incompatible.
    """
    row = localized_rows(
        root, "SceneClass", {leg.destination}, (*SCENE_FIELDS, "Near_SceneID")
    )[leg.destination]
    declared_source = int(row["SourceSceneClass"])
    if (
        row["Type"] != "2"
        or int(row["CopySceneID"]) <= 0
        or (declared_source if declared_source > 0 else int(row["Near_SceneID"]))
        != leg.native_source
    ):
        raise ValueError(
            f"Passage {leg.mission_id} does not match the mounted private scene"
        )
    layout = None
    if existing is None:
        path, ground = mounted_ground(root, row, leg.destination)
        position = leg.spawn or tuple(float(row[f"Entry_{axis}"]) for axis in "xyz")
        spawn = ground.resolve_entry(position)
        layout = {
            "class_id": leg.destination,
            "spawn": list(spawn),
            "ground_poles": str(path),
            "require_ground_contact": True,
            "move_speed": 3.6,
            "arrival_only": True,
            "exit_to": leg.source,
            "exit_position": contact["position"],
            "safe_point_fallback": list(spawn),
        }
        existing = parse_scene(layout, grids={path: ground})
    if not existing.arrival_only or existing.exit_to != leg.source:
        raise ValueError(f"Passage {leg.mission_id} has an incompatible existing copy")
    target = None
    if leg.return_area is not None:
        target = existing.ground.resolve_entry(leg.return_area)
        route_to(existing, existing.spawn, MissionArea(target, 0.6), dry_only=True)
    return existing, layout, target


@cache_catalog_reads()
def attach(configs, pack, apk, schema, output):
    """Publish a new world with the selected passages and no unrelated quest changes.

    Args:
        configs: Editable world then its launch support layers.
        pack: Authored travel passages.
        apk: Local numeric table source.
        schema: Matching numeric table schema.
        output: New local world path.

    Returns:
        Installed passage IDs and effective mission count.

    Raises:
        FileExistsError: The output path is already used.
        ValueError: The base world or composed passages are inconsistent.
    """
    if output.exists():
        raise FileExistsError(output)
    owner = configs[0]
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    verify_passages(root, pack, apk, schema)
    previous = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    rebase_owner_paths(document, owner.parent)
    profiles = document["scenario"]["profiles"]
    raw_scenes = {
        entry["class_id"]: entry
        for entry in (profiles["scene"], *profiles["extra_scene"])
        if isinstance(entry, dict)
    }
    rows = []
    installed = set(previous)
    for leg in pack.legs:
        if leg.mission_id in installed or leg.parent not in installed:
            raise ValueError(
                f"Passage {leg.mission_id} must have an installed earlier prerequisite"
            )
        source = scenes[leg.source]
        if not source.supports_public_return or not source.require_ground_contact:
            raise ValueError(f"Passage {leg.mission_id} needs a grounded public source")
        raw_source = raw_scenes.get(leg.source)
        prior = previous.get(leg.parent)
        report = prior.turn_in_npc if prior is not None else None
        origin = report.area.position if report is not None and report.scene_class == leg.source else None
        contact, actor = public_contact(root, leg, source, raw_source, origin=origin)
        copy, layout, target = private_copy(
            root, leg, scenes.get(leg.destination), contact
        )
        if actor is not None:
            raw_source.setdefault("npcs", []).append(actor)
        if layout is not None:
            profiles["extra_scene"].append(layout)
        scenes[leg.destination] = copy
        rows.append(travel_mission(leg, contact, target))
        installed.add(leg.mission_id)
    profiles["quest"].extend(rows)
    with staged_toml(output, document) as stage:
        _, primary, combined = load_profile([stage, *configs[1:]])
        parsed = parse_missions(combined["quest"])
        if set(parsed) != installed or any(
            parsed[key] != rule for key, rule in previous.items()
        ):
            raise ValueError("Travel composition changed an unrelated mission")
        registered = {
            scene.class_id: scene for scene in (primary, *combined["extra_scenes"])
        }
        for leg in pack.legs:
            validate_arrival_scene(parsed[leg.mission_id], registered)
        publish_profiles(((stage, output),))
    return {"added": [leg.mission_id for leg in pack.legs], "loaded": len(parsed)}


def main(argv=None):
    """Compile the selected local copy passages and print their installed IDs.

    Args:
        argv: Optional explicit command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World owner first, then support layers",
    )
    for option in ("pack", "apk", "schema", "world-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        Pack.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
