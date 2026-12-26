"""Mount daily encounters, field inspections and renewable monster populations."""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass, replace
from math import dist
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_attuned import add_scene_profiles
from attach_quest_defeats import CONTACT_RADIUS, combat_output_owner, publish_encounters
from attach_quest_dialogues import contact_point, load_profile
from attach_quest_progression_levels import TravelLinks, grounded_position, travel_routes
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Id, Point
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions


class Site(Model):
    """Dry meeting and objective sites on the original contact's public map."""

    id: Id
    contact: Point
    site: Point
    second: Point | None = None
    opponent: Id | None = None


class HuntPack(Model):
    """Operator choices not present in the mounted quest records."""

    actor_base: Id
    encounter_hp: Id
    suppression_hp: Id
    respawn_ms: Id
    travel: TravelLinks
    sites: list[Site]


@dataclass(frozen=True)
class Contract:
    """One local daily contract made from a validated catalog objective."""

    city: int
    contact: int
    model: int | None
    count: int
    level: int


def verify_families(pack, families):
    """Reject missing, duplicate and unintended public contracts.

    Args:
        pack: Reviewed local placements.
        families: Registered sets from the repetition policy.

    Raises:
        ValueError: A contract was lost, repeated or taken from another pool.
    """
    names = {"exorcism_encounters", "monster_suppression"}
    pools = {row["name"]: row["variants"] for row in families if row["name"] in names}
    expected = [key for groups in pools.values() for group in groups for key in group]
    actual = [site.id for site in pack.sites]
    if pools.keys() != names or len(set(actual)) != len(actual) or sorted(actual) != sorted(expected):
        raise ValueError("The daily hunt sites must cover the two complete public pools once each")


def resolve_contract(site, goal, kind, contact, limit, total, monster):
    """Use authored opponents only for encounters with no numerical kill slot.

    Args:
        site: Local positions and optional encounter model.
        goal: Registered objective and price tier.
        kind: Mounted category and task type.
        contact: Localized numeric actor and map references.
        limit: Admission row selected by the mounted quest.
        total: Display counter agreed across dictionaries.
        monster: Typed kill reference for a suppression order.

    Returns:
        The contact, objective and minimum level for one independent daily job.

    Raises:
        ValueError: The proposed assignment would bypass a known requirement.
    """
    dependent = any(any(value > 0 for value in limit.get(field, ())) for field in
                    ("m_PreMisIDAnd", "m_PreMisIDOr", "m_PreMisIDNot"))
    if limit["m_IsLoop"] != 1 or dependent or total != (goal.counts or [1]) or len(total) != 1:
        raise ValueError(f"Unknown period, dependencies or total for {site.id}")
    if kind == (11, 2) and goal.kind == "defeat":
        city, giver = int(contact["AceptNpcSceneID"]), int(contact["AceptNpcDataID"])
        if not monster or monster <= 0 or site.opponent or site.second is None:
            raise ValueError(f"Suppression {site.id} needs two sites and its numeric kill record")
        model = monster
    elif kind == (10, 13) and goal.kind in {"survey", "combat_encounter"}:
        city, giver = int(contact["TarNpcSceneID0"]), int(contact["TarNpcDataID0"])
        model = site.opponent
        if site.second or (model is not None) != (goal.kind == "combat_encounter") or total != [1] or monster:
            raise ValueError(f"Invalid staged encounter or inspection for {site.id}")
    else:
        raise ValueError(f"Mission {site.id} is not a supported daily hunt")
    if min(city, giver, limit["m_LowLevel"]) <= 0 or model == giver:
        raise ValueError(f"Invalid contact or level for {site.id}")
    return Contract(city, giver, model, total[0], limit["m_LowLevel"])


def catalog_contracts(root, pack, goals, tables):
    """Resolve the public job pools against the actual mounted versions.

    Args:
        root: Update resource directory.
        pack: Selected placements and encounter models.
        goals: Priced objective shapes by quest ID.
        tables: Typed admission and monster records from the local data set.

    Returns:
        Contracts and actor attributes indexed by their numeric IDs.
    """
    keys = {site.id for site in pack.sites}
    fields = ("TarNpcDataID0", "TarNpcSceneID0", "AceptNpcDataID", "AceptNpcSceneID")
    locations = localized_rows(root, "MisDictionary", keys, fields, integers=True)
    links, references = read_mission_links(root), read_mission_server_rows(root)
    counts, result = progress_counts(root, keys), {}
    for site in pack.sites:
        key = site.id
        local, _, kind = links[key]
        if local:
            raise ValueError(f"Client-only objective {key} cannot be a daily server order")
        values = references[key]
        limit = tables["MisLimit"][0][int(values["LimitID"])]
        monster = None
        if kind == (11, 2):
            monster = tables["MisKillMonster"][0][int(values["LogicID0"])]["m_MonsterDataID"]
        result[key] = resolve_contract(site, goals[key], kind, locations[key], limit, counts.get(key), monster)
    ids = {key for job in result.values() for key in (job.contact, job.model) if key}
    attributes = localized_rows(root, "NpcAttr", ids, ("Level", "ForceId", "CombatNPC"), integers=True)
    return result, attributes


def build_routes(pack, jobs, attributes, plan, scenes):
    """Prove the local walk to each objective and back before registering any jobs.

    Args:
        pack: Reviewed locations and spawn policy.
        jobs: Resolved daily contract values.
        attributes: Numeric model levels and faction flags.
        plan: Validated reward and objective policy.
        scenes: Mounted public scenes.

    Returns:
        Additive mission rows, placed actors and encounter bindings.
    """
    occupied = {actor.server_id for scene in scenes.values() for actor in scene.npcs}
    actors, targets, rows = defaultdict(list), [], []
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    for site in pack.sites:
        job, goal = jobs[site.id], goals[site.id]
        scene = scenes[job.city]
        if not scene.supports_public_return:
            raise ValueError(f"{site.id} requires a public destination")
        if scene.move_speed is None:
            scene = replace(scene, move_speed=3.6)
        start = pack.actor_base + site.id * 10

        def place(slot, model, point):
            """Add a checked actor without reusing any existing server slot."""
            traits = attributes[model]
            force, combat = int(traits["ForceId"]), int(traits["CombatNPC"])
            if not (force == 1 and not combat if slot == 0 else force in (2, 3) and combat == 1):
                raise ValueError(f"Unexpected actor affiliation at {site.id} for model {model}")
            if start + slot in occupied or any(
                dist(point, other.position) <= CONTACT_RADIUS for other in (*scene.npcs, *actors[job.city])
            ):
                raise ValueError(f"Occupied actor slot or position at {site.id}")
            actor = SceneNpc(start + slot, model, point, int(traits["Level"]), force)
            actors[job.city].append(actor)
            occupied.add(actor.server_id)
            return actor

        giver = place(0, job.contact, grounded_position(scene, site.contact))
        approach = contact_point(scene, scene.spawn, giver, CONTACT_RADIUS)
        contact = {"data_id": giver.data_id, "position": list(giver.position), "radius": CONTACT_RADIUS}
        shared = site.second is not None
        radius = goal.radius if job.model is None else CONTACT_RADIUS
        for slot, location in enumerate([site.site, site.second] if shared else [site.site], start=1):
            point = grounded_position(scene, location)
            area = MissionArea(point, radius)
            end = route_to(scene, approach, area, require_step=True, dry_only=True)[-1]
            contact_point(scene, end, giver, CONTACT_RADIUS)
            if job.model is not None:
                enemy = place(slot, job.model, point)
                target = {"scene_class": job.city, "server_id": enemy.server_id, "experience": 0}
                if shared:
                    target.update(hp=pack.suppression_hp, shared_respawn_ms=pack.respawn_ms)
                else:
                    target.update(hp=pack.encounter_hp, requires_mission=site.id)
                targets.append(target)
        if job.model is None:
            action = {"position": list(point), "radius": radius, "requires_interaction": True}
        else:
            action = {"loot": {"npc_data_id": job.model, "count": job.count, "per_defeat": 1, "personal_targets": not shared}}
        row = {
            "mission_id": site.id,
            "prerequisite_id": None,
            "scene_class": job.city,
            "repeat_daily": True,
            "npc": contact,
            "turn_in_npc": contact,
            "action": action,
            **plan.payouts[goal.pay].model_dump(exclude_none=True),
        }
        if job.level > 1:
            row["access"] = {"min_level": job.level}
        rows.append(row)
    return rows, actors, targets


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Mount both daily families on checked public terrain and reload the resulting pair.

    Args:
        configs: Launch layers, starting with the map owner.
        policy: Local TOML beside its balance plan and family registry.
        apk: Operator's local table source.
        schema: Matching numeric table schema.
        output: New world layer.
        combat_output: New combat layer.

    Returns:
        Counts after verification with the standard server loader.
    """
    combat_owner = combat_output_owner(configs, output, combat_output)
    pack = HuntPack.model_validate(read_profile_document(policy))
    verify_families(pack, read_profile_document(policy.with_name("quest-repeat.toml"))["families"])
    plan = BalancePlan.model_validate(read_profile_document(policy.with_name("quest-balance.toml")))
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ["MisLimit", "MisKillMonster", "TeleportFeiTian"])
    settings, primary, options = load_profile(configs)
    root = Path(settings["game_profession_cdn_root"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    jobs, attributes = catalog_contracts(root, pack, goals, tables)
    with cache_route_searches():
        routes = travel_routes(pack.travel, scenes, tables["TeleportFeiTian"][0])
        rows, actors, targets = build_routes(pack, jobs, attributes, plan, scenes)
    for key in actors:
        routes.setdefault(key, [])
    world = tomlkit.parse(configs[0].read_text(encoding="utf-8-sig"))
    add_scene_profiles(world["scenario"]["profiles"], scenes, root, routes)
    result = publish_encounters(
        configs, combat_owner, world, parse_missions(options["quest"]), rows, actors, targets, output, combat_output
    )
    return result | {"field_victories": sum(jobs[site.id].count for site in pack.sites if site.second)}


def main():
    """Publish only a fully validated local world plus combat layer."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World first, followed by support")
    for option in ("pack", "apk", "schema", "world-output", "combat-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(attach([path.resolve() for path in args.config], args.pack, args.apk, args.schema,
                            args.world_output.resolve(), args.combat_output.resolve())))


if __name__ == "__main__":
    main()
