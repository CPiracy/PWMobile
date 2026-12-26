"""Mount authored socket lessons beside an existing quest and equipment catalog."""

import argparse
import json
import tomllib
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import attach_quests, load_profile
from pwm.config.documents import ConfigFiles
from pwm.config.inventory import TrainingSocket
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.game.lab_gem_socket import validate_training_socket


def build_socket_lessons(policy, scenes, previous):
    """Offer each lesson at a peaceful contact on its predecessor's report scene.

    Args:
        policy: Authored loadouts, branches and lesson payouts.
        scenes: Mounted scenes keyed by their numeric classes.
        previous: Active ordinary missions keyed by their IDs.

    Returns:
        Socket lesson profiles with active predecessors and public contacts.

    Raises:
        ValueError: No suitable actor is mounted for a lesson with an active predecessor.
    """
    training = TrainingSocket.model_validate(policy["training_socket"])
    access = {"min_level": training.min_level, "professions": sorted(map(int, training.loadouts))}
    result = []
    for row in policy["lessons"]:
        lesson = dict(row)
        instructor = lesson.pop("contact_server_id", None)
        parent = previous.get(lesson["prerequisite_id"])
        if parent is None:
            continue
        contact = parent.turn_in_npc
        scene = scenes.get(contact.scene_class) if contact is not None else None
        if scene is None:
            raise ValueError(f"Socket lesson {lesson['mission_id']} needs an active report scene")
        actor = next(
            (
                npc
                for npc in scene.npcs
                if npc.force in (0, 1)
                and (
                    npc.server_id == instructor
                    if instructor is not None
                    else npc.data_id == contact.data_id and scene.reaches_objective(npc.position, contact.area)
                )
            ),
            None,
        )
        if actor is None:
            raise ValueError(f"Socket lesson {lesson['mission_id']} needs a peaceful report or workshop actor")
        npc = {"data_id": actor.data_id, "position": list(actor.position), "radius": contact.area.radius}
        result.append(
            lesson
            | {
                "scene_class": scene.class_id,
                "npc": npc,
                "turn_in_npc": npc,
                "access": access,
                "action": {
                    "item_operation": {
                        "kind": "socket",
                        "count": 1,
                        "issue_at_accept": True,
                        "scene_class": scene.class_id,
                    }
                },
            }
        )
    return result


@cache_catalog_reads()
def attach_socket_lessons(config, policy, output, bag_output):
    """Write the lesson world and selected catalog without modifying the inputs.

    Args:
        config: Launch layers, starting with the owner of the quests and backpack reference.
        policy: Authored lesson rows, starting reward, and profession loadouts.
        output: New world file beside the quest owner.
        bag_output: New catalog file beside the new world file.

    Returns:
        Loaded mission counts and lesson IDs withheld for missing predecessors.

    Raises:
        FileExistsError: An output exists already.
        ValueError: The inputs have conflicting ownership, rewards or equipment rules.
    """
    owner, *extras = config
    owners = ConfigFiles.load(config).owners
    if any(owners.get(("scenario", "profiles", key)) != owner for key in ("bag", "quest")):
        raise ValueError("The first config must own the complete quest list and backpack reference")
    if output.parent != owner.parent or bag_output.parent != owner.parent or output == bag_output:
        raise ValueError("Use distinct sibling outputs for the world and catalog")
    if output.exists():
        raise FileExistsError(output)
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    bag_path = owner.parent / profiles["bag"]
    bag = tomlkit.parse(bag_path.read_text(encoding="utf-8-sig"))
    training = TrainingSocket.model_validate(policy["training_socket"])
    if "training_socket" in bag or "gem_socket" in bag:
        raise ValueError("The existing catalog already declares a socket profile")
    bag["training_socket"] = policy["training_socket"]
    for loadout in training.loadouts.values():
        for item_id in (loadout.item_id, loadout.gem_id):
            bag["items"].setdefault(str(item_id), {"bound": True})
    profiles["bag"] = bag_output.name
    for mission in profiles["quest"]:
        if mission["mission_id"] == policy["starter_reward"]:
            rewards = {job: loadout.gem_id for job, loadout in training.loadouts.items()}
            if mission.get("profession_items", rewards) != rewards:
                raise ValueError("The starter reward already grants different profession items")
            mission["profession_items"] = rewards
            break
    deferred = []

    def build(scenes, previous):
        """Resolve ready rows and record each withheld lesson."""
        ready = build_socket_lessons(policy, scenes, previous)
        deferred.extend(sorted({row["mission_id"] for row in policy["lessons"]} - {row["mission_id"] for row in ready}))
        return ready

    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with staged_toml(owner, document) as staging:
            new_config = [staging.resolve(), *extras]
            _, _, options = load_profile(new_config)
            validate_training_socket(options["bag"])
            report = attach_quests(
                new_config, output, build, "Includes authored weapon-socket lessons.", with_previous=True
            )
        cleanup.pop_all()
    return report | {"deferred": deferred}


def main():
    """Compile the weapon-socket lessons using the selected launch layers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bag-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_socket_lessons(
        [path.resolve() for path in args.config], policy, args.output.resolve(), args.bag_output.resolve()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
