"""Install quest encounters with separate, source-bound defeat groups."""

import argparse
import json
from collections import defaultdict
from math import dist
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import cache_route_searches
from attach_guild_commissions import dictionary_point
from attach_quest_attuned import contact
from attach_quest_defeats import (
    CONTACT_RADIUS,
    append_scene_actors,
    combat_output_owner,
    staged_toml,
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
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import parse_missions
from pydantic import Field


class Episode(Model):
    """Provide grounded local placements where original markers are unsupported."""

    id: Id
    scene: Id
    giver_site: Point | None = None
    report_site: Point | None = None
    targets: list[list[Point]]


class GroupPack(Model):
    """Reserve independent actor IDs and victory health for grouped fights."""

    actor_base: Id
    enemy_hp: Id
    episodes: Annotated[list[Episode], Field(min_length=1)]


def resolve_episodes(root, apk, schema, pack, balance, installed):
    """Verify contacts, mission requirements and each count against numeric sources."""
    keys = {episode.id for episode in pack.episodes}
    if len(keys) != len(pack.episodes):
        raise ValueError("A grouped defeat must appear only once")
    goals = {key: goal for goal in balance.goals for key in goal.ids}
    refs, graph = read_mission_server_rows(root), read_mission_links(root)
    counts, contacts = progress_counts(root, keys), read_mission_contacts(root, keys)
    names = ("MisKillMonster", "MisLimit")
    records = load_tables(apk, schema.read_text(encoding="utf-8-sig"), names)
    monsters, limits = (records[name][0] for name in names)
    result = {}
    for entry in pack.episodes:
        key = entry.id
        source, detail, goal = refs[key], contacts[key], goals[key]
        rule = limits[int(source["LimitID"])]
        quotas = counts[key]
        parents = [value for value in rule["m_PreMisIDOr"] if value > 0]
        models = tuple(
            monsters[int(source[f"LogicID{index}"])]["m_MonsterDataID"]
            for index in range(len(quotas))
        )
        giver_id, report_id = (
            int(detail[f"{prefix}NpcDataID"]) for prefix in ("Acept", "Comit")
        )
        if (
            graph[key][0]
            or graph[key][2][1] != 2
            or goal.kind != "defeat_all_groups"
            or quotas != goal.counts
            or quotas != [len(group) for group in entry.targets]
            or len(set(models)) != len(quotas)
            or any(model <= 0 or model == 99999 for model in models)
            or any(
                int(source[f"LogicID{index}"]) != -1 for index in range(len(quotas), 3)
            )
            or int(source["AutoAccept"])
            or int(source["AutoComit"])
            or rule["m_IsLoop"] > 0
            or giver_id <= 0
            or report_id <= 0
            or set(parents) - installed.keys()
            or any(
                int(detail[f"{prefix}NpcSceneID"]) != entry.scene
                for prefix in ("Acept", "Comit")
            )
            or any(
                value > 0
                for column in ("m_PreMisIDAnd", "m_PreMisIDNot")
                for value in rule[column]
            )
        ):
            raise ValueError(
                f"Grouped defeat {key} has different source conditions or placements"
            )
        minimum = rule["m_LowLevel"]
        row = {
            "mission_id": key,
            "scene_class": entry.scene,
            "can_abandon": bool(int(source["IsCanAbandon"])),
            "action": {
                "defeat_groups": [
                    {"npc_data_id": model, "count": quota}
                    for model, quota in zip(models, quotas, strict=True)
                ]
            },
            **balance.payouts[goal.pay].model_dump(exclude_none=True),
        }
        if len(parents) > 1:
            row["prerequisite_any_of"] = parents
        else:
            row["prerequisite_id"] = parents[0] if parents else {"json_null": True}
        if minimum > 1:
            row["access"] = {"min_level": minimum}
        contacts_at = (
            (giver_id, entry.giver_site or dictionary_point(detail, "Acept")),
            (report_id, entry.report_site or dictionary_point(detail, "Comit")),
        )
        result[key] = (row, contacts_at)
    return result


def stage_episodes(root, pack, episodes, scenes):
    """Stage exact model groups and verify a continuous walk to their local contacts."""
    models = {
        model
        for row, contacts in episodes.values()
        for model in (
            {key for key, _ in contacts}
            | {group["npc_data_id"] for group in row["action"]["defeat_groups"]}
        )
    }
    attributes = localized_rows(
        root, "NpcAttr", models, ("Level", "CombatNPC", "ForceId"), integers=True
    )
    actors, combat = defaultdict(list), []
    occupied = {actor.server_id for scene in scenes.values() for actor in scene.npcs}
    for entry in pack.episodes:
        stage_episode(
            entry,
            pack,
            episodes[entry.id],
            scenes[entry.scene],
            attributes,
            occupied,
            actors,
            combat,
        )
    return actors, combat


def stage_episode(entry, pack, episode, scene, attributes, occupied, actors, combat):
    """Check and place one authored battle, its giver and its report contact."""
    row, (give, report) = episode
    first_actor = pack.actor_base + entry.id * 32

    def place(index, model, hint, *, enemy=False):
        """Stage one checked model at the chosen dry surface."""
        data = attributes[model]
        force, can_fight = int(data["ForceId"]), bool(int(data["CombatNPC"]))
        point = grounded_position(scene, hint)
        if (
            can_fight != enemy
            or force not in ((2, 3) if enemy else (1,))
            or first_actor + index in occupied
            or any(
                dist(actor.position, point) <= CONTACT_RADIUS
                for actor in (*scene.npcs, *actors[scene.class_id])
            )
        ):
            raise ValueError(
                f"Invalid model or occupied battle point for {entry.id}: {model} at {point}"
            )
        actor = SceneNpc(first_actor + index, model, point, int(data["Level"]), force)
        actors[scene.class_id].append(actor)
        occupied.add(actor.server_id)
        return actor

    giver, reporter = place(0, *give), place(1, *report)
    row["npc"], row["turn_in_npc"] = (
        contact(giver, CONTACT_RADIUS),
        contact(reporter, CONTACT_RADIUS),
    )
    index = 2
    approach = contact_point(scene, scene.spawn, giver, CONTACT_RADIUS)
    for group, points in zip(
        row["action"]["defeat_groups"], entry.targets, strict=True
    ):
        for point in points:
            if index >= 32:
                raise ValueError(f"Actor allocation exhausted at {entry.id}")
            actor = place(index, group["npc_data_id"], point, enemy=True)
            approach = contact_point(scene, approach, actor, CONTACT_RADIUS)
            combat.append(
                {
                    "scene_class": scene.class_id,
                    "server_id": actor.server_id,
                    "hp": pack.enemy_hp,
                    "experience": 0,
                    "requires_mission": entry.id,
                }
            )
            index += 1
    contact_point(scene, approach, reporter, CONTACT_RADIUS)


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Publish new copies of both layers only after their mounted additions reload."""
    owner = configs[0]
    combat_owner = combat_output_owner(configs, output, combat_output)
    pack = GroupPack.model_validate(read_profile_document(policy))
    balance = BalancePlan.model_validate(
        read_profile_document(policy.with_name("quest-balance.toml"))
    )
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    previous = parse_missions(options["quest"])
    episodes = resolve_episodes(root, apk, schema, pack, balance, previous)
    if previous.keys() & episodes.keys():
        raise ValueError("The launch already assigns a proposed grouped defeat")
    with cache_route_searches():
        actors, targets = stage_episodes(root, pack, episodes, scenes)
    inline, combat_layer = (
        relocate_document(owner, output.parent, arguments=launch),
        relocate_document(combat_owner, combat_output.parent, arguments=launch),
    )
    rows = [row for row, _ in episodes.values()]
    inline["scenario"]["profiles"]["quest"].extend(tomlkit.item(row) for row in rows)
    append_scene_actors(inline, actors)
    combat = combat_layer["scenario"]["profiles"]["combat"]
    combat["targets"] = [*combat.get("targets", []), *targets]
    with (
        staged_toml(output, inline) as staged_world,
        staged_toml(combat_output, combat_layer) as staged_combat,
    ):
        staged = [
            staged_world
            if file == owner
            else staged_combat
            if file == combat_owner
            else file
            for file in configs
        ]
        _, scene, reloaded = load_profile(staged)
        mounted = parse_missions(reloaded["quest"])
        if mounted.keys() != previous.keys() | episodes.keys() or any(
            mounted[key] != prior for key, prior in previous.items()
        ):
            raise ValueError("Grouped defeat staging changed an installed mission")
        parse_combat(
            reloaded["combat"],
            {map_.class_id: map_ for map_ in (scene, *reloaded["extra_scenes"])},
            mounted,
        )
        publish_profiles(((staged_world, output), (staged_combat, combat_output)))
    return {
        "missions": sorted(episodes),
        "personal_targets": len(targets),
        "regular_total": len(mounted),
    }


def main():
    """Compile the selected group pack against local launch layers and numeric reference tables."""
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
