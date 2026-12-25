"""Prepare an isolated quest route to the first level-nine cultivation report."""

import argparse
import json
from pathlib import Path

import tomlkit
from pwm.config.base import Model, read_profile_document
from pwm.config.profile_fields import Balance, Id


class ProgressionRoute(Model):
    """Public report and its existing trial, equipment lesson and precursor."""

    profession: int
    rank_trial: Id
    refinement_report: Id
    rank_value: Id
    city: Id
    starter_guidance: Id
    guidance_prerequisite: Id
    rank_report: Id
    title: Id
    excluded_guidance: list[Id]
    required_level: Id


class Reward(Model):
    """One-time payout and the preceding public work required to earn it."""

    mission: Id
    experience: Balance
    silver: Balance
    requires: list[Id]


class Pilot(Model):
    """The isolated progression rule and its limited reward changes."""

    progression: ProgressionRoute
    rewards: list[Reward]


def order_quests(quests):
    """Keep earlier prerequisites before quests moved by the pilot's new admission.

    Dependencies satisfied by earlier launch layers stay in those layers.
    Visiting rows in their original order preserves unrelated branches.
    """
    rows = {row["mission_id"]: row for row in quests}
    ordered = {}
    visiting = set()

    def visit(key):
        """Visit dependencies available in this world before adding its quest."""
        if key in ordered or key not in rows:
            return
        if key in visiting:
            raise ValueError(f"Pilot admission creates a cycle at mission {key}")
        visiting.add(key)
        row = rows[key]
        access = row.get("access", {})
        direct = row.get("prerequisite_id")
        parent = (direct,) if isinstance(direct, int) else ()
        for predecessor in (
            *parent,
            *row.get("prerequisite_any_of", []),
            *access.get("all_of", []),
            *access.get("any_of", []),
        ):
            visit(predecessor)
        visiting.remove(key)
        ordered[key] = row

    for key in rows:
        visit(key)
    return list(ordered.values())


def build_world(profiles, policy, practice):
    """Attach the public report and guard the changed payouts with earned tasks.

    Args:
        profiles: Scenario profiles from the isolated input world.
        policy: Reviewed reward and admission policy.
        practice: Verified paid training nodes for the selected profession.

    Returns:
        Number of authored payouts and the ID of the new report.
    """
    route = policy.progression
    quests = profiles["quest"]
    for parent, quest in zip(quests, quests[1:], strict=False):
        if not {"prerequisite_id", "prerequisite_any_of"} & quest.keys():
            quest["prerequisite_id"] = parent["mission_id"]
    by_id = {row["mission_id"]: row for row in quests}
    if route.rank_report in by_id:
        raise ValueError(f"Mission {route.rank_report} already exists in the world")
    (rank,) = (rank for rank in profiles["cultivation"]["ranks"] if rank["level"] == route.rank_value)
    if route.rank_trial not in rank["trial_missions"]:
        raise ValueError("The chosen personal trial does not earn this rank")
    if by_id[route.refinement_report].get("prerequisite_id") != route.rank_trial:
        raise ValueError("The paid weapon lesson must follow the configured trial")
    if len({reward.mission for reward in policy.rewards}) != len(policy.rewards):
        raise ValueError("Each quest can receive only one pilot payout")
    for reward in policy.rewards:
        quest = by_id[reward.mission]
        access = dict(quest.get("access", {}))
        if quest["scene_class"] != route.city or access.keys() - {"professions"}:
            raise ValueError(f"Mission {reward.mission} has an unexpected existing admission")
        if access.get("professions", [route.profession]) != [route.profession]:
            raise ValueError(f"Mission {reward.mission} does not match the selected profession")
        quest["access"] = {"professions": [route.profession], "all_of": reward.requires}
        quest["experience"] = reward.experience
        quest["silver"] = reward.silver
    guidance = by_id[route.starter_guidance]
    if guidance["scene_class"] != route.city or guidance.get("action") != {"complete_on_accept": True}:
        raise ValueError("The existing starter guidance has an unexpected objective")
    contact = guidance["npc"]
    access = {
        "professions": [route.profession],
        "min_level": route.required_level,
        "all_of": [route.guidance_prerequisite],
        "excluded": route.excluded_guidance,
    }
    guidance["prerequisite_id"] = route.guidance_prerequisite
    guidance["access"] = access
    quests.append(
        tomlkit.item(
            {
                "mission_id": route.rank_report,
                "scene_class": route.city,
                "npc": contact.unwrap(),
                "prerequisite_id": route.starter_guidance,
                "access": access,
                "action": {"reach_cultivation": route.rank_value, "cultivation_trial_id": route.rank_trial},
                "title_id": route.title,
            }
        )
    )
    roots = [node for node in practice if node.get("mission_id") == route.starter_guidance]
    if len(roots) != 1 or any(
        node["profession"] != route.profession or node["min_level"] != route.required_level for node in practice
    ):
        raise ValueError("The practice source must contain only the selected faction's paid opening nodes")
    if sum(node["silver_cost"] for node in practice) != sum(reward.silver for reward in policy.rewards):
        raise ValueError("The role must be able to fund the original practice prices through the new payouts")
    roots[0]["mission_id"] = route.rank_report
    profiles["quest"] = order_quests(quests)
    profiles["practice"] = practice
    return len(policy.rewards), route.rank_report


def build_combat(source, template, level):
    """Keep the original combat profile and adopt only the checked XP progression.

    Args:
        source: Isolated combat profile with the original progression resolved.
        template: Validated automatic progression source.
        level: Expected ordinary level ceiling.

    Raises:
        ValueError: The curve omits or changes an existing level transition.
    """
    profiles = source["scenario"]["profiles"]
    old = profiles["progression"]
    new = template["scenario"]["profiles"]["progression"]["automatic"]
    if isinstance(old, str):
        raise ValueError("Load the original automatic progression before composing the pilot")
    old = old["automatic"]
    if (
        new["max_auto_level"] != level
        or new["server_level"] != level
        or any(new["levels"].get(key) != row for key, row in old["levels"].items())
    ):
        raise ValueError("The checked progression must preserve all original career steps")
    profiles["progression"] = {"automatic": new}


def main(argv=None):
    """Write two local sibling profiles with no legacy save or live world changes.

    Args:
        argv: Optional local command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("world", "combat", "level-template", "practice", "policy", "output", "combat-output"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    args = parser.parse_args(argv)
    for source, output in ((args.world, args.output), (args.combat, args.combat_output)):
        if source.resolve().parent != output.resolve().parent or output.exists():
            parser.error("Use a new sibling output for each input profile")
    world = tomlkit.parse(args.world.read_text(encoding="utf-8-sig"))
    combat = tomlkit.parse(args.combat.read_text(encoding="utf-8-sig"))
    policy = Pilot.model_validate(read_profile_document(args.policy))
    count, mission = build_world(world["scenario"]["profiles"], policy, read_profile_document(args.practice))
    profiles = combat["scenario"]["profiles"]
    if isinstance(profiles["progression"], str):
        profiles["progression"] = read_profile_document(args.combat.parent / profiles["progression"])
    build_combat(combat, read_profile_document(args.level_template), policy.progression.required_level)
    with args.output.open("x", encoding="utf-8") as world_output:
        with args.combat_output.open("x", encoding="utf-8") as combat_output:
            world_output.write(tomlkit.dumps(world))
            combat_output.write(tomlkit.dumps(combat))
    print(
        json.dumps({"rank_report": mission, "changed_rewards": count, "max_level": policy.progression.required_level})
    )


if __name__ == "__main__":
    main()
