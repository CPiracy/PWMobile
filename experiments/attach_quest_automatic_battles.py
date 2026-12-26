"""Install automatic rescue and personal defeat chains."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import (
    append_scene_actors,
    combat_output_owner,
    staged_toml,
    trial_points,
)
from attach_quest_dialogues import load_profile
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
from pwm.game.global_missions import MissionArea, parse_missions
from pydantic import Field


class Chain(Model):
    """Describe the playable ordered proof and the native battle model."""

    first: Id
    battle: Id
    scene: Id
    start: Point
    observation: Point
    enemy_base: Point
    enemy_health: Id
    prior: Id
    rescued_model: Id
    hold_seconds: Id


class ChainPack(Model):
    """Reserve stable actor identities for a set of automatic chains."""

    actor_base: Id
    chains: Annotated[list[Chain], Field(min_length=1)]


def verify_source(root, apk, schema, pack, installed, balance):
    """Read the exact numeric successors, original maps, minima and kill models."""
    wanted = {key for chain in pack.chains for key in (chain.first, chain.battle)}
    prior_ids = {chain.prior for chain in pack.chains}
    if wanted & installed.keys() or len(wanted) != 2 * len(pack.chains):
        raise ValueError("An automatic chain must add unique mission IDs")
    graph, refs = read_mission_links(root), read_mission_server_rows(root)
    counts, contacts = (
        progress_counts(root, wanted),
        read_mission_contacts(root, wanted),
    )
    tables = load_tables(
        apk, schema.read_text(encoding="utf-8-sig"), ("MisLimit", "MisKillMonster")
    )
    limits, monsters = (tables[name][0] for name in ("MisLimit", "MisKillMonster"))
    goals = {key: goal for goal in balance.goals for key in goal.ids}
    result = {}
    for chain in pack.chains:
        first, battle = chain.first, chain.battle
        early, late = refs[first], refs[battle]
        first_goal, battle_goal = goals[first], goals[battle]
        parent_sets = [
            {
                parent
                for parent in limits[int(source["LimitID"])]["m_PreMisIDOr"]
                if parent > 0
            }
            for source in (early, late)
        ]
        if (
            graph[first][0]
            or graph[battle][0]
            or graph[first][1].get("NextMisID0") != battle
            or parent_sets != [{chain.prior}, {first}]
            or int(early["AutoAccept"]) != 1
            or int(early["AutoComit"]) != 1
            or int(late["AutoAccept"]) != 1
            or int(late["AutoComit"]) != 1
            or any(
                any(
                    value > 0
                    for key in ("m_PreMisIDAnd", "m_PreMisIDNot")
                    for value in limits[int(source["LimitID"])][key]
                )
                or limits[int(source["LimitID"])]["m_IsLoop"] > 0
                for source in (early, late)
            )
            or graph[battle][2][1] != 2
            or int(contacts[battle]["TarNpcSceneID0"]) != chain.scene
            or battle_goal.kind != "defeat"
            or counts[battle] != (battle_goal.counts or [1])
            or counts[first] != [1]
        ):
            raise ValueError(
                f"Native automatic sequence changed for {first} and {battle}"
            )
        if (
            chain.prior not in prior_ids & installed.keys()
            or first_goal.kind != "rescue"
            or first_goal.counts != [3]
            or graph[first][2] != (4, 13)
            or graph[chain.prior][1].get("NextMisID0") != first
        ):
            raise ValueError(f"Rescue {first} has no verified story and capture count")
        model = monsters[int(late["LogicID0"])]["m_MonsterDataID"]
        if not 0 < model < 99999:
            raise ValueError(f"The exact defeat model for {battle} is missing")
        result[first] = (first_goal, battle_goal, model, counts[battle][0])
    return result


def stage_chain(chain, scene, entry, attributes, pack, balance, actors, occupied):
    """Stage distinct protected actors and a real, isolated defeat roster."""
    first_goal, battle_goal, enemy_id, count = entry
    next_id = pack.actor_base + chain.first * 32

    def place(model, hint, *, enemy=False):
        """Allocate one source model at a checked dry patch."""
        nonlocal next_id
        traits = attributes[model]
        force = int(traits["ForceId"])
        if (enemy and (force not in (2, 3) or int(traits["CombatNPC"]) != 1)) or (
            not enemy and force != 1
        ):
            raise ValueError(
                f"Source actor {model} cannot play the requested objective"
            )
        point = grounded_position(scene, hint)
        if next_id in occupied or any(
            npc.position == point for npc in (*scene.npcs, *actors[scene.class_id])
        ):
            raise ValueError(
                f"Actor allocation or terrain already in use for {chain.first}"
            )
        npc = SceneNpc(next_id, model, point, int(traits["Level"]), force)
        next_id += 1
        occupied.add(npc.server_id)
        actors[scene.class_id].append(npc)
        return npc

    stop = grounded_position(scene, chain.observation)
    lead = {
        "mission_id": chain.first,
        "scene_class": chain.scene,
        "npc": {"json_null": True},
        "auto_accept_next": chain.battle,
        **balance.payouts[first_goal.pay].model_dump(exclude_none=True),
    }
    start = grounded_position(scene, chain.start)
    lead["prerequisite_id"] = chain.prior
    position, captures = start, []
    room = replace(scene, spawn=stop)
    for point in trial_points(room, first_goal.counts[0]):
        actor = place(chain.rescued_model, point)
        position = route_to(
            scene,
            position,
            MissionArea(actor.position, 0.6),
            dry_only=True,
            pickup=True,
        )[-1]
        captures.append(
            {
                "server_id": actor.server_id,
                "data_id": actor.data_id,
                "position": list(actor.position),
            }
        )
    lead["action"] = {
        "capture": {
            "count": first_goal.counts[0],
            "radius": 0.6,
            "seconds": chain.hold_seconds,
            "actors": captures,
            "auto_report": True,
        }
    }
    foe_origin = grounded_position(scene, chain.enemy_base)
    prepared = replace(
        scene, spawn=foe_origin, npcs=(*scene.npcs, *actors[scene.class_id])
    )
    targets = []
    for point in trial_points(prepared, count):
        npc = place(enemy_id, point, enemy=True)
        position = route_to(
            scene, position, MissionArea(npc.position, 0.7), dry_only=True
        )[-1]
        targets.append(
            {
                "scene_class": chain.scene,
                "server_id": npc.server_id,
                "hp": chain.enemy_health,
                "experience": 0,
                "requires_mission": chain.battle,
            }
        )
    battle = {
        "mission_id": chain.battle,
        "scene_class": chain.scene,
        "npc": {"json_null": True},
        "prerequisite_id": chain.first,
        "action": {
            "loot": {
                "npc_data_id": enemy_id,
                "count": count,
                "per_defeat": 1,
                "personal_targets": True,
                "auto_report": True,
            }
        },
        **balance.payouts[battle_goal.pay].model_dump(exclude_none=True),
    }
    return (lead, battle), targets


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Publish a validated automatic quest extension to two independent files."""
    owner = configs[0]
    combat_owner = combat_output_owner(configs, output, combat_output)
    pack = ChainPack.model_validate(read_profile_document(policy))
    balance = BalancePlan.model_validate(
        read_profile_document(policy.with_name("quest-balance.toml"))
    )
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    installed = parse_missions(options["quest"])
    expected = installed.copy()
    resolved = verify_source(root, apk, schema, pack, installed, balance)
    world = relocate_document(owner, output.parent, arguments=launch)
    combat = relocate_document(combat_owner, combat_output.parent, arguments=launch)
    profile = world["scenario"]["profiles"]
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    actors, rows, targets = defaultdict(list), [], []
    occupied = {npc.server_id for map_ in scenes.values() for npc in map_.npcs}
    models = {rule[2] for rule in resolved.values()} | {
        chain.rescued_model for chain in pack.chains
    }
    traits = localized_rows(
        root, "NpcAttr", models, ("Level", "CombatNPC", "ForceId"), integers=True
    )
    with cache_route_searches():
        for chain in pack.chains:
            prior = expected[chain.prior]
            if prior.auto_accept_next is not None or prior.choice is not None:
                raise ValueError(
                    f"Rescue predecessor {chain.prior} already has an automatic successor"
                )
            (prior_row,) = (
                row
                for row in profile["quest"]
                if isinstance(row, dict) and row["mission_id"] == chain.prior
            )
            prior_row["auto_accept_next"] = chain.first
            expected[chain.prior] = replace(prior, auto_accept_next=chain.first)
            added, foes = stage_chain(
                chain,
                scenes[chain.scene],
                resolved[chain.first],
                traits,
                pack,
                balance,
                actors,
                occupied,
            )
            rows.extend(added)
            targets.extend(foes)
    return publish_extension(
        configs, output, combat_output, world, combat, expected, rows, targets, actors
    )


def publish_extension(
    configs, output, combat_output, world, combat, expected, rows, targets, actors
):
    """Validate both mounted outputs before publishing either profile."""
    owner = configs[0]
    combat_owner = combat_output_owner(configs, output, combat_output)
    world["scenario"]["profiles"]["quest"].extend(tomlkit.item(row) for row in rows)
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
        added = {row["mission_id"] for row in rows}
        if mounted.keys() != expected.keys() | added or any(
            mounted[key] != prior for key, prior in expected.items()
        ):
            raise ValueError("Automatic battle staging changed installed mission rules")
        parse_combat(
            reloaded["combat"],
            {map_.class_id: map_ for map_ in (scene, *reloaded["extra_scenes"])},
            mounted,
        )
        publish_profiles(((first, output), (second, combat_output)))
    return {"missions": sorted(added), "regular_total": len(mounted)}


def main():
    """Compile the selected automatic battle chains with local numeric resources."""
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
