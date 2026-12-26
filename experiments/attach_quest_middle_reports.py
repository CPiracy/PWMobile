"""Attach the ordinary level 50–75 reports and their actual missing prerequisites."""

import argparse
import json
from collections import defaultdict
from math import dist
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_attuned import contact, native_bonus
from attach_quest_defeats import append_scene_actors, staged_toml
from attach_quest_dialogues import attach_quests, load_profile
from attach_quest_progression_levels import grounded_position
from attach_quest_veteran_reports import selected_reward_catalog
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import cache_catalog_reads, read_mission_contacts, read_mission_links
from pwm.config.mission_cultivation import resolve_cultivation
from pwm.config.mission_levels import LEVEL_PATTERNS, parse_level_threshold, read_level_text
from pwm.config.profile_fields import Id, Point
from pwm.game.global_game import SceneNpc, parse_cultivation
from pwm.game.global_missions import MissionArea, parse_missions
from pydantic import Field


class ReportContact(Model):
    """A native peaceful model at its existing position or a vetted public placement."""

    scene_class: Id
    actor_id: Id
    server_id: Id | None = None
    position: Point | None = None


class OrdinaryReport(Model):
    """One ordinary level objective with verified admission and delivery contacts."""

    mission_id: Id
    predecessor: Id
    level: Id
    offer: ReportContact
    recipient: ReportContact | None = None


class MidLevelPack(Model):
    """Fixed level reports plus the existing game's socket and cultivation mechanisms."""

    socket_lesson: Id
    socket_parent: Id
    rank_report: Id
    rank_parent: Id
    rank_id: Id
    rank_trial: Id
    reports: Annotated[list[OrdinaryReport], Field(min_length=1)]


def build_report(spec, offer, recipient, reward):
    """Keep the original objective threshold and both contacts where they differ."""
    row = {
        "mission_id": spec.mission_id,
        "prerequisite_id": spec.predecessor,
        "scene_class": spec.offer.scene_class,
        "npc": offer,
        "action": {"reach_level": spec.level},
        **reward,
    }
    if spec.recipient is not None:
        row["turn_in_npc"] = recipient | {"scene_class": spec.recipient.scene_class}
    return row


def resolve_contact(spec, scenes, tables, actors):
    """Reuse the mounted actor or add its peaceful model at checked ground."""
    scene = scenes[spec.scene_class]
    source = tables["SceneNpc"][spec.actor_id]
    model_id = source["m_DataID"]
    model = tables["NpcAttr"][model_id]
    if (
        source["m_SceneID"] != scene.class_id
        or model["m_ForceId"] != 1
        or not scene.supports_public_return
        or (spec.server_id is None) != (spec.position is None)
    ):
        raise ValueError(f"Unverified public report contact {spec.actor_id}")
    hint = spec.position or tuple(source[f"m_Pos{axis}"] for axis in "XYZ")
    position = grounded_position(scene, hint)
    pool = (*scene.npcs, *actors[scene.class_id])
    matching = [npc for npc in pool if npc.data_id == model_id and dist(npc.position, position) < 0.1]
    if len(matching) > 1:
        raise ValueError(f"Report contact {spec.actor_id} is ambiguous")
    if matching:
        npc = matching[0]
    else:
        server_id = spec.server_id or spec.actor_id
        if any(other.server_id == server_id for other in pool):
            raise ValueError(f"Report contact {spec.actor_id} would replace a mounted actor")
        npc = SceneNpc(server_id, model_id, position, model["m_Level"], 1)
        actors[scene.class_id].append(npc)
    radius = model["m_DialogRadius"]
    route_to(scene, scene.spawn, MissionArea(npc.position, radius), dry_only=True)
    return contact(npc, radius)


def verify_reports(pack, scenes, root, tables):
    """Confirm source IDs, chapter predecessors, and exact ordinary level objectives."""
    links = read_mission_links(root)
    rank = resolve_cultivation(root, {pack.rank_report}, catalog=links, fallback={pack.rank_report: pack.rank_id})[
        pack.rank_report
    ]
    keys = {report.mission_id for report in pack.reports}
    text = {locale: read_level_text(root, locale, keys) for locale in LEVEL_PATTERNS}
    placements = read_mission_contacts(root, keys)
    bases, limits = (tables[key] for key in ("MisBase", "MisLimit"))
    socket = bases[pack.socket_lesson]
    if (
        links[pack.socket_lesson][2] != (2, 13)
        or socket["m_LogicID"][0] != 1
        or pack.socket_parent not in limits[socket["m_LimitID"]]["m_PreMisIDOr"]
        or rank["status"] != "ready"
        or rank["parent"] != pack.rank_parent
    ):
        raise ValueError("The socket or cultivation prerequisite differs from the native tables")
    seen = set()
    for spec in pack.reports:
        key, parent = spec.mission_id, spec.predecessor
        record = bases[key]
        limit = limits[record["m_LimitID"]]
        shape = tables["MisLevelUp"][record["m_LogicID"][0]]["m_MisTraceType"]
        if (
            key in seen
            or links[key][0]
            or links[key][2] != (2, 8)
            or links[parent][1].get("NextMisID0") != key
            or {value for value in limit["m_PreMisIDOr"] if value > 0} != {parent}
            or shape != 1
            or any(parse_level_threshold(locale, rows[key]) != (0, spec.level) for locale, rows in text.items())
        ):
            raise ValueError(f"Ordinary report {key} has a different objective")
        for prefix, ref in (("Acept", spec.offer), ("Comit", spec.recipient or spec.offer)):
            scene_id, model_id = (int(placements[key][f"{prefix}Npc{name}"]) for name in ("SceneID", "DataID"))
            if (
                ref.scene_class not in scenes
                or scene_id > 0
                and scene_id != ref.scene_class
                or model_id > 0
                and model_id != tables["SceneNpc"][ref.actor_id]["m_DataID"]
            ):
                raise ValueError(f"Ordinary report {key} needs a supported source contact")
        seen.add(key)
    return rank["min_level"]


def public_destinations(scenes, origin):
    """Find maps connected by the existing public routes."""
    reached, pending = {origin}, [origin]
    while pending:
        scene = scenes[pending.pop()]
        for route in scene.feitian_routes:
            target = route.destination_scene
            if target not in reached:
                reached.add(target)
                pending.append(target)
    return reached


@cache_catalog_reads()
def attach(configs, pack, apk, schema, output, bag_output):
    """Bind the reports, add their rewards, and verify all effective previous missions."""
    from attach_quest_sockets import build_socket_lessons

    owner = configs[0]
    launch, primary, options = load_profile(configs)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    previous = parse_missions(options["quest"])
    root = Path(launch["game_profession_cdn_root"])
    tables = {
        key: values
        for key, (values, _) in load_tables(
            apk,
            schema.read_text(encoding="utf-8-sig"),
            ("MisBase", "MisBonus", "MisLimit", "MisLevelUp", "NpcAttr", "SceneNpc"),
        ).items()
    }
    rank_floor = verify_reports(pack, scenes, root, tables)
    rank = parse_cultivation(options["cultivation"], previous).trials.get(pack.rank_trial)
    if rank is None or rank.rank_id != pack.rank_id or rank.level != rank_floor:
        raise ValueError("The midlevel report needs the installed advancement trial")
    if options["progression"]["automatic"]["max_auto_level"] < max(report.level for report in pack.reports):
        raise ValueError("The current ordinary curve cannot reach all selected level reports")
    map_ids = {ref.scene_class for spec in pack.reports for ref in (spec.offer, spec.recipient or spec.offer)}
    if not map_ids <= public_destinations(scenes, 11) or any(
        11 not in public_destinations(scenes, key) for key in map_ids
    ):
        raise ValueError("Mount both directions of the existing public routes before these reports")
    instructor = previous[pack.rank_parent].turn_in_npc
    if instructor is None:
        raise ValueError("The cultivation report needs its installed predecessor and contact")
    bag = read_profile_document(Path(launch["game_bag"]))
    (lesson,) = build_socket_lessons(
        {
            "training_socket": bag["training_socket"],
            "lessons": [
                {
                    "mission_id": pack.socket_lesson,
                    "prerequisite_id": pack.socket_parent,
                    **native_bonus(pack.socket_lesson, tables, award_experience=True),
                }
            ],
        },
        scenes,
        previous,
    )
    new = [
        lesson,
        {
            "mission_id": pack.rank_report,
            "prerequisite_id": pack.rank_parent,
            "scene_class": instructor.scene_class,
            "npc": {
                "data_id": instructor.data_id,
                "position": list(instructor.area.position),
                "radius": instructor.area.radius,
            },
            "action": {"reach_cultivation": rank_floor, "cultivation_trial_id": pack.rank_trial},
            **native_bonus(pack.rank_report, tables, award_experience=False),
        },
    ]
    actors = defaultdict(list)
    with cache_route_searches():
        for spec in pack.reports:
            offer = resolve_contact(spec.offer, scenes, tables, actors)
            recipient = resolve_contact(spec.recipient, scenes, tables, actors) if spec.recipient is not None else offer
            new.append(
                build_report(spec, offer, recipient, native_bonus(spec.mission_id, tables, award_experience=True))
            )
    items = {entry["item_id"] for row in new for entry in row.get("items", ())}
    with selected_reward_catalog(configs, bag_output, items) as (world, *extra):
        document = tomlkit.parse(world.read_text(encoding="utf-8-sig"))
        append_scene_actors(document, {key: added for key, added in actors.items() if added})
        with staged_toml(owner, document) as stage:
            result = attach_quests(
                [stage, *extra], output, lambda *_: new, "Includes the authored ordinary level 50–75 reports."
            )
    return result | {"added_ids": [row["mission_id"] for row in new], "reward_items": sorted(items)}


def main(argv=None):
    """Write a new world and mounted reward selection beside their inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World first, then launch support")
    for name in ("pack", "apk", "schema", "world-output", "bag-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        MidLevelPack.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
        args.bag_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
