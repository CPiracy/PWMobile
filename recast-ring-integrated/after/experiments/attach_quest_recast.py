"""Add the paid equipment recast lesson to an existing engraving route."""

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
from pwm.game.global_recast import validate_rules
from pwm.game.global_shop import parse_shop


def build_lesson(policy, scenes, previous):
    """Offer the exercise at the reachable public contact finishing engraving."""
    lesson = policy["lesson"]
    parent = previous.get(lesson["prerequisite_id"])
    if parent is None or parent.turn_in_npc is None:
        raise ValueError("Recast requires the mounted engraving lesson and its public contact")
    contact = parent.turn_in_npc
    scene = scenes[contact.scene_class]
    if not scene.supports_public_return or not any(
        actor.force in (0, 1)
        and actor.data_id == contact.data_id
        and scene.reaches_objective(actor.position, contact.area)
        for actor in scene.npcs
    ):
        raise ValueError("Recast lesson contact must be within reach on the public map")
    npc = {"data_id": contact.data_id, "position": list(contact.area.position), "radius": contact.area.radius}
    return [
        {
            **lesson,
            "scene_class": scene.class_id,
            "access": {"min_level": policy["recast"]["min_level"]},
            "npc": npc,
            "turn_in_npc": npc,
            "action": {"item_operation": {"kind": "recast", "count_by": "operations", "count": 1}},
        }
    ]


@cache_catalog_reads()
def attach_recast(config, policy, output, bag_output):
    """Compile the catalog, supply offer and recast exercise into sibling outputs."""
    owner, *extras = config
    if output.parent != owner.parent or bag_output.parent != owner.parent or output == bag_output:
        raise ValueError("Use distinct sibling outputs for the world and backpack catalog")
    if output.exists():
        raise FileExistsError(output)
    loaded = ConfigFiles.load(config)
    root = ("scenario", "profiles")
    if any(loaded.owners.get((*root, name)) != owner for name in ("bag", "quest")):
        raise ValueError("The first config must own the complete quest list and backpack reference")
    profiles = loaded.model.scenario.profiles
    if loaded.model.game.recast is not None or profiles.shop is None or profiles.common_limit_shop is None:
        raise ValueError("Mount a world with ordinary merchant supplies and without an existing recast pack")
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profile = document["scenario"]["profiles"]
    bag = tomlkit.parse((owner.parent / profile["bag"]).read_text(encoding="utf-8-sig"))
    add_workshop_supplies(document, bag, policy)
    profile["bag"] = bag_output.name
    options = policy["recast"]
    document["game"]["recast"] = {
        "min_level": options["min_level"],
        "rules": [
            options["recipe"] | {"item_id": item_id, "attribute": int(attribute)}
            for attribute, items in options["equipment"].items()
            for item_id in items
        ],
    }
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with staged_toml(owner, document) as stage:
            staged = [stage.resolve(), *extras]
            _, _, options = load_profile(staged)
            settings = ConfigFiles.load(staged).model
            validate_rules(settings.game.recast, options["bag"])
            parse_shop(options["shop"], options["bag"], offers=settings.economy.shop)
            report = attach_quests(
                staged,
                output,
                lambda scenes, previous: build_lesson(policy, scenes, previous),
                "Includes an authored paid equipment recast lesson.",
                with_previous=True,
            )
        cleanup.pop_all()
    return report | {"recast_lesson": policy["lesson"]["mission_id"]}


def main():
    """Mount paid recasting beside a selected complete launch profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bag-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    print(
        json.dumps(
            attach_recast(
                [path.resolve() for path in args.config], policy, args.output.resolve(), args.bag_output.resolve()
            )
        )
    )


if __name__ == "__main__":
    main()
