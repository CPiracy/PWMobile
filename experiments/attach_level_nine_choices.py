"""Connect the verified starter choices to the isolated level-nine career."""

import argparse
import json
from pathlib import Path

import tomlkit
from prepare_quest_level_nine import order_quests
from pwm.config.base import Model, read_profile_document
from pwm.config.profile_fields import Balance, Count, Id
from pwm.config.quests import ChoiceDeltas
from pydantic import Field


class Choice(Model):
    """One existing specialization, its completed refinement and two descendants."""

    mission: Id
    profession: Count
    refinement: Id
    left: Id
    right: Id


class Pack(Model):
    """Confirmed common admission, effects and single menu reward."""

    minimum_level: Id
    experience: Balance
    silver: Balance
    left_deltas: ChoiceDeltas
    right_deltas: ChoiceDeltas
    choices: list[Choice] = Field(min_length=1)


def attach_choices(profiles, pack):
    """Insert the choices and make their existing heirs mutually exclusive.

    Args:
        profiles: Inline profiles belonging to the isolated world.
        pack: Reviewed source links, numerical effects and earned admissions.

    Returns:
        Added quest IDs.

    Raises:
        ValueError: A choice already exists or its authored successors diverge.
    """
    quests = profiles["quest"]
    by_id = {row["mission_id"]: row for row in quests}
    for selected in pack.choices:
        if selected.mission in by_id or selected.left == selected.right:
            raise ValueError(f"Choice {selected.mission} requires a new ID and distinct successors")
        if "refine_gear" not in by_id[selected.refinement]["action"]:
            raise ValueError(f"Choice {selected.mission} must follow the actual weapon refinement")
        for successor in (selected.left, selected.right):
            child = by_id[successor]
            contact = child["turn_in_npc"]
            if (
                child["action"] != {"speak": True}
                or child["scene_class"] != by_id[selected.left]["scene_class"]
                or contact != by_id[selected.left]["turn_in_npc"]
            ):
                raise ValueError(f"Choice {selected.mission} requires two existing dialogues at one contact")
            child.pop("prerequisite_any_of", None)
            child.update(
                npc={"json_null": True}, prerequisite_id=selected.mission, choice_prerequisite=selected.mission
            )
        canonical = by_id[selected.left]
        quests.append(
            tomlkit.item(
                {
                    "mission_id": selected.mission,
                    "scene_class": canonical["scene_class"],
                    "npc": canonical["turn_in_npc"].unwrap(),
                    "prerequisite_id": selected.refinement,
                    "access": {"min_level": pack.minimum_level, "professions": [selected.profession]},
                    "action": {
                        "choose_branch": {
                            "left_mission_id": selected.left,
                            "right_mission_id": selected.right,
                            "left_deltas": pack.left_deltas,
                            "right_deltas": pack.right_deltas,
                        }
                    },
                    "experience": pack.experience,
                    "silver": pack.silver,
                }
            )
        )
    profiles["quest"] = order_quests(quests)
    return [selected.mission for selected in pack.choices]


def main(argv=None):
    """Write a separate sibling world using the same launch layers."""
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("world", "pack", "output"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.world.resolve().parent != args.output.resolve().parent or args.output.exists():
        parser.error("Use a new sibling output beside the isolated pilot")
    world = tomlkit.parse(args.world.read_text(encoding="utf-8-sig"))
    pack = Pack.model_validate(read_profile_document(args.pack))
    added = attach_choices(world["scenario"]["profiles"], pack)
    with args.output.open("x", encoding="utf-8") as output:
        output.write(tomlkit.dumps(world))
    print(json.dumps({"choices": added}))


if __name__ == "__main__":
    main()
