"""Install original checked movement routes in a new local acceptance world."""

import argparse
import json
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Literal

import tomlkit
from acceptance_navigation import route_to
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile, toml_values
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
from pwm.config.profile_fields import Distance, Id
from pwm.config.quests import MissionId
from pwm.game.global_flight import practice_air_move, practice_surface
from pwm.game.global_missions import MissionArea, parse_missions, validate_arrival_scene
from pwm.game.movement_routes import movement_routes
from pydantic import Field

XZ = Annotated[list[int | float], Field(min_length=2, max_length=2)]
TABLES = ("MisBase", "MisLimit", "MisBonus", "MisCopyScene", "AircraftBase")
SCENE_FIELDS = (
    "Type",
    "CopySceneID",
    "SourceSceneClass",
    "ScenePolesInfo",
    "Entry_x",
    "Entry_y",
    "Entry_z",
)


class Stop(Model):
    """Mission and independently authored horizontal target coordinates."""

    id: MissionId
    xz: XZ


class MovementRoutePack(Model):
    """Source bindings and route geometry policy for one personal copy."""

    source: Id
    copy_scene: Id
    copy_logic: Id
    parent: MissionId
    legacy_parent: MissionId
    report: MissionId
    npc: Id
    actor: Id
    contact_xz: XZ
    mode: Literal["jump", "fly"]
    minimum_level: Id
    radius: Distance
    takeoff_radius: Distance | None = None
    aircraft: Id | None = None
    height: Annotated[int | float, Field(gt=0, le=6)] | None = None
    steps: Annotated[list[Stop], Field(min_length=2)]


class Pack(Model):
    """One or more independently admitted movement routes."""

    routes: Annotated[list[MovementRoutePack], Field(min_length=1)]


def verify_source(route, links, mounted, tables, jobs):
    """Require the selected catalog chain, minimum, source copy and empty step awards.

    Args:
        route: Authored route whose numeric source references are checked.
        links: Mounted server and client mission graph.
        mounted: Local catalog's mission rows with script and flag references.
        tables: Matching offline numeric tables indexed by name.
        jobs: Professions supported by the current world.

    Raises:
        ValueError: A movement policy or source binding disagrees with the selected release.
    """
    ids = [step.id for step in route.steps]
    jump = route.mode == "jump"
    if (
        len({*ids, route.parent, route.legacy_parent, route.report}) != len(ids) + 3
        or jump != (route.takeoff_radius is not None)
        or jump == (route.aircraft is not None)
        or jump == (route.height is not None)
    ):
        raise ValueError(f"Invalid movement policy for copy {route.copy_scene}")
    for parent, key, successor in zip(
        (route.parent, *ids),
        (*ids, route.report),
        (*ids[1:], route.report, None),
        strict=True,
    ):
        client, next_ids, types = links[key]
        base = tables["MisBase"][key]
        expected_kind = 7 if key == ids[0] else 3 if key == route.report else 5
        if (
            client
            or key not in links[parent][1].values()
            or successor is not None
            and successor not in next_ids.values()
            or tuple(types) != (4, expected_kind)
            or int(mounted[key]["ScriptID"]) != 3302
            or any(
                int(mounted[key][field]) != base["m_" + field]
                for field in ("LimitID", "BonusID")
            )
            or (base["m_MisType"], base["m_LogicType"]) != (4, expected_kind)
            or limit_fields(tables["MisLimit"][base["m_LimitID"]])
            != (
                {"PreMisIDOr": [parent]}
                | ({"LowLevel": route.minimum_level} if route.minimum_level > 1 else {})
            )
        ):
            raise ValueError(
                f"Movement mission {key} has incompatible source links or admission"
            )
        if key != route.report:
            bonus = tables["MisBonus"][base["m_BonusID"]]
            if (
                any(fixed_rewards(base["m_BonusID"], bonus).values())
                or bonus.get("m_TitleID", -1) > 0
            ):
                raise ValueError(
                    f"Movement mission {key} has a source reward to review"
                )
    base = tables["MisBase"][ids[0]]
    copy = tables["MisCopyScene"][route.copy_logic]
    if base["m_LogicID"][0] != route.copy_logic or (
        copy["m_EnterSceneID"],
        copy["m_SceneID"],
        copy["m_EnterNpcDataID"],
    ) != (route.source, route.copy_scene, route.npc):
        raise ValueError(
            f"Movement mission {ids[0]} does not enter the configured copy"
        )
    if route.aircraft is not None:
        allowed = tables["AircraftBase"][route.aircraft]["m_ProfessionReq"]
        if not jobs or any(job >= len(allowed) or allowed[job] != 0 for job in jobs):
            raise ValueError(
                f"Configured flight aircraft {route.aircraft} is restricted in this world"
            )


def projected_surface(ground, xz, *, highest=False):
    """Resolve an authored horizontal point onto a validated POLE surface.

    Args:
        ground: Local POLE geometry for the public or private map.
        xz: Authored horizontal position.
        highest: Whether the flight area uses the topmost solid layer.

    Returns:
        The projected world position.

    Raises:
        ValueError: The authored point has no unambiguous supported surface.
    """
    x, z = xz
    point = practice_surface(ground, (x, 0, z), highest=highest)
    if point is None:
        raise ValueError(f"Movement route has no usable POLE surface at {xz}")
    return point


def movement_rows(route, spawn, targets, contact):
    """Build the public entry and ordered private mission rules for one route.

    Args:
        route: Authored route IDs, admission and target radii.
        spawn: Grounded point where the copy assigns a newly admitted role.
        targets: Projected checkpoint positions in order.
        contact: Checked public mission actor and interaction area.

    Returns:
        Raw quest records accepted by the normal scenario profile loader.
    """
    rows = []
    previous_id, origin = route.parent, spawn
    next_ids = [*(step.id for step in route.steps[1:]), route.report]
    for step, point, successor in zip(route.steps, targets, next_ids, strict=True):
        checkpoint = {
            "mode": route.mode,
            "position": list(point),
            "radius": route.radius,
        }
        if route.mode == "jump":
            checkpoint["departure"] = {
                "position": list(origin),
                "radius": route.takeoff_radius,
            }
        action = {"movement_checkpoint": checkpoint}
        row = {
            "mission_id": step.id,
            "scene_class": route.copy_scene,
            "npc": None,
            "action": action,
            "prerequisite_id": previous_id,
            "auto_accept_next": successor,
        }
        if not rows:
            action["arrival_scene"] = route.copy_scene
            row.update(scene_class=route.source, npc=contact)
            if route.minimum_level > 1:
                row["access"] = {"min_level": route.minimum_level}
        rows.append(row)
        previous_id, origin = step.id, point
    return rows


def compile_route(root, route, scenes, professions, attrs):
    """Project authored contacts and checkpoints into the active local terrain.

    Args:
        root: Mounted numeric tables and POLE geometry.
        route: Authored route to assemble.
        scenes: Installed scene templates indexed by class ID.
        professions: Profession IDs supported in the profile.
        attrs: Verified numeric source for the public NPC.

    Returns:
        Public actor, checked copy profile, and ordered checkpoint objectives.

    Raises:
        ValueError: A scene, ground path, contact or flight segment is incompatible.
    """
    src = scenes[route.source]
    if (
        not src.require_ground_contact
        or not src.supports_public_return
        or route.copy_scene in scenes
    ):
        raise ValueError(
            f"Copy {route.copy_scene} requires a grounded public source and a free destination"
        )
    row = localized_rows(root, "SceneClass", {route.copy_scene}, SCENE_FIELDS)[
        route.copy_scene
    ]
    path, ground = mounted_ground(root, row, route.copy_scene)
    if (
        row["Type"] != "2"
        or int(row["CopySceneID"]) <= 0
        or int(row["SourceSceneClass"]) != route.source
        or ground.payload != src.ground.payload
        or any(
            actor.server_id == route.actor or actor.data_id == route.npc
            for actor in src.npcs
        )
        or (attrs["NpcType"], attrs["ForceId"], attrs["CombatNPC"]) != ("0", "1", "0")
    ):
        raise ValueError(
            f"Copy {route.copy_scene} does not match the mounted public map and actor"
        )
    entrance = projected_surface(src.ground, route.contact_xz)
    contact = {"data_id": route.npc, "position": list(entrance), "radius": 0.8}
    route_to(src, src.spawn, MissionArea(entrance, contact["radius"]), dry_only=True)
    npc = {
        "server_id": route.actor,
        "data_id": route.npc,
        "position": list(entrance),
        "level": int(attrs["Level"]),
        "force": 1,
    }
    spawn = ground.resolve_entry(tuple(float(row[f"Entry_{axis}"]) for axis in "xyz"))
    copy = {
        "class_id": route.copy_scene,
        "spawn": list(spawn),
        "ground_poles": str(path),
        "move_speed": 3.6,
        "require_ground_contact": True,
        "arrival_only": True,
        "exit_to": route.source,
        "exit_position": list(entrance),
        "safe_point_fallback": list(spawn),
    }
    fly = route.mode == "fly"
    targets = [projected_surface(ground, step.xz, highest=fly) for step in route.steps]
    if fly:
        copy["practice_flight"] = {
            "aircraft_id": route.aircraft,
            "professions": professions,
            "highest_surface": True,
        }
        targets = [(x, y + route.height, z) for x, y, z in targets]
        takeoff = (spawn[0], spawn[1] + 2, spawn[2])
        if not all(
            practice_air_move(ground, start, end, highest=True)
            for start, end in pairwise([takeoff, *targets])
        ):
            raise ValueError(
                f"Copy {route.copy_scene} contains an unsupported flight segment"
            )
    else:
        copy["practice_jump"] = True
        if not all(
            ground.supports_grounded_move(start, end)
            for start, end in pairwise([spawn, *targets])
        ):
            raise ValueError(
                f"Copy {route.copy_scene} cannot recover its intermediate jump departure points on foot"
            )
    return npc, copy, movement_rows(route, spawn, targets, contact)


def rebase_owner_paths(document, directory):
    """Anchor inherited local references when writing the world in another directory.

    Args:
        document: Editable TOML document defining the original world.
        directory: Directory the original world used for relative inputs.
    """

    def anchor(value):
        """Resolve inherited local filenames and leave inline null markers in place."""
        if isinstance(value, str):
            return str((directory / value).resolve())
        if isinstance(value, list):
            return [anchor(item) for item in value]
        return value

    scenario = document["scenario"]
    for key, value in scenario.get("inputs", {}).items():
        scenario["inputs"][key] = anchor(value)
    profiles = scenario["profiles"]
    for key, value in profiles.items():
        if (
            isinstance(value, str)
            or key == "quest"
            and isinstance(value, list)
            and all(isinstance(item, str) for item in value)
        ):
            profiles[key] = anchor(value)
    for entry in ("scene", "home_scene"):
        profile = profiles.get(entry)
        if not isinstance(profile, dict):
            continue
        for field in ("ground_poles", "ground_mesh"):
            if field in profile:
                profile[field] = anchor(profile[field])
    for index, scene in enumerate(profiles.get("extra_scene", ())):
        if isinstance(scene, str):
            profiles["extra_scene"][index] = anchor(scene)
        else:
            for field in ("ground_poles", "ground_mesh"):
                if field in scene:
                    scene[field] = anchor(scene[field])
    if (
        isinstance(chat := profiles.get("bigworld_chat"), dict)
        and "relay_directory" in chat
    ):
        chat["relay_directory"] = anchor(chat["relay_directory"])


def replace_report(old, route, contact, successor):
    """Bind new reports to the completed route and preserve the earlier payout fields.

    Args:
        old: Existing report owned by the editable world.
        route: Current route and expected earlier predecessor.
        contact: New checked contact in the public source map.
        successor: Last checkpoint that now opens the report.

    Returns:
        Report record with the legacy prerequisite available only to started records.

    Raises:
        ValueError: The installed report is not the expected old configuration.
    """
    if (
        old["prerequisite_id"] != route.legacy_parent
        or old["action"] != {"speak": True}
        or "auto_accept_next" in old
    ):
        raise ValueError(f"Unexpected installed report {route.report}")
    return old | {
        "scene_class": route.source,
        "npc": contact,
        "turn_in_npc": contact,
        "prerequisite_id": successor,
        "legacy_predecessor_id": route.legacy_parent,
    }


@cache_catalog_reads()
def attach(configs, pack, apk, schema, output):
    """Write a new world and validate all effective quests and terrain before publication.

    Args:
        configs: Editable world followed by its support layers.
        pack: Reviewed author choices for the movement routes.
        apk: Local numeric table bundle for this release.
        schema: Local numeric table schema for the same release.
        output: New local world filename, which may be in a separate directory.

    Returns:
        Added quest IDs, rebound report IDs, and the total ordinary mission count.

    Raises:
        ValueError: The selected world or mounted data is incompatible with the pack.
        FileExistsError: The output already exists.
    """
    owner = configs[0]
    if output in configs or output.exists():
        raise FileExistsError(output)
    launch, primary, options = load_profile(configs)
    previous = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    professions = sorted({profession for profession, _ in options["creation_models"]})
    root = Path(launch["game_profession_cdn_root"])
    links = read_mission_links(root)
    mounted = read_mission_server_rows(root)
    attrs = localized_rows(
        root,
        "NpcAttr",
        {route.npc for route in pack.routes},
        ("NpcType", "Level", "ForceId", "CombatNPC"),
    )
    tables = {
        name: rows
        for name, (rows, _) in load_tables(
            apk, schema.read_text(encoding="utf-8-sig"), TABLES
        ).items()
    }
    doc = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    rebase_owner_paths(doc, owner.parent)
    profiles = doc["scenario"]["profiles"]
    raw_scenes = {
        row["class_id"]: row for row in profiles["extra_scene"] if isinstance(row, dict)
    }
    raw_missions = {row["mission_id"]: row for row in profiles["quest"]}
    additions, reports, installed_copies = {}, {}, set()
    for route in pack.routes:
        verify_source(route, links, mounted, tables, professions)
        ids = {step.id for step in route.steps}
        if (
            ids.intersection(previous.keys() | additions.keys())
            or route.report in reports
            or route.copy_scene in installed_copies
            or route.report not in raw_missions
            or route.source not in raw_scenes
        ):
            raise ValueError(
                f"Movement route is already configured or its owner is unavailable for copy {route.copy_scene}"
            )
        npc, copy, quests = compile_route(
            root, route, scenes, professions, attrs[route.npc]
        )
        raw_scenes[route.source].setdefault("npcs", []).append(npc)
        profiles["extra_scene"].append(copy)
        installed_copies.add(route.copy_scene)
        contact = quests[0]["npc"]
        reports[route.report] = (
            quests,
            replace_report(
                raw_missions[route.report].unwrap(), route, contact, route.steps[-1].id
            ),
        )
        additions.update({row["mission_id"]: row for row in quests})
    merged = []
    for key, row in raw_missions.items():
        if key in reports:
            quests, report = reports[key]
            merged.extend(toml_values(quest) for quest in quests)
            merged.append(report)
        else:
            merged.append(row)
    profiles["quest"] = merged
    with staged_toml(output, doc) as stage:
        _, primary, combined = load_profile([stage, *configs[1:]])
        parsed = parse_missions(combined["quest"])
        if set(parsed) != previous.keys() | additions.keys() or any(
            parsed[key] != previous[key] for key in previous.keys() - reports.keys()
        ):
            raise ValueError("Movement route composition changed an unrelated mission")
        registered = {
            scene.class_id: scene for scene in (primary, *combined["extra_scenes"])
        }
        routes = movement_routes(
            parsed, registered, scene_players=combined.get("scene_players", False)
        )
        for copy in installed_copies:
            validate_arrival_scene(routes[copy].entry, registered)
        publish_profiles(((stage, output),))
    return {
        "added": sorted(additions),
        "reports": sorted(reports),
        "loaded": len(parsed),
    }


def main(argv=None):
    """Compile the selected routes using local source data and print the installed IDs.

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
