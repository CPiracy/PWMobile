"""Mount the outskirts route that leads to the second-rank engraving lesson."""

import argparse
import json
import tomllib
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import combat_output_owner, publish_encounters
from attach_quest_dialogues import load_profile
from attach_treasure_hunts import grounded
from prepare_mounted_copy_scene import copy_scene_profile
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions


def contact(actor, radius):
    """Encode the position of a mounted peaceful quest contact."""
    return {"data_id": actor.data_id, "position": list(actor.position), "radius": radius}


def ground_area(scene, point, radius):
    """Keep the original horizontal route and use the supported floor height."""
    return MissionArea(tuple(grounded(scene, point, radius)), radius)


def route_rows(policy, source_contact, contacts, room, points):
    """Build the public movement, rescue and field defeat steps in order."""
    radius = policy["radius"]
    guard_contact = contacts["guard"]
    opponent, = room["npcs"]
    wolves = policy["wolves"]

    def row(key, label, npc, prerequisite, action, **fields):
        payout = policy[label]
        return {
            "mission_id": key,
            "scene_class": policy["field_scene"],
            "access": {"min_level": policy["min_level"]},
            "npc": npc,
            **prerequisite,
            "experience": payout["experience"],
            "silver": payout["silver"],
            "action": action,
            **fields,
        }

    return [
        row(652, "outskirts", source_contact, {"prerequisite_id": policy["source_prerequisite"]},
            {"position": list(points["outskirts"].position), "radius": radius},
            turn_in_npc=guard_contact),
        row(653, "rescue", guard_contact, {"prerequisite_id": 652}, {"copy_scene": {
            "scene_class": room["class_id"],
            "min_level": policy["min_level"],
            "professions": list(range(15)),
            "excluded_missions": [],
            "defeat_targets": [opponent["server_id"]],
            "return_position": guard_contact["position"],
        }}, turn_in_npc=guard_contact),
        row(654, "camp", guard_contact, {"prerequisite_id": 653},
            {"position": list(points["camp"].position), "radius": radius}, turn_in_on_public_move=True),
        row(655, "wolves", contacts["camp"], {"prerequisite_id": 654}, {
            "loot": {
                "npc_data_id": wolves["data_id"], "count": len(wolves["offsets"]), "per_defeat": 1, "personal_targets": True,
            },
        }, turn_in_npc=contacts["report"]),
        row(656, "captain", contacts["camp"], {"prerequisite_any_of": [653, 654, 655]},
            {"position": list(points["captain"].position), "radius": radius}, turn_in_npc=contacts["captain"]),
    ]


def build_route(policy, scenes, previous, root):
    """Resolve the actual public contacts, reachable ground and private rescue room."""
    source = scenes[policy["source_scene"]]
    field = scenes[policy["field_scene"]]
    radius = policy["radius"]
    predecessor = previous[policy["source_prerequisite"]].turn_in_npc
    if predecessor is None or predecessor.scene_class != source.class_id:
        raise ValueError("The outskirts walk needs the preceding public report")
    points = {
        key: ground_area(field, point, radius)
        for key, point in (
            ("outskirts", policy["outskirts"]["position"]),
            ("camp", policy["camp"]["position"]),
            ("captain", policy["captain"]["search_point"]),
        )
    }

    def actor(rule, level):
        return SceneNpc(rule["server_id"], rule["data_id"], ground_area(field, rule["position"], radius).position, level, 1)

    guard, report = (actor(policy[key], 10) for key in ("guard", "report"))
    camp_rule = policy["camp"]
    camp_guard = actor({
        "server_id": camp_rule["guide_server_id"], "data_id": camp_rule["guide_data_id"], "position": camp_rule["position"],
    }, 10)
    captain_rule = policy["captain"]
    captain, = [
        npc for npc in field.npcs
        if npc.data_id == captain_rule["data_id"]
        and MissionArea(tuple(captain_rule["position"]), radius).contains(npc.position)
    ]
    wolves = policy["wolves"]
    x, y, z = wolves["position"]
    pack = [
        SceneNpc(wolves["first_server_id"] + index, wolves["data_id"],
                 ground_area(field, (x + dx, y, z + dz), 0.8).position, 35, 2)
        for index, (dx, dz) in enumerate(wolves["offsets"])
    ]
    additions = [guard, camp_guard, report, *pack]
    occupied = {npc.server_id for scene in scenes.values() for npc in scene.npcs}
    room_rule = policy["rescue"]["room"]
    if room_rule["class_id"] in scenes or occupied.intersection(
        [npc.server_id for npc in additions] + [rule["server_id"] for rule in room_rule["actors"]]
    ):
        raise ValueError("The outskirts route overlaps a mounted scene or actor")
    if len({wolf.position for wolf in pack}) != len(pack):
        raise ValueError("Each wolf needs a different supported position")
    room = copy_scene_profile(root, room_rule) | {"personal_copy": True}
    with cache_route_searches():
        legs = [
            (field.spawn, points["outskirts"]),
            (points["outskirts"].position, MissionArea(guard.position, radius)),
            (guard.position, points["camp"]),
            *((camp_guard.position, MissionArea(wolf.position, radius)) for wolf in pack),
            (pack[-1].position, MissionArea(report.position, radius)),
            (camp_guard.position, points["captain"]),
            (points["captain"].position, MissionArea(captain.position, radius)),
        ]
        for start, destination in legs:
            route_to(field, start, destination, dry_only=True)
        opponent, = room["npcs"]
        route_to(field, tuple(room["spawn"]), MissionArea(tuple(opponent["position"]), radius), dry_only=True)
    source_contact = {"data_id": predecessor.data_id, "scene_class": source.class_id, "position": list(predecessor.area.position),
                      "radius": predecessor.area.radius}
    contacts = {key: contact(npc, radius) for key, npc in {
        "guard": guard, "camp": camp_guard, "report": report, "captain": captain,
    }.items()}
    rows = route_rows(policy, source_contact, contacts, room, points)
    targets = [
        {"scene_class": room["class_id"], "server_id": opponent["server_id"], "hp": policy["rescue"]["opponent_hp"],
         "requires_mission": 653},
        *({"scene_class": field.class_id, "server_id": wolf.server_id, "hp": wolves["hp"], "requires_mission": 655}
          for wolf in pack),
    ]
    return rows, additions, room, targets


def replace_outskirts_placeholder(profiles, previous, corrected):
    """Keep the original payout ID and move its dependent rows after the corrected route."""
    old = previous[652]
    if (
        old.scene_class != 38 or old.npc is None or old.npc.data_id != 5669
        or old.turn_in_npc != old.npc or old.action is None or old.prerequisites
    ):
        raise ValueError("Mission 652 already has an independent route")
    moved = {652}
    for key, quest in previous.items():
        if moved.intersection(quest.prerequisites) or (quest.access and moved.intersection(quest.access.mission_ids)):
            moved.add(key)
    local = previous.get(2572)
    if local is not None and (local.scene_class != 38 or local.prerequisites != (652,) or 2571 not in previous):
        raise ValueError("The previous local route to 2572 is unavailable")
    remaining, dependents = [], []
    for row in profiles["quest"]:
        key = row["mission_id"]
        if key == 2572 and local is not None:
            del row["prerequisite_id"]
            row["prerequisite_any_of"] = [2571, 652]
            previous = previous | {key: parse_mission(row.unwrap(), None)}
        if key != 652:
            (dependents if key in moved else remaining).append(row)
    if len(remaining) + len(dependents) != len(profiles["quest"]) - 1:
        raise ValueError("The map must own exactly one original mission 652")
    profiles["quest"] = [*remaining, corrected, *dependents]
    return previous | {652: parse_mission(corrected, None)}


@cache_catalog_reads()
def attach_route(config, policy, output, combat_output):
    """Add the field route and the private rescue without replacing prior quests or combat."""
    combat_owner = combat_output_owner(config, output, combat_output)
    owner = config[0]
    settings, start, options = load_profile(config)
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    previous = parse_missions(options["quest"])
    rows, actors, room, targets = build_route(policy, scenes, previous, Path(settings["game_profession_cdn_root"]))
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = world["scenario"]["profiles"]
    replaced = 652 in previous
    if replaced:
        corrected, *rows = rows
        previous = replace_outskirts_placeholder(profiles, previous, corrected)
    profiles["extra_scene"].append(room)
    return publish_encounters(
        config, combat_owner, world, previous, rows, {policy["field_scene"]: actors}, targets, output, combat_output,
    ) | {"route": list(range(652, 657)), "replaced": [652] if replaced else []}


def main():
    """Compile the outskirts route using the mounted world and combat layers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--combat-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_route(
        [path.resolve() for path in args.config], policy, args.output.resolve(), args.combat_output.resolve()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
