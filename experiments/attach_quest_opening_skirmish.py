"""Attach the optional original upper-floor training and its private skirmish."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Literal

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_automatic_battles import publish_extension
from attach_quest_defeats import combat_output_owner, trial_points
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import grounded_position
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
from pwm.config.mission_destinations import mounted_ground
from pwm.config.profile_fields import Id, Point
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions
from pwm.game.navigation import wire_height


class Opening(Model):
    """Provide the local instructor and verified original training room."""

    first: Id
    battle: Id
    scene: Id
    copy_id: Id
    source: Id
    contact: Id
    contact_position: Point
    predecessors: list[Id]
    start: Point
    observation: Point
    enemy_base: Point
    enemy_health: Id
    enemy_force: Literal[2, 3]
    actor_base: Id


def read_objectives(root, apk, schema, pack, installed, balance):
    """Check original order, target type and models without overriding city starts."""
    keys = {pack.first, pack.battle}
    parents = {key for key, quest in installed.items() if quest.start_professions}
    if keys & installed.keys() or len(keys) != 2 or set(pack.predecessors) != parents:
        raise ValueError(
            "The opening replay needs fresh mission IDs and the mounted city starters"
        )
    graph, refs = read_mission_links(root), read_mission_server_rows(root)
    contacts = read_mission_contacts(root, keys)
    tables = load_tables(
        apk, schema.read_text(encoding="utf-8-sig"), ("MisLimit", "MisKillMonster")
    )
    limits, monsters = (tables[key][0] for key in ("MisLimit", "MisKillMonster"))
    lead, battle = (refs[key] for key in (pack.first, pack.battle))
    parent_ids = [
        {key for key in limits[int(row["LimitID"])]["m_PreMisIDOr"] if key > 0}
        for row in (lead, battle)
    ]
    if (
        graph[pack.first] != (False, {"NextMisID0": pack.battle}, (2, 5))
        or graph[pack.battle][0]
        or graph[pack.battle][2] != (2, 2)
        or parent_ids != [set(), {pack.first}]
        or lead["ScriptID"] != battle["ScriptID"]
        or any(
            row["AutoAccept"] != "1" or row["AutoComit"] != "1"
            for row in (lead, battle)
        )
        or any(int(contacts[key]["TarNpcSceneID0"]) != pack.scene for key in keys)
    ):
        raise ValueError("Original opening quest sequence or target scene changed")
    model = monsters[int(battle["LogicID0"])]["m_MonsterDataID"]
    goals = {key: goal for goal in balance.goals for key in goal.ids}
    (count,) = progress_counts(root, keys)[pack.battle]
    if (
        not 0 < model < 99999
        or model != int(contacts[pack.battle]["TarNpcDataID0"])
        or goals[pack.first].kind != "survey"
        or goals[pack.battle].kind != "defeat"
        or goals[pack.battle].counts != [count]
    ):
        raise ValueError("Original opening quest count or opponents changed")
    for point, key in ((pack.observation, pack.first), (pack.enemy_base, pack.battle)):
        native = tuple(float(contacts[key][f"TarPos{axis}0"]) for axis in "XYZ")
        if any(abs(a - b) >= 0.3 for a, b in zip(point, native, strict=True)):
            raise ValueError(f"Opening objective {key} left its original surface")
    return goals[pack.first], goals[pack.battle], model, count


def prepare_room(root, pack, scenes):
    """Select the original upper start and the previously mounted instructor."""
    source = scenes[pack.source]
    if pack.scene in scenes or not source.supports_public_return:
        raise ValueError("This replay needs a free original room and a public exit")
    point = grounded_position(source, pack.contact_position)
    contact = {"data_id": pack.contact, "position": list(point), "radius": 0.8}
    area = MissionArea(point, contact["radius"])
    if (
        sum(
            actor.data_id == pack.contact
            and source.reaches_objective(actor.position, area)
            for actor in source.npcs
        )
        != 1
    ):
        raise ValueError(f"The opening replay needs one mounted instructor at {point}")
    route_to(source, source.spawn, MissionArea(point, 0.8), dry_only=True)
    row = localized_rows(
        root,
        "SceneClass",
        {pack.scene},
        ("Type", "CopySceneID", "ScenePolesInfo", "Entry_x", "Entry_y", "Entry_z"),
    )[pack.scene]
    poles, terrain = mounted_ground(root, row, pack.scene)
    start = tuple(map(wire_height, terrain.resolve_entry(pack.start)))
    reference = tuple(float(row[f"Entry_{axis}"]) for axis in "xyz")
    if (
        row["Type"] != "2"
        or int(row["CopySceneID"]) != pack.copy_id
        or any(
            abs(a - b) >= terrain.step for a, b in zip(start, reference, strict=True)
        )
        or terrain.in_water(start)
    ):
        raise ValueError("The replay needs its original private upper entry")
    room = Scene(
        pack.scene,
        start,
        ground=terrain,
        exit_to=pack.source,
        exit_position=point,
        arrival_only=True,
        require_ground_contact=True,
        move_speed=3.6,
    )
    layout = {
        "class_id": pack.scene,
        "spawn": list(start),
        "ground_poles": str(poles),
        "require_ground_contact": True,
        "safe_point_fallback": list(start),
        "move_speed": 3.6,
        "arrival_only": True,
        "exit_to": pack.source,
        "exit_position": list(point),
    }
    return room, layout, contact


def stage_replay(root, pack, room, contact, objectives, balance, occupied):
    """Build the gated walk, then the original roster at its authentic second site."""
    lead, battle, model, count = objectives
    traits = localized_rows(
        root, "NpcAttr", {model}, ("Level", "CombatNPC", "ForceId"), integers=True
    )[model]
    if int(traits["CombatNPC"]) != 1 or int(traits["ForceId"]) != 10:
        raise ValueError("The replay roster requires a native hostile actor")
    stop = grounded_position(room, pack.observation)
    pos = route_to(
        room,
        room.spawn,
        MissionArea(stop, lead.radius),
        require_step=True,
        dry_only=True,
    )[-1]
    near = replace(room, spawn=grounded_position(room, pack.enemy_base))
    actors, targets = [], []
    for slot, point in enumerate(trial_points(near, count)):
        pos = route_to(room, pos, MissionArea(point, 0.7), dry_only=True)[-1]
        actor_id = pack.actor_base + slot
        if actor_id in occupied:
            raise ValueError("The replay actor identifier is already in use")
        actors.append(
            SceneNpc(actor_id, model, point, int(traits["Level"]), pack.enemy_force)
        )
        targets.append(
            {
                "scene_class": room.class_id,
                "server_id": actor_id,
                "hp": pack.enemy_health,
                "experience": 0,
                "requires_mission": pack.battle,
            }
        )
    rows = [
        {
            "mission_id": pack.first,
            "scene_class": pack.source,
            "npc": contact,
            "prerequisite_any_of": pack.predecessors,
            "auto_accept_next": pack.battle,
            "turn_in_on_move": True,
            "action": {
                "arrival_scene": pack.scene,
                "walk_area": {"position": list(stop), "radius": lead.radius},
            },
            **balance.payouts[lead.pay].model_dump(exclude_none=True),
        },
        {
            "mission_id": pack.battle,
            "scene_class": pack.scene,
            "npc": {"json_null": True},
            "prerequisite_id": pack.first,
            "turn_in_on_defeat": True,
            "action": {"loot": {"npc_data_id": model, "count": count, "per_defeat": 1}},
            **balance.payouts[battle.pay].model_dump(exclude_none=True),
        },
    ]
    return rows, targets, actors


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Publish the independently mounted opening replay and combat profiles."""
    pack = Opening.model_validate(read_profile_document(policy))
    balance = BalancePlan.model_validate(
        read_profile_document(policy.with_name("quest-balance.toml"))
    )
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    expected = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    occupied = {actor.server_id for scene in scenes.values() for actor in scene.npcs}
    objectives = read_objectives(root, apk, schema, pack, expected, balance)
    with cache_route_searches():
        room, layout, contact = prepare_room(root, pack, scenes)
        rows, targets, actors = stage_replay(
            root, pack, room, contact, objectives, balance, occupied
        )
    world = relocate_document(configs[0], output.parent, arguments=launch)
    owner = combat_output_owner(configs, output, combat_output)
    combat = relocate_document(owner, combat_output.parent, arguments=launch)
    world["scenario"]["profiles"]["extra_scene"].append(tomlkit.item(layout))
    return publish_extension(
        configs,
        output,
        combat_output,
        world,
        combat,
        expected,
        rows,
        targets,
        {pack.scene: actors},
    )


def main():
    """Compile the opening skirmish from local numeric sources and authored admission."""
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
