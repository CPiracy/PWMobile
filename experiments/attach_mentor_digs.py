"""Add confirmed map digging to an already mounted mentor workshop."""

import argparse
import json
import tomllib
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from attach_mentor_crafts import add_workshop_supplies, workshop_contact
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import attach_quests
from pwm.config.documents import ConfigFiles
from pwm.game.global_missions import MissionArea


def build_mentor_digs(policy, scenes, previous):
    """Use one verified treasure map for the three mentor dig counts."""
    scene, npc = workshop_contact(policy, scenes, previous)
    site = policy["map"]
    destination = scenes.get(site["scene_class"])
    area = MissionArea(tuple(site["position"]), site["radius"])
    if destination is None or not destination.supports_public_return or destination.pickup_approach(area) is None:
        raise ValueError("The chosen treasure map has no reachable public dig site")
    return [
        {
            "mission_id": row["mission_id"],
            "scene_class": scene.class_id,
            "prerequisite_id": None,
            "npc": npc,
            "turn_in_npc": npc,
            "repeat_daily": True,
            "access": {"min_level": site["min_level"]},
            "experience": row["experience"],
            "silver": row["silver"],
            "action": {
                "item_operation": {
                    "kind": "dig_treasure",
                    "count_by": "operations",
                    "item_id": site["item_id"],
                    "source_id": site["item_id"],
                    "scene_class": site["scene_class"],
                    "count": row["count"],
                }
            },
        }
        for row in policy["lessons"]
    ]


def attach_mentor_digs(config, policy, output, bag_output):
    """Write a new quest world and its additive backpack selection."""
    owner, *extras = config
    if output.parent != owner.parent or bag_output.parent != owner.parent or output == bag_output:
        raise ValueError("Use distinct sibling outputs for the world and catalog")
    if output.exists():
        raise FileExistsError(output)
    loaded = ConfigFiles.load(config)
    root = ("scenario", "profiles")
    if any(loaded.owners.get((*root, name)) != owner for name in ("quest", "bag")):
        raise ValueError("Pass the quest and bag owner as the first config")
    if loaded.owners.get(("game", "mentor", "missions")) != owner:
        raise ValueError("The main world must own the existing mentor policies")
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    bag = tomlkit.parse((owner.parent / profiles["bag"]).read_text(encoding="utf-8-sig"))
    add_workshop_supplies(document, bag, policy)
    profiles["bag"] = bag_output.name
    ids = [row["mission_id"] for row in policy["lessons"]]
    document["game"]["mentor"]["missions"] = [*loaded.model.game.mentor.missions, *ids]
    document["game"]["treasure_maps"] = [
        *(row.model_dump() for row in loaded.model.game.treasure_maps), policy["map"]
    ]
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with staged_toml(owner, document) as staging:
            report = attach_quests(
                [staging.resolve(), *extras], output, lambda scenes, previous: build_mentor_digs(policy, scenes, previous),
                "Includes authored mentor treasure-map assignments.", with_previous=True,
            )
        cleanup.callback(output.unlink)
        merged = ConfigFiles.load([output, *extras]).model
        item = policy["map"]["item_id"]
        offers = merged.scenario.profiles.common_limit_shop.offers.values()
        if not any(row.item_id == item and row.include_in_rotation is False for row in offers):
            raise ValueError("The main world does not publish an available treasure map")
        cleanup.pop_all()
    return report | {"digs": ids, "map": item}


def main():
    """Compile the mentor treasure map into the selected live launch layers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bag-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_mentor_digs(
        [path.resolve() for path in args.config], policy, args.output.resolve(), args.bag_output.resolve()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
