"""Mount equipment-slot engraving lessons and reachable starter materials."""

import argparse
import json
import tomllib
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from attach_mentor_crafts import add_workshop_supplies
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import attach_quests, load_profile
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.game.global_engraving import validate_rules
from pwm.game.global_missions import MissionArea


def build_lessons(policy, scenes, previous):
    """Offer each ready lesson at its predecessor's peaceful report contact."""
    for row in policy["lessons"]:
        parents = [previous[key] for key in row["predecessors"] if key in previous]
        if not parents:
            continue
        if instructor := row.get("instructor"):
            scene = scenes[instructor["scene_class"]]
            contact_id = instructor["data_id"]
            area = MissionArea(tuple(instructor["position"]), instructor["radius"])
        else:
            contact = parents[0].turn_in_npc
            if contact is None or any(parent.turn_in_npc != contact for parent in parents):
                raise ValueError(f"Engraving lesson {row['mission_id']} needs one report contact")
            scene = scenes[contact.scene_class]
            contact_id, area = contact.data_id, contact.area
        if not scene.supports_public_return or not any(
            actor.force in (0, 1)
            and actor.data_id == contact_id
            and scene.reaches_objective(actor.position, area)
            for actor in scene.npcs
        ):
            raise ValueError(f"Engraving lesson {row['mission_id']} needs a reachable public instructor")
        npc = {"data_id": contact_id, "position": list(area.position), "radius": area.radius}
        yield {
            "mission_id": row["mission_id"],
            "scene_class": scene.class_id,
            "prerequisite_any_of": [parent.mission_id for parent in parents],
            "npc": npc,
            "turn_in_npc": npc,
            "access": {"min_level": policy["engraving"]["min_level"]},
            "experience": row["experience"],
            "silver": row["silver"],
            "action": {"item_operation": {
                "kind": "engrave", "count_by": "operations", "count": 1, "scene_class": scene.class_id,
            } | ({"min_rank": row["min_rank"]} if "min_rank" in row else {})},
        }


@cache_catalog_reads()
def attach_engraving(config, policy, output, bag_output):
    """Compile the lessons without replacing any existing world, offer or catalog item."""
    owner, *extras = config
    if output.parent != owner.parent or bag_output.parent != owner.parent or output == bag_output:
        raise ValueError("Use distinct sibling outputs for the world and backpack catalog")
    if output.exists():
        raise FileExistsError(output)
    loaded = ConfigFiles.load(config)
    if any(loaded.owners.get(("scenario", "profiles", key)) != owner for key in ("bag", "quest")):
        raise ValueError("The first config must own the complete quest list and backpack reference")
    if loaded.model.game.engraving is not None:
        raise ValueError("The mounted profile already configures engraving")
    mounted = loaded.model.scenario.profiles
    if mounted.shop is None or mounted.common_limit_shop is None:
        raise ValueError("Engraving requires an available ordinary merchant and common catalog")
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    bag = tomlkit.parse((owner.parent / profiles["bag"]).read_text(encoding="utf-8-sig"))
    add_workshop_supplies(document, bag, policy)
    profiles["bag"] = bag_output.name
    document["game"]["engraving"] = policy["engraving"] | {"rules": [
        {key: value for key, value in attribute.items() if key != "material_id"} | {
            "ranks": [rank | {"material_id": attribute["material_id"]} for rank in policy["ranks"]],
        }
        for attribute in policy["attributes"]
    ]}
    ready = set()

    def build(scenes, previous):
        """Track compiled lessons and the source prerequisites that remain unmounted."""
        rows = list(build_lessons(policy, scenes, previous))
        ready.update(row["mission_id"] for row in rows)
        return rows

    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with staged_toml(owner, document) as staging:
            staged = [staging.resolve(), *extras]
            _, _, options = load_profile(staged)
            validate_rules(ConfigFiles.load(staged).model.game.engraving, options["bag"])
            report = attach_quests(staged, output, build, "Includes authored equipment engraving lessons.", with_previous=True)
        cleanup.pop_all()
    deferred = sorted({row["mission_id"] for row in policy["lessons"]} - ready)
    return report | {"engraving_lessons": sorted(ready), "deferred": deferred}


def main():
    """Compile the starter engraving pack into a selected complete launch profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bag-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_engraving(
        [path.resolve() for path in args.config], policy, args.output.resolve(), args.bag_output.resolve()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
