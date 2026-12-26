"""Install personal copy encounters with separate, ordered battle groups."""

import argparse
import json
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import cache_route_searches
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
from attach_quest_timed_encounters import checked_rooms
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
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import parse_missions
from pydantic import Field


class Battle(Model):
    """Provide roster models and reachable source or arena locations."""

    id: Id
    scene: Id
    room: Id
    arena: Point
    report: Point
    groups: Annotated[list[list[Id]], Field(min_length=2, max_length=3)]


class BattlePack(Model):
    """Reserve stable actor identities and pressure for the authored fights."""

    actor_base: Id
    enemy_hp: Id
    episodes: Annotated[list[Battle], Field(min_length=1)]


def read_source(root, apk, schema, pack, installed, balance):
    """Bind the primary typed copy, real issuer and legal progress slots."""
    keys = {entry.id for entry in pack.episodes}
    if keys & installed.keys() or len(keys) != len(pack.episodes):
        raise ValueError("A grouped copy must be an unassigned mission")
    refs, graph = read_mission_server_rows(root), read_mission_links(root)
    counts, contacts = progress_counts(root, keys), read_mission_contacts(root, keys)
    tables = load_tables(
        apk, schema.read_text(encoding="utf-8-sig"), ("MisLimit", "MisCopyScene")
    )
    limits, routes = (tables[name][0] for name in ("MisLimit", "MisCopyScene"))
    goals = {key: goal for goal in balance.goals for key in goal.ids}
    result = {}
    for entry in pack.episodes:
        source, loc, goal = refs[entry.id], contacts[entry.id], goals[entry.id]
        limit = limits[int(source["LimitID"])]
        route = routes[int(source["LogicID0"])]
        parents = [key for key in limit["m_PreMisIDOr"] if key > 0]
        if (
            graph[entry.id][0]
            or graph[entry.id][2][1] != 7
            or goal.kind != "combat_encounter"
            or counts[entry.id] != goal.counts
            or goal.counts != list(map(len, entry.groups))
            or len(parents) != 1
            or parents[0] not in installed
            or limit["m_IsLoop"] > 0
            or int(source["AutoAccept"])
            or int(source["AutoComit"])
            or any(
                key > 0
                for name in ("m_PreMisIDAnd", "m_PreMisIDNot")
                for key in limit[name]
            )
            or route["m_EnterNpcIsFly"]
            or route["m_EnterSceneID"] != entry.scene
            or route["m_SceneID"] != entry.room
            or route["m_EnterNpcDataID"] != int(loc["AceptNpcDataID"])
            or int(loc["ComitNpcSceneID"]) != entry.scene
            or int(loc["ComitNpcDataID"]) <= 0
            or sum(map(len, entry.groups)) > 22
        ):
            raise ValueError(
                f"Grouped copy {entry.id} has different source conditions or targets"
            )
        result[entry.id] = (
            parents[0],
            max(1, limit["m_LowLevel"]),
            route["m_EnterNpcDataID"],
            int(loc["ComitNpcDataID"]),
            goal.pay,
        )
    return result


def stage(root, pack, bindings, scenes, professions, balance):
    """Construct exact guarded groups, preserving the previous quest's report actor."""
    models = {
        model for entry in pack.episodes for group in entry.groups for model in group
    }
    models.update(row[3] for row in bindings.values())
    attributes = localized_rows(
        root, "NpcAttr", models, ("Level", "CombatNPC", "ForceId"), integers=True
    )
    allocated = {npc.server_id for map_ in scenes.values() for npc in map_.npcs}
    actors, rows, targets = {}, [], []
    for entry in pack.episodes:
        parent, minimum, giver_id, report_id, pay = bindings[entry.id]
        source, room = scenes[entry.scene], scenes[entry.room]
        start = pack.actor_base + entry.id * 24
        (giver,) = (npc for npc in source.npcs if npc.data_id == giver_id)
        traits = attributes[report_id]
        location = grounded_position(source, entry.report)
        if int(traits["ForceId"]) != 1 or start in allocated:
            raise ValueError(f"Grouped copy {entry.id} requires a compatible report")
        reporter = SceneNpc(start, report_id, location, int(traits["Level"]), 1)
        if any(
            npc.server_id == reporter.server_id or npc.position == location
            for npc in source.npcs
        ):
            raise ValueError(f"Report position is already occupied for {entry.id}")
        actors.setdefault(entry.scene, []).append(reporter)
        allocated.add(reporter.server_id)
        path_start = contact_point(source, source.spawn, giver, CONTACT_RADIUS)
        contact_point(source, path_start, reporter, CONTACT_RADIUS)
        positions = trial_points(room, sum(map(len, entry.groups)))
        groups, defeated = [], []
        for models_in_group in entry.groups:
            current = []
            for model in models_in_group:
                traits = attributes[model]
                force = int(traits["ForceId"])
                key = start + 1 + len(defeated) + len(current)
                if (
                    force not in (2, 3)
                    or int(traits["CombatNPC"]) != 1
                    or key in allocated
                ):
                    raise ValueError(
                        f"Grouped copy actor {key} cannot use model {model}"
                    )
                npc = SceneNpc(key, model, next(positions), int(traits["Level"]), force)
                actors.setdefault(entry.room, []).append(npc)
                allocated.add(key)
                target = {
                    "scene_class": entry.room,
                    "server_id": key,
                    "hp": pack.enemy_hp,
                    "experience": 0,
                    "requires_mission": entry.id,
                }
                if defeated:
                    target["requires_defeated"] = defeated.copy()
                targets.append(target)
                current.append(key)
            groups.append(current)
            defeated.extend(current)
        rows.append(
            {
                "mission_id": entry.id,
                "scene_class": entry.scene,
                "prerequisite_id": parent,
                "npc": contact(giver, CONTACT_RADIUS),
                "turn_in_npc": contact(reporter, CONTACT_RADIUS),
                "action": {
                    "copy_scene": {
                        "scene_class": entry.room,
                        "min_level": minimum,
                        "professions": professions,
                        "excluded_missions": [],
                        "defeat_targets": defeated,
                        "target_groups": groups,
                        "return_position": list(giver.position),
                    }
                },
                **balance.payouts[pay].model_dump(exclude_none=True),
            }
        )
    return rows, actors, targets


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Validate the mounted map and combat layers before publishing their copies."""
    owner = configs[0]
    combat_owner = combat_output_owner(configs, output, combat_output)
    pack = BattlePack.model_validate(read_profile_document(policy))
    balance = BalancePlan.model_validate(
        read_profile_document(policy.with_name("quest-balance.toml"))
    )
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    installed = parse_missions(options["quest"])
    bindings = read_source(root, apk, schema, pack, installed, balance)
    world = relocate_document(owner, output.parent, arguments=launch)
    combat = relocate_document(combat_owner, combat_output.parent, arguments=launch)
    profile = world["scenario"]["profiles"]
    installed_scenes = {
        scene.class_id: scene for scene in (primary, *options["extra_scenes"])
    }
    scenes = checked_rooms(root, pack, installed_scenes, profile)
    professions = sorted({key for key, _ in options["creation_models"]})
    with cache_route_searches():
        rows, actors, targets = stage(
            root, pack, bindings, scenes, professions, balance
        )
    profile["quest"].extend(tomlkit.item(row) for row in rows)
    append_scene_actors(world, actors)
    combat_profile = combat["scenario"]["profiles"]["combat"]
    combat_profile["targets"] = [*combat_profile.get("targets", []), *targets]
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
        if mounted.keys() != installed.keys() | bindings.keys() or any(
            mounted[key] != prior for key, prior in installed.items()
        ):
            raise ValueError("Grouped copy staging changed an installed mission")
        parse_combat(
            reloaded["combat"],
            {map_.class_id: map_ for map_ in (scene, *reloaded["extra_scenes"])},
            mounted,
        )
        publish_profiles(((first, output), (second, combat_output)))
    return {
        "missions": sorted(bindings),
        "rooms": sorted(scenes.keys() - installed_scenes.keys()),
        "regular_total": len(mounted),
    }


def main():
    """Compile the selected group encounters against local numeric reference tables."""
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
