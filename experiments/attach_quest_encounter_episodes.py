"""Compile private story fights and public objectives from numeric quest links."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from math import dist
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_attuned import add_scene_profiles, contact
from attach_quest_defeats import (
    CONTACT_RADIUS,
    append_scene_actors,
    combat_output_owner,
    staged_toml,
    trial_points,
)
from attach_quest_dialogues import contact_point, load_profile
from attach_quest_progression_levels import grounded_position, publish_profiles
from attach_quest_rank_ladder import order_missions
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
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions
from pydantic import Field


class Episode(Model):
    """Provide authored staging only for facts unavailable or unusable in the tables."""

    id: Id
    scene: Id | None = None
    room: Id | None = None
    giver: Id | None = None
    site: Point | None = None
    opponents: list[Id] = Field(default_factory=list)
    sites: list[Point] = Field(default_factory=list)
    report: Id | None = None
    report_site: Point | None = None
    follow_up: Id | None = None


class EncounterPack(Model):
    """Configure one independent group of story fights."""

    actor_base: Id
    enemy_health: Id
    episodes: list[Episode]


def resolve_permits(key, links, limits, installed):
    """Keep distinct server predecessors while crossing client-only introductions.

    Args:
        key: Proposed server objective.
        links: Mounted mission graph.
        limits: Numeric admission rules indexed by mission.
        installed: Server receipts available at this step.

    Returns:
        Ordered alternative receipts and the character level needed to play.

    Raises:
        ValueError: A bridge crosses an unsupported condition, cycle or missing server step.
    """
    parents, trail = [], set()

    def visit(current):
        """Collect conditions on the current client-only path."""
        if current in trail or current not in limits:
            raise ValueError(f"Unresolved admission before encounter {key}")
        trail.add(current)
        rule = limits[current]
        if any(
            value > 0
            for name in ("m_PreMisIDAnd", "m_PreMisIDNot")
            for value in rule.get(name, ())
        ):
            raise ValueError(f"Compound admission before encounter {key}")
        level = max(1, rule.get("m_LowLevel", 1))
        for parent in rule.get("m_PreMisIDOr", []):
            if parent <= 0:
                continue
            if parent not in links:
                raise ValueError(f"Unknown predecessor {parent}")
            if links[parent][0]:
                level = max(level, visit(parent))
            elif parent in installed:
                if parent not in parents:
                    parents.append(parent)
            else:
                raise ValueError(
                    f"Unassigned predecessor {parent} before encounter {key}"
                )
        trail.remove(current)
        return level

    level = visit(key)
    return parents, level


def enemy_models(episode, model, total):
    """Use the declared kill target unless the table has only a placeholder.

    Args:
        episode: Authored fight.
        model: Numeric kill record or None for a scripted encounter.
        total: Count shown across all mounted locales.

    Returns:
        One combat model per required victory.

    Raises:
        ValueError: The roster silently replaces a real target or loses kills.
    """
    group = tuple(episode.opponents)
    if model is not None and model != 99999:
        if group or model < 1:
            raise ValueError(f"Cannot replace the kill record at {episode.id}")
        group = (model,) * total
    if (
        not group
        or len(group) > 9
        or (model is not None or total > 1)
        and len(group) != total
    ):
        raise ValueError(f"Encounter {episode.id} has no matching battle roster")
    if episode.sites and len(episode.sites) != len(group):
        raise ValueError(f"Encounter {episode.id} needs one public position per kill")
    return group


def resolve_episodes(root, pack, plan, tables, base):
    """Read entrances and opponent records before selecting the local terrain.

    Args:
        root: Update directory.
        pack: Reviewed operator settings.
        plan: Checked payout bands and goal shapes.
        tables: Numeric admission, copy and monster records.
        base: Previously installed rules.

    Returns:
        Resolved episode placements and independent mission admission rules.
    """
    links, refs = read_mission_links(root), read_mission_server_rows(root)
    limits = {
        key: tables["MisLimit"][int(row["LimitID"])]
        for key, row in refs.items()
        if int(row["LimitID"]) in tables["MisLimit"]
    }
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    counts = progress_counts(root, {entry.id for entry in pack.episodes})
    rows = {}
    for entry in pack.episodes:
        key = entry.id
        local, successors, (_, kind) = links[key]
        if local or key in base or key in rows or limits[key].get("m_IsLoop", 0) > 0:
            raise ValueError(f"Expected a new single-play server episode at {key}")
        if entry.follow_up and entry.follow_up not in successors.values():
            raise ValueError(f"Unknown continuation for {key}")
        parents, level = resolve_permits(key, links, limits, base.keys() | rows.keys())
        goal = goals[key]
        total = counts.get(key, [1])
        if total != (goal.counts or [1]) or len(total) != 1:
            raise ValueError(f"Ambiguous victory count at {key}")
        ref = int(refs[key]["LogicID0"])
        scene, room, giver = entry.scene, entry.room, entry.giver
        model = None
        if kind == 7 and goal.kind == "combat_encounter":
            copy = tables["MisCopyScene"][ref]
            scene, room, giver = (
                scene or copy["m_EnterSceneID"],
                room or copy["m_SceneID"],
                giver or copy["m_EnterNpcDataID"],
            )
        elif kind == 2 and goal.kind == "defeat":
            model = tables["MisKillMonster"][ref]["m_MonsterDataID"]
        elif kind != 13 or goal.kind != "combat_encounter":
            raise ValueError(f"Unsupported encounter shape at {key}")
        if (
            not scene
            or not giver
            or bool(room) == bool(entry.sites)
            or bool(entry.report) != bool(entry.report_site)
        ):
            raise ValueError(f"Incomplete or ambiguous staging at {key}")
        models = enemy_models(entry, model, total[0])
        row = {
            "mission_id": key,
            "scene_class": scene,
            **plan.payouts[goal.pay].model_dump(exclude_none=True),
        }
        if len(parents) > 1:
            row["prerequisite_any_of"] = parents
        else:
            row["prerequisite_id"] = parents[0] if parents else {"json_null": True}
        if level > 1:
            row["access"] = {"min_level": level}
        rows[key] = (scene, room, giver, models, row)
    return rows


def stage_episode(
    entry,
    resolved,
    scenes,
    attributes,
    pack,
    actors,
    targets,
    rooms,
    occupied,
    professions,
):
    """Populate a checked public site and the matching isolated fight.

    Args:
        entry: Operator's site or fallback.
        resolved: Mounted contact, map IDs, roster and mission row.
        scenes: Loaded public maps.
        attributes: Server-readable creature attributes by model.
        pack: Health and reserved actor range.
        actors: New scene populations.
        targets: New combat rules.
        rooms: Private room to public scene bindings.
        occupied: Actor IDs protected across this build.
        professions: Playable jobs.

    Returns:
        Complete rule with a real encounter and a reporting contact.
    """
    city, room, giver, models, row = resolved
    scene = scenes[city]
    if not scene.supports_public_return:
        raise ValueError(f"Encounter {entry.id} has no public origin")
    if scene.move_speed is None:
        scene = replace(scene, move_speed=3.6)
    offset = pack.actor_base + entry.id * 16

    def place(slot, model, where, point, *, enemy=False):
        """Check model allegiance and preserve every previously installed actor."""
        traits = attributes[model]
        force = int(traits["ForceId"])
        combat = int(traits["CombatNPC"])
        if not (
            force in (2, 3) and combat == 1 if enemy else force == 1 and not combat
        ):
            raise ValueError(f"Wrong affiliation at {entry.id} for model {model}")
        old = scenes[where].npcs if where in scenes else ()
        if offset + slot in occupied or any(
            dist(actor.position, point) <= CONTACT_RADIUS
            for actor in (*old, *actors[where])
        ):
            raise ValueError(f"Occupied actor slot or position at {entry.id}")
        actor = SceneNpc(offset + slot, model, point, int(traits["Level"]), force)
        actors[where].append(actor)
        occupied.add(actor.server_id)
        return actor

    if entry.site is not None:
        if any(actor.data_id == giver for actor in scene.npcs):
            raise ValueError(f"Existing mission contact {giver} cannot be moved for {entry.id}")
        start = place(0, giver, city, grounded_position(scene, entry.site))
    else:
        (start,) = (actor for actor in scene.npcs if actor.data_id == giver)
    finish = (
        start
        if not entry.report
        else place(1, entry.report, city, grounded_position(scene, entry.report_site))
    )
    row["npc"], row["turn_in_npc"] = (
        contact(start, CONTACT_RADIUS),
        contact(finish, CONTACT_RADIUS),
    )
    approach = contact_point(scene, scene.spawn, start, CONTACT_RADIUS)
    contact_point(scene, approach, finish, CONTACT_RADIUS)
    if room:
        if room in scenes or room in rooms:
            raise ValueError(f"Room {room} is already assigned")
        rooms[room] = city
        floor = replace(scene, npcs=())
        positions = trial_points(floor, len(models))
    else:
        if len(set(models)) != 1:
            raise ValueError("A field counter must credit one population")
        positions = (grounded_position(scene, point) for point in entry.sites)
    identifiers = []
    for index, (model, point) in enumerate(
        zip(models, positions, strict=True), start=2
    ):
        enemy = place(index, model, room or city, point, enemy=True)
        if not room:
            approach = route_to(
                scene,
                approach,
                MissionArea(point, 0.6),
                dry_only=True,
                require_step=True,
            )[-1]
        identifiers.append(enemy.server_id)
        targets.append(
            {
                "scene_class": room or city,
                "server_id": enemy.server_id,
                "hp": pack.enemy_health,
                "experience": 0,
                "requires_mission": entry.id,
            }
        )
    if room:
        row["action"] = {
            "copy_scene": {
                "scene_class": room,
                "professions": professions,
                "min_level": row.get("access", {}).get("min_level", 1),
                "excluded_missions": [],
                "defeat_targets": identifiers,
            }
        }
    else:
        contact_point(scene, approach, finish, CONTACT_RADIUS)
        row["action"] = {
            "loot": {
                "npc_data_id": models[0],
                "count": len(models),
                "per_defeat": 1,
                "personal_targets": True,
            }
        }
    return row


def add_rooms(profiles, scenes, root, rooms):
    """Mount only rooms with the same physical terrain as their public staging area.

    Args:
        profiles: Editable world profiles.
        scenes: Previously mounted scene catalog.
        root: Update directory.
        rooms: Mapping of private class IDs to public origins.
    """
    sources = set(rooms.values())
    add_scene_profiles(profiles, scenes, root, dict.fromkeys(sources, ()))
    definitions = {
        s["class_id"]: s
        for s in [profiles["scene"], *profiles["extra_scene"]]
        if isinstance(s, dict)
    }
    ground = localized_rows(
        root, "SceneClass", rooms.keys() | sources, ("ScenePolesInfo",)
    )
    for room, city in rooms.items():
        if (
            room in definitions
            or ground[room]["ScenePolesInfo"].casefold()
            != ground[city]["ScenePolesInfo"].casefold()
        ):
            raise ValueError(f"Encounter {room} cannot reuse terrain from {city}")
        source = definitions[city]
        spawn = list(scenes[city].spawn)
        profile = {
            "class_id": room,
            "spawn": spawn,
            "safe_point_fallback": spawn,
            "personal_copy": True,
            "require_ground_contact": True,
            "exit_to": city,
            "ground_poles": source["ground_poles"],
        }
        if "ground_mesh" in source:
            profile["ground_mesh"] = source["ground_mesh"]
        profiles["extra_scene"].append(tomlkit.item(profile))


def install_rules(profiles, pack, previous, additions):
    """Insert new predecessors ahead of older quests without removing their previous route.

    Args:
        profiles: Editable mission owner.
        pack: Reviewed links to the old story.
        previous: Mission rules before the new encounters.
        additions: Newly mounted missions in prerequisite order.

    Returns:
        Exact expected mission definitions for reload verification.
    """
    rows = {entry["mission_id"]: entry for entry in profiles["quest"]}
    expected = previous.copy()
    for addition in additions:
        key = addition["mission_id"]
        raw = dict(addition)
        if isinstance(raw.get("prerequisite_id"), dict):
            raw["prerequisite_id"] = None
        expected[key] = parse_mission(raw, None)
        rows[key] = addition
    for entry in pack.episodes:
        if key := entry.follow_up:
            old = previous[key]
            if not old.prerequisites or entry.id in old.prerequisites:
                raise ValueError(f"Invalid extension of existing mission {key}")
            permits = (*old.prerequisites, entry.id)
            expected[key] = replace(
                old, prerequisite_id=None, prerequisite_any_of=permits
            )
            rows[key].pop("prerequisite_id", None)
            rows[key]["prerequisite_any_of"] = list(permits)
    for key, row in rows.items():
        if not {"prerequisite_id", "prerequisite_any_of"} & row.keys():
            row["prerequisite_id"] = expected[key].prerequisite_id or {
                "json_null": True
            }
    order = order_missions(
        {key: expected[key] for key in rows}, expected.keys() - rows.keys()
    )
    profiles["quest"] = [rows[key] for key in order]
    return expected


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Publish the complete encounter block only after the actual runtime accepts it.

    Args:
        configs: Launch layers, starting with the map owner.
        policy: Operator's TOML file beside the shared balance plan.
        apk: Local numeric tables.
        schema: Matching numeric layout.
        output: New world file.
        combat_output: New combat file.

    Returns:
        Added quest IDs, challenge rooms and target count.
    """
    owner = configs[0]
    combat_owner = combat_output_owner(configs, output, combat_output)
    pack = EncounterPack.model_validate(read_profile_document(policy))
    plan = BalancePlan.model_validate(
        read_profile_document(policy.with_name("quest-balance.toml"))
    )
    names = ("MisLimit", "MisKillMonster", "MisCopyScene")
    tables = {
        name: data
        for name, (data, _) in load_tables(
            apk, schema.read_text(encoding="utf-8-sig"), names
        ).items()
    }
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    professions = sorted({key for key, _ in options["creation_models"]})
    base = parse_missions(options["quest"])
    resolved = resolve_episodes(root, pack, plan, tables, base)
    ids = {
        key
        for _, _, giver, enemies, _ in resolved.values()
        for key in (giver, *enemies)
    }
    ids.update(entry.report for entry in pack.episodes if entry.report)
    attributes = localized_rows(
        root, "NpcAttr", ids, ("Level", "CombatNPC", "ForceId"), integers=True
    )
    occupied = {actor.server_id for scene in scenes.values() for actor in scene.npcs}
    actors, targets, rooms = defaultdict(list), [], {}
    with cache_route_searches():
        additions = [
            stage_episode(
                entry,
                resolved[entry.id],
                scenes,
                attributes,
                pack,
                actors,
                targets,
                rooms,
                occupied,
                professions,
            )
            for entry in pack.episodes
        ]
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    profiles = world["scenario"]["profiles"]
    add_rooms(profiles, scenes, root, rooms)
    append_scene_actors(world, actors)
    combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
    expected = install_rules(profiles, pack, base, additions)
    with (
        staged_toml(owner, world) as first,
        staged_toml(combat_owner, combat) as second,
    ):
        mapped = {owner: first, combat_owner: second}
        _, primary, result = load_profile(
            [mapped.get(layer, layer) for layer in configs]
        )
        after = parse_missions(result["quest"])
        if after != expected:
            raise ValueError(
                "The encounter block unexpectedly changed existing mission rules"
            )
        mounted = {
            scene.class_id: scene for scene in (primary, *result["extra_scenes"])
        }
        parse_combat(result["combat"], mounted, after)
        publish_profiles(((first, output), (second, combat_output)))
    return {
        "added": sorted(resolved),
        "rooms": sorted(rooms),
        "targets": len(targets),
        "loaded": len(expected),
    }


def main(argv=None):
    """Compile the selected story fights into a new pair of profiles."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World, combat, then support files",
    )
    for option in ("pack", "apk", "schema", "output", "combat-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    print(
        json.dumps(
            attach(
                [path.resolve() for path in args.config],
                args.pack,
                args.apk,
                args.schema,
                args.output.resolve(),
                args.combat_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
