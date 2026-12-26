"""Install source-bound timed mission rooms and their checked public contacts."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from math import dist
from pathlib import Path
from typing import Annotated, Literal

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_guild_commissions import dictionary_point
from attach_quest_attuned import contact
from attach_quest_defeats import (
    CONTACT_RADIUS,
    append_scene_actors,
    combat_output_owner,
    staged_toml,
    trial_points,
)
from attach_quest_dialogues import contact_point, load_profile
from attach_quest_progression_levels import grounded_position, publish_profiles
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from prepare_quest_world import relocate_document
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Id, Point
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions
from pydantic import Field


class ClientStep(Model):
    """Describe a timed native client action preceding the room entry."""

    id: Id
    position: Point
    seconds: Id


class Episode(Model):
    """Author a checked arena, local damage and the exact native contacts."""

    id: Id
    role: Literal["survive", "defend"]
    scene: Id
    room: Id
    interval: Id
    seconds: Id
    damage: Id
    opponents: Annotated[list[Id], Field(min_length=1, max_length=9)]
    enemy_hp: Id
    scripted_opponents: list[Id] = Field(default_factory=list)
    ward: Id | None = None
    ward_hp: Id | None = None
    goal: Literal["hold", "eliminate"] = "hold"
    entry: Point | None = None
    report: Point | None = None
    arena: Point
    continuation: Id | None = None
    area_step: ClientStep | None = None


class TrialPack(Model):
    """Reserve stable actor identities for a timed mission package."""

    actor_base: Id
    episodes: Annotated[list[Episode], Field(min_length=1)]


def resolve_episodes(root, apk, schema, pack, balance, installed):
    """Verify typed rooms, admission receipts and required survival intervals."""
    ids = {episode.id for episode in pack.episodes}
    if ids & installed.keys() or len(ids) != len(pack.episodes):
        raise ValueError("Timed trials require distinct new mission IDs")
    graph, refs = read_mission_links(root), read_mission_server_rows(root)
    contacts = read_mission_contacts(root, ids)
    counts = progress_counts(root, ids)
    plans = {key: goal for goal in balance.goals for key in goal.ids}
    tables = load_tables(
        apk, schema.read_text(encoding="utf-8-sig"), ("MisLimit", "MisCopyScene")
    )
    limits, copies = (tables[name][0] for name in ("MisLimit", "MisCopyScene"))
    rooms, result = {}, {}
    for entry in pack.episodes:
        source, loc, goal = refs[entry.id], contacts[entry.id], plans[entry.id]
        local, successor, (_, kind) = graph[entry.id]
        rule = limits[int(source["LimitID"])]
        parents = [value for value in rule["m_PreMisIDOr"] if value > 0]
        if (
            local
            or rule["m_IsLoop"] > 0
            or len(parents) != 1
            or any(
                value > 0
                for key in ("m_PreMisIDAnd", "m_PreMisIDNot")
                for value in rule[key]
            )
            or entry.area_step is None
            and set(parents) - (installed.keys() | result.keys())
            or not set(entry.scripted_opponents).issubset(entry.opponents)
            or counts[entry.id] != [1]
            or goal.kind != entry.role
            or entry.role == "survive"
            and (goal.seconds != entry.seconds or entry.ward is not None)
            or entry.role == "defend"
            and not entry.ward
            or bool(entry.ward) != bool(entry.ward_hp)
            or entry.continuation is not None
            and successor.get("NextMisID0") != entry.continuation
        ):
            raise ValueError(f"Native trial conditions changed for {entry.id}")
        parent = parents[0]
        if (step := entry.area_step) is not None:
            parent = resolve_area_step(
                root, step, entry, parent, graph, refs, limits, installed
            )
        auto_report = bool(int(source["AutoComit"]))
        report = None
        giver = None
        if entry.room in rooms:
            if (
                kind != 12
                or rooms[entry.room].continuation != entry.id
                or parent != rooms[entry.room].id
                or not int(source["AutoAccept"])
                or not auto_report
                or entry.entry is not None
                or entry.report is not None
                or entry.arena != rooms[entry.room].arena
            ):
                raise ValueError(
                    f"Timed continuation {entry.id} has no verified first phase"
                )
        else:
            route = copies[int(source["LogicID0"])]
            giver_id = route["m_EnterNpcDataID"]
            if (
                kind != 7
                or int(source["AutoAccept"])
                or route["m_SceneID"] != entry.room
                or route["m_EnterSceneID"] != entry.scene
                or route["m_EnterNpcIsFly"]
                or int(loc["AceptNpcDataID"]) != giver_id
                or int(loc["AceptNpcSceneID"]) != entry.scene
                or giver_id <= 0
            ):
                raise ValueError(f"Typed copy entry changed for {entry.id}")
            hint = tuple(route[f"m_EnterPos{axis}"] for axis in "XYZ")
            giver = (giver_id, entry.entry or hint)
            if not auto_report:
                if (
                    int(loc["ComitNpcSceneID"]) != entry.scene
                    or int(loc["ComitNpcDataID"]) <= 0
                ):
                    raise ValueError(f"Missing native report contact for {entry.id}")
                report = (
                    int(loc["ComitNpcDataID"]),
                    entry.report or dictionary_point(loc, "Comit"),
                )
            rooms[entry.room] = entry
        result[entry.id] = (
            parent,
            max(1, rule["m_LowLevel"]),
            giver,
            report,
            auto_report,
            goal.pay,
        )
    return result


def resolve_area_step(root, step, entry, step_parent, graph, refs, limits, installed):
    """Check a native public action between the documented report and room."""
    spec = refs[step.id]
    (prior,) = (
        value for value in limits[int(spec["LimitID"])]["m_PreMisIDOr"] if value > 0
    )
    target = read_mission_contacts(root, {step.id})[step.id]
    native = dictionary_point(target, "Tar", "0")
    previous = installed.get(prior)
    report = previous.turn_in_npc if previous is not None else None
    if (
        step_parent != step.id
        or graph[step.id] != (True, {"NextMisID0": entry.id}, (4, 14))
        or graph[prior][1].get("NextMisID0") != step.id
        or int(target["TarNpcSceneID0"]) != entry.scene
        or dist(native, step.position) > 0.3
        or entry.continuation is not None
        or report is None
        or report.scene_class != entry.scene
        or report.data_id != int(target["AceptNpcDataID"])
    ):
        raise ValueError(
            f"Trial {entry.id} has no verified client action after its public report"
        )
    return prior


def checked_rooms(root, pack, installed_scenes, profile):
    """Mount new personal rooms using the corresponding physical source terrain."""
    definitions = {
        row["class_id"]: row
        for row in (profile["scene"], *profile["extra_scene"])
        if isinstance(row, dict)
    }
    scenes = installed_scenes.copy()
    mapped = {entry.room: entry.scene for entry in pack.episodes}
    terrain = localized_rows(
        root, "SceneClass", mapped.keys() | set(mapped.values()), ("ScenePolesInfo",)
    )
    for entry in pack.episodes:
        if entry.room in scenes:
            if entry.room in installed_scenes:
                raise ValueError(f"Copy class {entry.room} is already in use")
            continue
        origin, source = scenes[entry.scene], definitions[entry.scene]
        if (
            not origin.supports_public_return
            or terrain[entry.room]["ScenePolesInfo"].casefold()
            != terrain[entry.scene]["ScenePolesInfo"].casefold()
        ):
            raise ValueError(
                f"Copy class {entry.room} needs the same verified map surface as its public entrance"
            )
        spawn = grounded_position(origin, entry.arena)
        room = {
            "class_id": entry.room,
            "spawn": list(spawn),
            "safe_point_fallback": list(spawn),
            "exit_to": entry.scene,
            "personal_copy": True,
            "require_ground_contact": True,
            "move_speed": origin.move_speed or 3.6,
            "ground_poles": source["ground_poles"],
        }
        if "ground_mesh" in source:
            room["ground_mesh"] = source["ground_mesh"]
        profile["extra_scene"].append(tomlkit.item(room))
        scenes[entry.room] = Scene(
            entry.room,
            spawn,
            safe_point_fallback=spawn,
            exit_to=entry.scene,
            personal_copy=True,
            require_ground_contact=True,
            move_speed=origin.move_speed or 3.6,
            ground=origin.ground,
            ground_mesh=origin.ground_mesh,
        )
    return scenes


def stage_episode(
    entry, resolved, scenes, professions, attributes, pack, actors, occupied, entrance
):
    """Place the chosen opponents and protected actor on walkable authored surfaces."""
    parent, level, giver, report, auto_report, pay = resolved
    room, source = scenes[entry.room], scenes[entry.scene]
    actor_start = pack.actor_base + entry.id * 24

    def place(slot, model, scene, location, *, enemy=False):
        """Allocate one validated actor without moving a previously installed spawn."""
        data = attributes[model]
        force = int(data["ForceId"])
        point = grounded_position(scene, location)
        if (
            (
                enemy
                and (
                    force not in (2, 3)
                    or int(data["CombatNPC"])
                    != (0 if model in entry.scripted_opponents else 1)
                )
            )
            or (not enemy and force != 1)
            or actor_start + slot in occupied
            or any(
                dist(actor.position, point) <= CONTACT_RADIUS
                for actor in (*scene.npcs, *actors[scene.class_id])
            )
        ):
            raise ValueError(
                f"Invalid staged actor {model} in trial {entry.id} at {point}"
            )
        actor = SceneNpc(actor_start + slot, model, point, int(data["Level"]), force)
        actors[scene.class_id].append(actor)
        occupied.add(actor.server_id)
        return actor

    npc, recipient = None, None
    if giver:
        if entry.area_step is not None:
            position = grounded_position(source, giver[1])
            (npc,) = (
                candidate
                for candidate in source.npcs
                if candidate.data_id == giver[0]
                and dist(candidate.position, position) < CONTACT_RADIUS
            )
        else:
            npc = place(0, giver[0], source, giver[1])
        start = contact_point(source, source.spawn, npc, CONTACT_RADIUS)
        if report:
            recipient = (
                npc if report[0] == giver[0] else place(1, report[0], source, report[1])
            )
            contact_point(source, start, recipient, CONTACT_RADIUS)
        entrance[entry.room] = npc.position
    start_point = entrance[entry.room]
    battle_models = [*entry.opponents, *([entry.ward] if entry.ward else [])]
    points = trial_points(
        replace(room, npcs=tuple(actors[room.class_id])), len(battle_models)
    )
    battle = [
        place(index, model, room, point, enemy=index < 2 + len(entry.opponents))
        for index, (model, point) in enumerate(
            zip(battle_models, points, strict=True), start=2
        )
    ]
    enemies = battle[: len(entry.opponents)]
    encounter = {
        "goal": entry.goal,
        "seconds": entry.seconds,
        "pulse_seconds": entry.interval,
        "damage": entry.damage,
        "auto_report": auto_report,
    }
    if entry.ward:
        encounter.update(
            protected_actor=battle[-1].server_id, protected_hp=entry.ward_hp
        )
    row = {
        "mission_id": entry.id,
        "scene_class": entry.scene,
        "prerequisite_id": parent,
        "npc": contact(npc, CONTACT_RADIUS) if npc is not None else {"json_null": True},
        "action": {
            "copy_scene": {
                "scene_class": entry.room,
                "professions": professions,
                "min_level": level,
                "excluded_missions": [],
                "defeat_targets": [actor.server_id for actor in enemies],
                "return_position": list(start_point),
                "encounter": encounter,
                "enter_on_accept": npc is not None,
            }
        },
    }
    if recipient is not None:
        row["turn_in_npc"] = contact(recipient, CONTACT_RADIUS)
    if (step := entry.area_step) is not None:
        area = MissionArea(grounded_position(source, step.position), 0.6)
        stop = route_to(source, start, area, dry_only=True)[-1]
        contact_point(source, stop, npc, CONTACT_RADIUS)
        row["area_prerequisite"] = {
            "area_mission_id": step.id,
            "scene_class": entry.scene,
            "areas": [
                {
                    "position": list(area.position),
                    "radius": area.radius,
                    "seconds": step.seconds,
                }
            ],
        }
    if entry.continuation is not None:
        row["auto_accept_next"] = entry.continuation
    targets = [
        {
            "scene_class": room.class_id,
            "server_id": actor.server_id,
            "hp": entry.enemy_hp,
            "experience": 0,
            "requires_mission": entry.id,
        }
        for actor in enemies
    ]
    return row, pay, targets


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Validate and publish the authored room layers beside their source owners."""
    owner = configs[0]
    combat_owner = combat_output_owner(configs, output, combat_output)
    pack = TrialPack.model_validate(read_profile_document(policy))
    balance = BalancePlan.model_validate(
        read_profile_document(policy.with_name("quest-balance.toml"))
    )
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    installed = parse_missions(options["quest"])
    resolved = resolve_episodes(root, apk, schema, pack, balance, installed)
    world = relocate_document(owner, output.parent, arguments=launch)
    combat = relocate_document(combat_owner, combat_output.parent, arguments=launch)
    world_profile = world["scenario"]["profiles"]
    installed_scenes = {
        scene.class_id: scene for scene in (primary, *options["extra_scenes"])
    }
    scenes = checked_rooms(root, pack, installed_scenes, world_profile)
    professions = sorted({key for key, _ in options["creation_models"]})
    models = {
        key
        for entry in pack.episodes
        for key in (
            *entry.opponents,
            entry.ward,
            *(pair[0] for pair in resolved[entry.id][2:4] if pair),
        )
        if key is not None
    }
    attributes = localized_rows(
        root, "NpcAttr", models, ("Level", "CombatNPC", "ForceId"), integers=True
    )
    actors, rows, targets = defaultdict(list), [], []
    occupied = {actor.server_id for scene in scenes.values() for actor in scene.npcs}
    entrance = {}
    with cache_route_searches():
        for entry in pack.episodes:
            row, pay, added = stage_episode(
                entry,
                resolved[entry.id],
                scenes,
                professions,
                attributes,
                pack,
                actors,
                occupied,
                entrance,
            )
            rows.append(row | balance.payouts[pay].model_dump(exclude_none=True))
            targets.extend(added)
    world_profile["quest"].extend(tomlkit.item(row) for row in rows)
    append_scene_actors(world, actors)
    combat_section = combat["scenario"]["profiles"]["combat"]
    combat_section["targets"] = [*combat_section.get("targets", []), *targets]
    with (
        staged_toml(output, world) as first,
        staged_toml(combat_output, combat) as second,
    ):
        layers = [
            first if file == owner else second if file == combat_owner else file
            for file in configs
        ]
        _, scene, reloaded = load_profile(layers)
        mounted = parse_missions(reloaded["quest"])
        added_ids = {row["mission_id"] for row in rows}
        if mounted.keys() != installed.keys() | added_ids or any(
            mounted[key] != prior for key, prior in installed.items()
        ):
            raise ValueError("Timed encounters changed an installed mission")
        parse_combat(
            reloaded["combat"],
            {map_.class_id: map_ for map_ in (scene, *reloaded["extra_scenes"])},
            mounted,
        )
        publish_profiles(((first, output), (second, combat_output)))
    return {
        "missions": sorted(added_ids),
        "rooms": sorted(scenes.keys() - installed_scenes.keys()),
        "regular_total": len(mounted),
    }


def main():
    """Compile the selected timed encounter pack using mounted numeric resources."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--schema", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--combat-output", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            attach(
                args.config,
                args.pack,
                args.apk,
                args.schema,
                args.output,
                args.combat_output,
            )
        )
    )


if __name__ == "__main__":
    main()
