"""Connect verified starter choices to the level-nine career."""

import argparse
import json
from copy import deepcopy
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


class Route(Model):
    """One tested race campaign and its original pilot profession."""

    refinement: Id
    delivery: Id
    survey: Id
    trial: Id
    pilot_profession: Count


class Career(Model):
    """Shared city activities and one route per required weapon lesson."""

    scout: Id
    pickup: Id
    routes: list[Route] = Field(min_length=1)


class Pack(Model):
    """Confirmed common admission, effects and single menu reward."""

    minimum_level: Id
    experience: Balance
    silver: Balance
    left_deltas: ChoiceDeltas
    right_deltas: ChoiceDeltas
    choices: list[Choice] = Field(min_length=1)
    preserve_legacy_heirs: bool = False
    career: Career | None = None


def widen_career(by_id, career, choices):
    """Extend the checked campaign's admissions to the new professions in each race.

    Args:
        by_id: Mutable quest rows indexed by mission ID.
        career: Existing delivery, survey, and trial routes and their shared activities.
        choices: New choices identifying which professions require each weapon lesson.

    Raises:
        ValueError: A route, shared activity, or its existing gate differs from the pilot.
    """
    lessons = {choice.refinement for choice in choices}
    routes = {route.refinement: route for route in career.routes}
    if lessons != routes.keys() or len(routes) != len(career.routes):
        raise ValueError("Each refinement needs exactly one level-nine route")

    route_ids = [career.scout, career.pickup]
    for route in routes.values():
        route_ids.extend((route.refinement, route.delivery, route.survey, route.trial))
    if len(set(route_ids)) != len(route_ids) or not set(route_ids) <= by_id.keys():
        raise ValueError("The career requires distinct existing activities and refinements")

    scout, pickup = by_id[career.scout], by_id[career.pickup]
    city = scout["scene_class"]
    if (
        pickup["scene_class"] != city
        or "position" not in scout["action"]
        or pickup["action"].get("item_operation", {}).get("kind") != "pickup"
        or pickup["access"].get("all_of") != [career.scout]
        or any(set(row["access"]["any_of"]) != lessons for row in (scout, pickup))
    ):
        raise ValueError("The career requires a shared scout and pickup after the weapon lesson")
    original_professions = {route.pilot_profession for route in routes.values()}
    new_professions = {choice.profession for choice in choices}
    for row in (scout, pickup):
        if set(row["access"]["professions"]) != original_professions or not row["experience"]:
            raise ValueError("The shared activities must retain the complete pilot group and a positive reward")
        row["access"]["professions"] = sorted(original_professions | new_professions)

    for lesson, route in routes.items():
        delivery, survey, trial = (by_id[key] for key in (route.delivery, route.survey, route.trial))
        if (
            any(row["scene_class"] != city for row in (delivery, survey, trial))
            or delivery["action"] != {"speak": True}
            or (
                by_id[lesson]["scene_class"] != city
                and (delivery.get("prerequisite_id") != lesson or not delivery.get("public_transfer"))
            )
            or survey.get("prerequisite_id") != route.delivery
            or trial.get("prerequisite_id") != route.survey
            or not survey["action"].get("requires_interaction")
            or not trial["action"].get("copy_scene", {}).get("defeat_targets")
        ):
            raise ValueError(f"Refinement {lesson} must lead to the verified city delivery, survey and fight")
        original = [route.pilot_profession]
        professions = sorted(set(original) | {choice.profession for choice in choices if choice.refinement == lesson})
        for row, predecessor in ((survey, career.pickup), (trial, route.survey)):
            access = row["access"]
            if (
                access["professions"] != original
                or set(access["all_of"]) != {lesson, predecessor}
                or not row["experience"]
            ):
                raise ValueError(f"Career activity {row['mission_id']} requires the existing pilot admission")
            access["professions"] = professions
        copy = trial["action"]["copy_scene"]
        if copy["professions"] != original:
            raise ValueError(f"Trial {route.trial} must admit the original pilot profession")
        copy["professions"] = professions


def attach_choices(profiles, pack):
    """Insert the choices, preserving legacy dialogues if the pack enables their alternate entry.

    Args:
        profiles: Inline profiles belonging to the isolated world.
        pack: Reviewed source links, numerical effects and earned admissions.

    Returns:
        Added quest IDs.

    Raises:
        ValueError: An ID conflicts, a contact diverges, or the pilot career is missing.
    """
    quests = deepcopy(list(profiles["quest"]))
    by_id = {row["mission_id"]: row for row in quests}
    added = [choice.mission for choice in pack.choices]
    heirs = [key for choice in pack.choices for key in (choice.left, choice.right)]
    professions = {choice.profession for choice in pack.choices}
    lessons = {choice.refinement for choice in pack.choices}
    if (
        len(set(added)) != len(added)
        or set(added) & by_id.keys()
        or len(set(heirs)) != len(heirs)
        or len(professions) != len(added)
        or not (set(heirs) | lessons) <= by_id.keys()
    ):
        raise ValueError("Choices require distinct new quests and professions, and existing lessons and heirs")
    if pack.career is not None:
        widen_career(by_id, pack.career, pack.choices)

    for selected in pack.choices:
        if "refine_gear" not in by_id[selected.refinement]["action"]:
            raise ValueError(f"Choice {selected.mission} must follow the actual weapon refinement")
        canonical = by_id[selected.left]
        for successor in (selected.left, selected.right):
            child = by_id[successor]
            if (
                child["action"] != {"speak": True}
                or {"choice_prerequisite", "choice_alternative"} & child.keys()
                or child["scene_class"] != canonical["scene_class"]
                or child["turn_in_npc"] != canonical["turn_in_npc"]
                or not child["turn_in_npc"].get("data_id")
            ):
                raise ValueError(f"Choice {selected.mission} requires two existing dialogues at one contact")
            if pack.preserve_legacy_heirs:
                child.update(choice_prerequisite=selected.mission, choice_alternative=True)
            else:
                child.pop("prerequisite_any_of", None)
                child.update(
                    npc={"json_null": True}, prerequisite_id=selected.mission, choice_prerequisite=selected.mission
                )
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
    return added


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
