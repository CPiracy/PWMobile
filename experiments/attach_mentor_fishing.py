"""Attach daily mentor fishing objectives to a reachable native fish shoal."""

import argparse
import json
import tomllib
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_mentor_crafts import workshop_contact
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import attach_quests
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.game.global_craft import FISHING
from pwm.game.global_missions import MissionArea


def build_fishing_lessons(policy, scenes, previous):
    """Verify walking access to the shoal and retain the workshop for manual reports."""
    hall, npc = workshop_contact(policy, scenes, previous)
    shoal = policy["shoal"]
    field = scenes[shoal["scene_class"]]
    outgoing, = [route for route in hall.feitian_routes if route.destination_scene == field.class_id]
    incoming, = [route for route in field.feitian_routes if route.destination_scene == hall.class_id]
    target = MissionArea(tuple(shoal["position"]), shoal["radius"])
    contact = MissionArea(tuple(npc["position"]), npc["radius"])
    with cache_route_searches():
        route_to(hall, contact.position, outgoing.entrance, dry_only=True)
        path = route_to(field, outgoing.destination, target, require_step=True, dry_only=True)
        route_to(field, path[-1], incoming.entrance, dry_only=True)
        route_to(hall, incoming.destination, contact, dry_only=True)
    return [
        {
            "mission_id": row["mission_id"],
            "scene_class": hall.class_id,
            "prerequisite_id": None,
            "npc": npc,
            "turn_in_npc": npc,
            "repeat_daily": True,
            "experience": row["experience"],
            "silver": row["silver"],
            "action": {"item_operation": {"kind": "fish", "count_by": "operations", "count": row["count"]}},
        }
        for row in policy["lessons"]
    ]


@cache_catalog_reads()
def attach_mentor_fishing(config, policy, output, bag_output):
    """Mount a typed gathering source and the three lessons in new sibling files."""
    owner, *extras = config
    if output.parent != owner.parent or bag_output.parent != owner.parent or output == bag_output:
        raise ValueError("Use distinct sibling outputs for the world and catalog")
    if output.exists():
        raise FileExistsError(output)
    loaded = ConfigFiles.load(config)
    root = ("scenario", "profiles")
    if any(loaded.owners.get((*root, name)) != owner for name in ("quest", "bag")) or any(
        path[:3] == (*root, "craft") and provider != owner for path, provider in loaded.owners.items()
    ):
        raise ValueError("Pass the quest, backpack and crafting owner as the first config")
    if loaded.owners.get(("game", "mentor", "missions")) != owner:
        raise ValueError("The main world must own the existing mentor policies")
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    bag = tomlkit.parse((owner.parent / profiles["bag"]).read_text(encoding="utf-8-sig"))
    craft = profiles["craft"]
    shoal = policy["shoal"]
    if shoal["skill_type"] != FISHING or shoal["skill_level"] > policy["fishing_level"]:
        raise ValueError("The starter fishing level must allow the selected fish shoal")
    craft["fishing_level"] = max(craft.get("fishing_level", 0), policy["fishing_level"])
    craft["additional_sources"] = [*craft.get("additional_sources", ()), shoal]
    bag["items"].setdefault(str(shoal["item_id"]), {"bound": False})
    profiles["bag"] = bag_output.name
    daily = [row["mission_id"] for row in policy["lessons"]]
    document["game"]["mentor"]["missions"] = [*loaded.model.game.mentor.missions, *daily]
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with staged_toml(owner, document) as staged:
            report = attach_quests(
                [staged.resolve(), *extras], output, lambda scenes, previous: build_fishing_lessons(policy, scenes, previous),
                "Includes authored mentor fishing lessons.", with_previous=True,
            )
        cleanup.pop_all()
    return report | {"fishing": daily, "shoal": shoal["pos_id"]}


def main():
    """Compile the mentor fishing rules into the selected world profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bag-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_mentor_fishing(
        [path.resolve() for path in args.config], policy, args.output.resolve(), args.bag_output.resolve()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
