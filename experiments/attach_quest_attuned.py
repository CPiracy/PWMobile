"""Attach the level-19 rank episode and the three reachable ordinary milestones."""

import argparse
import json
from collections import defaultdict
from math import dist
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml, trial_points
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import TravelLinks, grounded_position, publish_profiles, travel_routes
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows, read_mission_links
from pwm.config.mission_destinations import mounted_ground
from pwm.config.mission_levels import LEVEL_PATTERNS, parse_level_threshold, read_level_text
from pwm.config.profile_fields import Distance, Id, Point
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import SceneNpc, parse_cultivation
from pwm.game.global_missions import MissionArea, parse_missions
from pydantic import Field


class Commission(Model):
    """Existing local conversation and native prerequisites for its rank follow-up."""

    mission_id: Id
    legacy_parent: Id
    story_parent: Id
    rank_reports: Annotated[list[Id], Field(min_length=1)]


class RelocatedContact(Model):
    """A compatible public actor placed on the authored route."""

    server_id: Id
    data_id: Id
    position: Point


class RankEpisode(Model):
    """A grounded approach, private fight and stationary cultivation report."""

    minimum_level: Id
    previous_rank: Id
    rank_id: Id
    rank_value: Id
    path_id: Id
    trial_id: Id
    report_id: Id
    original_report_parent: Id
    scene_class: Id
    room_class: Id
    path_location: Point
    path_radius: Distance
    contact: RelocatedContact
    contact_radius: Distance
    opponent_server_id: Id
    opponent_data_id: Id
    opponent_hp: Id


class Milestone(Model):
    """One ordinary level objective with its mounted contact and predecessor."""

    mission_id: Id
    predecessor: Id
    level: Id
    scene_class: Id
    actor: Id


class EpisodePack(Model):
    """Source-bound rank chain and ordinary level reports for the current curve."""

    commission: Commission
    rank: RankEpisode
    milestone_travel: TravelLinks
    milestones: Annotated[list[Milestone], Field(min_length=1)]


def connect_commission(row, policy):
    """Open the commission from its original story while keeping its legacy entrance.

    Args:
        row: Mutable author quest in the current world file.
        policy: The reviewed commission ID and existing and added prerequisites.

    Raises:
        ValueError: The existing conversation is no longer the expected rule.
    """
    if (
        row.get("mission_id") != policy.mission_id
        or row.get("prerequisite_id") != policy.legacy_parent
        or row.get("action") != {"speak": True}
        or "prerequisite_any_of" in row
        or "access" in row
    ):
        raise ValueError(f"Unexpected legacy commission {policy.mission_id}")
    del row["prerequisite_id"]
    row["prerequisite_any_of"] = [policy.legacy_parent, policy.story_parent]


def verify_rank_source(pack, tables, links):
    """Verify native stage links, rank ancestry and explicit source level floors.

    Args:
        pack: Reviewed local route and the native IDs it replaces or attaches.
        tables: Matching embedded bonus, mission and cultivation fields.
        links: Localized numeric graph agreeing across mounted locales.

    Raises:
        ValueError: A source prerequisite, client-only link, or rank level differs.
    """
    rank, commission = pack.rank, pack.commission
    raw_rank = tables["XiuZhenLevel"][rank.rank_id]
    bases, limits = tables["MisBase"], tables["MisLimit"]
    begin = limits[bases[commission.mission_id]["m_LimitID"]]
    path = limits[bases[rank.path_id]["m_LimitID"]]
    fight = limits[bases[rank.trial_id]["m_LimitID"]]
    report = limits[bases[rank.report_id]["m_LimitID"]]
    if (
        raw_rank["m_LevelLimit"] != rank.minimum_level
        or raw_rank["m_Camp"] != -1
        or rank.previous_rank + 1 != rank.rank_id
        or any(entry["m_LowLevel"] != rank.minimum_level for entry in (begin, path, fight, report))
        or {key for key in begin["m_PreMisIDAnd"] if key > 0} != {commission.story_parent}
        or {key for key in begin["m_PreMisIDOr"] if key > 0} != set(commission.rank_reports)
        or commission.mission_id not in path["m_PreMisIDOr"]
        or rank.path_id not in fight["m_PreMisIDOr"]
        or rank.original_report_parent not in report["m_PreMisIDOr"]
        or not links[rank.path_id][0]
        or links[rank.path_id][1] != {"NextMisID0": rank.trial_id}
        or links[rank.trial_id][0]
        or links[rank.trial_id][2] != (1, 7)
    ):
        raise ValueError("The mounted level-19 chapter or its rank changed")


def native_bonus(mission_id, tables, *, award_experience):
    """Select fixed currency, title and item awards from numeric source tables.

    Args:
        mission_id: Quest whose bonus reference is being read.
        tables: Embedded numeric cross-reference and bonus rows.
        award_experience: Whether this objective offers ordinary XP.

    Returns:
        Supported fixed rewards, omitting unset values and unresolved random rewards.
    """
    base = tables["MisBase"][mission_id]
    row = tables["MisBonus"][base["m_BonusID"]]
    awards = {
        key: row[column]
        for key, column in (("silver", "m_Money"), ("skill_soul", "m_SkillSoul"), ("title_id", "m_TitleID"))
        if row[column] > 0
    }
    if award_experience and row["m_Exp"] > 0:
        awards["experience"] = row["m_Exp"]
    items = [
        {"item_id": key, "quantity": count}
        for key, count in zip(row["m_ToolID"], row["m_ToolNum"], strict=True)
        if key > 0 and count > 0
    ]
    if items:
        awards["items"] = items
    return awards


def contact(actor, radius):
    """Return the ordinary quest contact for a resolved compatible actor."""
    return {"data_id": actor.data_id, "position": list(actor.position), "radius": radius}


def build_rank_episode(pack, scenes, previous, tables, professions):
    """Prepare the author approach, private combat proof and rank report.

    Args:
        pack: Numeric source binding and independent local trial policy.
        scenes: Mounted terrain and compatible actors keyed by scene.
        previous: Installed quest rules including the existing commission.
        tables: Numeric bonus and NPC rows.
        professions: Distinct creation professions supported by the loaded profile.

    Returns:
        New mission rules, their actors and the assigned personal combat rule.

    Raises:
        ValueError: The approach, NPC IDs or room cannot be used safely.
    """
    rank, commission = pack.rank, pack.commission
    scene, room = (scenes[key] for key in (rank.scene_class, rank.room_class))
    mentor = previous[commission.mission_id].turn_in_npc
    if mentor.scene_class != scene.class_id or not room.personal_copy or room.exit_to != scene.class_id:
        raise ValueError("The rank episode requires its public report and a local private battle room")
    identifiers = {actor.server_id for map_ in scenes.values() for actor in map_.npcs}
    if rank.contact.server_id == rank.opponent_server_id or identifiers & {
        rank.contact.server_id,
        rank.opponent_server_id,
    }:
        raise ValueError("The rank episode cannot replace installed actors")
    attributes = tables["NpcAttr"][rank.contact.data_id]
    enemy = tables["NpcAttr"][rank.opponent_data_id]
    if attributes["m_ForceId"] != 1 or enemy["m_ForceId"] not in (2, 3) or enemy["m_Level"] < rank.minimum_level:
        raise ValueError("The selected rank contact or opponent is incompatible")
    ally = SceneNpc(
        rank.contact.server_id,
        rank.contact.data_id,
        grounded_position(scene, rank.contact.position),
        attributes["m_Level"],
        1,
    )
    point = grounded_position(scene, rank.path_location)
    approach = MissionArea(point, rank.path_radius)
    path = route_to(scene, mentor.area.position, approach, require_step=True, dry_only=True)
    route_to(scene, path[-1], MissionArea(ally.position, rank.contact_radius), require_step=True, dry_only=True)
    reserved = {
        actor_id
        for quest in previous.values()
        if quest.copy_scene is not None and quest.copy_scene.scene_class == room.class_id
        for actor_id in quest.copy_scene.defeat_targets
    }
    (spot,) = trial_points(room, 1, reusable=reserved)
    opponent = SceneNpc(rank.opponent_server_id, rank.opponent_data_id, spot, enemy["m_Level"], enemy["m_ForceId"])
    receiver = contact(ally, rank.contact_radius)
    rows = [
        {
            "mission_id": rank.path_id,
            "scene_class": scene.class_id,
            "prerequisite_id": commission.mission_id,
            "access": {
                "min_level": rank.minimum_level,
                "all_of": [commission.story_parent],
                "any_of": commission.rank_reports,
            },
            "npc": {"data_id": mentor.data_id, "position": list(mentor.area.position), "radius": mentor.area.radius},
            "action": {"position": list(point), "radius": rank.path_radius},
            "turn_in_npc": receiver,
            **native_bonus(rank.path_id, tables, award_experience=True),
        },
        {
            "mission_id": rank.trial_id,
            "scene_class": scene.class_id,
            "prerequisite_id": rank.path_id,
            "npc": receiver,
            "action": {
                "copy_scene": {
                    "scene_class": room.class_id,
                    "min_level": rank.minimum_level,
                    "professions": professions,
                    "excluded_missions": [],
                    "defeat_targets": [opponent.server_id],
                }
            },
            **native_bonus(rank.trial_id, tables, award_experience=True),
        },
        {
            "mission_id": rank.report_id,
            "scene_class": scene.class_id,
            "prerequisite_id": rank.trial_id,
            "access": {"min_level": rank.minimum_level},
            "npc": receiver,
            "action": {"reach_cultivation": rank.rank_value, "cultivation_trial_id": rank.trial_id},
            **native_bonus(rank.report_id, tables, award_experience=False),
        },
    ]
    combat = {
        "scene_class": room.class_id,
        "server_id": opponent.server_id,
        "hp": rank.opponent_hp,
        "requires_mission": rank.trial_id,
    }
    return rows, {scene.class_id: [ally], room.class_id: [opponent]}, combat


def build_level_reports(pack, scenes, root, previous, tables, links, ceiling):
    """Build level reports at their source contacts without selling further experience.

    Args:
        pack: Reviewed local milestone list.
        scenes: Existing public terrain keyed by scene class.
        root: Mounted numeric tables and localized objective references.
        previous: Already configured ordinary mission rules.
        tables: Matching embedded mission, limit, NPC and bonus rows.
        links: Validated numeric objective types and links.
        ceiling: Highest naturally reachable level of the composed profile.

    Returns:
        Native level mission rules and newly mounted mission actors.

    Raises:
        ValueError: A threshold, contact, predecessor, or path has changed.
    """
    wanted = {row.mission_id for row in pack.milestones}
    text = {locale: read_level_text(root, locale, wanted) for locale in LEVEL_PATTERNS}
    actors = defaultdict(list)
    rows = []
    for spec in pack.milestones:
        key, scene = spec.mission_id, scenes[spec.scene_class]
        base = tables["MisBase"][key]
        limit = tables["MisLimit"][base["m_LimitID"]]
        mounted = tables["SceneNpc"][spec.actor]
        model = tables["NpcAttr"][mounted["m_DataID"]]
        if (
            key in previous
            or spec.predecessor not in previous
            or spec.level > ceiling
            or links[key][0]
            or links[key][2] != (2, 8)
            or links[spec.predecessor][1].get("NextMisID0") != key
            or {value for value in limit["m_PreMisIDOr"] if value > 0} != {spec.predecessor}
            or any(parse_level_threshold(locale, text[locale][key]) != (0, spec.level) for locale in text)
            or mounted["m_SceneID"] != scene.class_id
            or model["m_ForceId"] != 1
        ):
            raise ValueError(f"Level milestone {key} has incompatible source requirements")
        location = grounded_position(scene, tuple(mounted[f"m_Pos{axis}"] for axis in "XYZ"))
        existing = [
            actor for actor in scene.npcs if actor.data_id == mounted["m_DataID"] and dist(actor.position, location) < 0.1
        ]
        if len(existing) > 1:
            raise ValueError(f"Level milestone {key} has multiple mounted actors")
        npc = existing[0] if existing else SceneNpc(spec.actor, mounted["m_DataID"], location, model["m_Level"], 1)
        radius = model["m_DialogRadius"]
        route_to(scene, tuple(scene.spawn), MissionArea(npc.position, radius), dry_only=True)
        if npc not in scene.npcs:
            if any(other.server_id == npc.server_id for other in scene.npcs):
                raise ValueError(f"Level milestone {key} would replace a mounted actor")
            actors[scene.class_id].append(npc)
        rows.append(
            {
                "mission_id": key,
                "scene_class": scene.class_id,
                "prerequisite_id": spec.predecessor,
                "npc": contact(npc, radius),
                "action": {"reach_level": spec.level},
                **native_bonus(key, tables, award_experience=False),
            }
        )
    return rows, actors


def add_scene_profiles(profiles, scenes, root, routes):
    """Make the checked public maps editable and add only declared travel links.

    Args:
        profiles: In-memory world profile section owning the scene documents.
        scenes: Original resolved map instances including discovered public scenes.
        root: Mounted terrain directory.
        routes: New directions grouped by source map.

    Raises:
        ValueError: A discovered scene cannot be mounted on the same terrain.
    """
    inline = {row["class_id"]: row for row in (profiles["scene"], *profiles["extra_scene"]) if isinstance(row, dict)}
    missing = routes.keys() - inline.keys()
    rows = localized_rows(root, "SceneClass", missing, ("ScenePolesInfo",)) if missing else {}
    for key in missing:
        scene = scenes[key]
        path, ground = mounted_ground(root, rows[key], key)
        if ground.payload != scene.ground.payload:
            raise ValueError(f"Discovered map {key} has a different ground profile")
        profile = {
            "class_id": key,
            "spawn": list(scene.spawn),
            "ground_poles": str(path),
            "require_ground_contact": True,
            "move_speed": 3.6,
        }
        profiles["extra_scene"].append(tomlkit.item(profile))
        inline[key] = profiles["extra_scene"][-1]
    for key, additions in routes.items():
        if additions:
            inline[key]["feitian_routes"] = [*inline[key].get("feitian_routes", []), *additions]


@cache_catalog_reads()
def attach(configs, pack, apk, schema, world_output, combat_output):
    """Install the verified rank episode and ordinary reports in new launch documents.

    Args:
        configs: World, combat and unchanged launch support.
        pack: Reviewed local progression episode policy.
        apk: Local Global JD reference APK.
        schema: Matching numeric table schema.
        world_output: New sibling of the input world.
        combat_output: New sibling of the input combat profile.

    Returns:
        The new mission IDs and the existing commission that gains an entrance.

    Raises:
        ValueError: A profile, source fact, actor, or mission is unsuitable.
        FileExistsError: A destination is already in use.
    """
    owner = configs[0]
    combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
    if owner == combat_owner or world_output == combat_output:
        raise ValueError("The rank episode needs distinct map and combat profiles")
    for source, output in ((owner, world_output), (combat_owner, combat_output)):
        if output.parent != source.parent or output in configs:
            raise ValueError("Write each output beside its original input")
        if output.exists():
            raise FileExistsError(output)
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    tables = {
        key: values
        for key, (values, _) in load_tables(
            apk,
            schema.read_text(encoding="utf-8-sig"),
            ("MisBase", "MisBonus", "MisLimit", "NpcAttr", "SceneNpc", "TeleportFeiTian", "XiuZhenLevel"),
        ).items()
    }
    links = read_mission_links(root)
    verify_rank_source(pack, tables, links)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    previous = parse_missions(options["quest"])
    available = options["progression"]["automatic"]["max_auto_level"]
    roles = sorted({key for key, _ in options["creation_models"]})
    with cache_route_searches():
        additions, actors, target = build_rank_episode(pack, scenes, previous, tables, roles)
        milestones, contacts = build_level_reports(pack, scenes, root, previous, tables, links, available)
        routes = travel_routes(pack.milestone_travel, scenes, tables["TeleportFeiTian"])
    additions.extend(milestones)
    new = {row["mission_id"] for row in additions}
    if len(new) != len(additions) or new & previous.keys() or pack.rank.minimum_level > available:
        raise ValueError("The rank episode requires new mission IDs and an attainable level")
    for key, npcs in contacts.items():
        actors.setdefault(key, []).extend(npcs)
    world, combat = (tomlkit.parse(path.read_text(encoding="utf-8-sig")) for path in (owner, combat_owner))
    profiles = world["scenario"]["profiles"]
    add_scene_profiles(profiles, scenes, root, routes)
    append_scene_actors(world, actors)
    quests = profiles["quest"]
    (commission,) = (row for row in quests if row["mission_id"] == pack.commission.mission_id)
    connect_commission(commission, pack.commission)
    quests.extend(tomlkit.item(additions))
    rank = pack.rank
    ranks = profiles["cultivation"]["ranks"]
    ranks.append(
        {
            "rank_id": rank.rank_id,
            "camp": -1,
            "level": rank.rank_value,
            "previous_rank": rank.previous_rank,
            "trial_missions": [rank.trial_id],
        }
    )
    combat["scenario"]["profiles"]["combat"]["targets"].append(target)
    with staged_toml(owner, world) as map_path, staged_toml(combat_owner, combat) as combat_path:
        stage = {owner: map_path, combat_owner: combat_path}
        _, primary, resolved = load_profile([stage.get(path, path) for path in configs])
        parsed = parse_missions(resolved["quest"])
        if set(parsed) != previous.keys() | new or any(
            parsed[key] != previous[key] for key in previous if key != pack.commission.mission_id
        ):
            raise ValueError("The rank episode unexpectedly changed an existing mission")
        parse_cultivation(resolved["cultivation"], parsed)
        final_scenes = {scene.class_id: scene for scene in (primary, *resolved["extra_scenes"])}
        if any(set(scenes[key].npcs) - set(final_scenes[key].npcs) for key in routes):
            raise ValueError("An existing public route actor was lost during composition")
        parse_combat(resolved["combat"], final_scenes, parsed)
        publish_profiles(((map_path, world_output), (combat_path, combat_output)))
    return {"added": sorted(new), "commission": pack.commission.mission_id, "cultivation_rank": rank.rank_id}


def main(argv=None):
    """Write new local profiles after checking the relevant source IDs and ground."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True, help="Map first, then launch support")
    for name in ("pack", "apk", "schema", "world-output", "combat-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        EpisodePack.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
        args.combat_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
