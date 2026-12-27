"""Prepare isolated quest routes to the level-nine cultivation reports."""

import argparse
import json
from pathlib import Path

import tomlkit
from pwm.config.base import Model, read_profile_document
from pwm.config.profile_fields import Balance, Count, Id
from pydantic import Field


class Progression(Model):
    """Public activities, original level requirement and first-rank award."""

    rank_value: Id
    city: Id
    scout: Id
    pickup: Id
    title: Id
    required_level: Id


class Route(Model):
    """One profession's genuine rank, refinement, examination and public report."""

    profession: Count
    rank_trial: Id
    refinement_report: Id
    delivery: Id
    survey: Id
    trial: Id
    guidance: Id
    rank_report: Id
    practice_nodes: list[Id] = Field(min_length=1)


class Reward(Model):
    """One-time experience and silver for an existing objective."""

    experience: Balance
    silver: Balance


class Rewards(Model):
    """Payouts shared by all three variations of the same campaign."""

    scout: Reward
    pickup: Reward
    survey: Reward
    trial: Reward


class Practice(Model):
    """The documented first-rank prices and effects in purchase order."""

    silver_cost: Id
    effects: list[dict[str, Id]] = Field(min_length=1)


class Pilot(Model):
    """The isolated progression rule and its limited reward changes."""

    progression: Progression
    routes: list[Route] = Field(min_length=1)
    rewards: Rewards
    practice: Practice


def order_quests(quests):
    """Place changed prerequisites before quests while retaining unrelated branch order."""
    rows = {row["mission_id"]: row for row in quests}
    ordered = {}
    visiting = set()

    def visit(key):
        """Visit dependencies available in this world before adding its quest."""
        if key is None or key in ordered or key not in rows:
            return
        if key in visiting:
            raise ValueError(f"Pilot admission creates a cycle at mission {key}")
        visiting.add(key)
        row = rows[key]
        access = row.get("access", {})
        direct = row.get("prerequisite_id")
        for predecessor in (
            *((direct,) if isinstance(direct, int) else ()),
            *row.get("prerequisite_any_of", []),
            row.get("legacy_predecessor_id"),
            row.get("legacy_admission", {}).get("prerequisite_id"),
            *access.get("all_of", []),
            *access.get("any_of", []),
        ):
            visit(predecessor)
        visiting.remove(key)
        ordered[key] = row

    for key in rows:
        visit(key)
    return list(ordered.values())


def apply_reward(quest, reward, city, access):
    """Update an existing city objective's payout and mandatory admission."""
    previous = quest.get("access", {})
    if (
        quest["scene_class"] != city
        or previous.keys() - {"professions"}
        or ("professions" in previous and previous["professions"] != access["professions"])
    ):
        raise ValueError(f"Mission {quest['mission_id']} has an unexpected existing admission")
    quest.update(reward.model_dump(), access=access)


def apply_route(quests, branch, all_routes, progression, rewards, source_trials):
    """Connect the existing profession-specific proof and configure its exact report."""
    if branch.rank_trial not in source_trials or branch.rank_report in quests:
        raise ValueError(f"Mission {branch.rank_report} must be a new report of the configured rank")
    refinement = quests[branch.refinement_report]
    if refinement.get("prerequisite_id") != branch.rank_trial:
        raise ValueError("The paid weapon lesson must follow the configured trial")
    delivery = quests[branch.delivery]
    survey, trial = quests[branch.survey], quests[branch.trial]
    if delivery["scene_class"] != progression.city or delivery.get("action") != {"speak": True}:
        raise ValueError("The delivery in the destination city must use its reporting contact")
    if (
        survey.get("prerequisite_id") != branch.delivery
        or trial.get("prerequisite_id") != branch.survey
        or "copy_scene" not in trial["action"]
    ):
        raise ValueError("The profession's approved survey and personal trial must follow the delivery")
    if refinement["scene_class"] != progression.city:
        delivery["npc"] = dict(refinement["turn_in_npc"], scene_class=refinement["scene_class"])
        delivery["prerequisite_id"] = branch.refinement_report
        delivery["public_transfer"] = True
    apply_reward(
        survey,
        rewards.survey,
        progression.city,
        {
            "professions": [branch.profession],
            "all_of": [progression.pickup, branch.refinement_report],
            "excluded": [route.survey for route in all_routes if route != branch],
        },
    )
    apply_reward(
        trial,
        rewards.trial,
        progression.city,
        {
            "professions": [branch.profession],
            "all_of": [branch.survey, branch.refinement_report],
            "excluded": [route.trial for route in all_routes if route != branch],
        },
    )
    guidance = quests[branch.guidance]
    if guidance["scene_class"] != progression.city:
        raise ValueError("The existing guidance must report in the trial's public city")
    contact = guidance.get("turn_in_npc", guidance["npc"])
    access = {
        "professions": [branch.profession],
        "min_level": progression.required_level,
        "all_of": [branch.trial, branch.refinement_report],
        "excluded": [route.guidance for route in all_routes if route != branch],
    }
    guidance.pop("turn_in_npc", None)
    guidance.update(
        npc=contact,
        action={"complete_on_accept": True},
        prerequisite_id=branch.trial,
        access=access,
    )
    return {
        "mission_id": branch.rank_report,
        "scene_class": progression.city,
        "npc": contact.unwrap(),
        "prerequisite_id": branch.guidance,
        "access": access,
        "action": {"reach_cultivation": progression.rank_value, "cultivation_trial_id": branch.rank_trial},
        "title_id": progression.title,
    }


def build_practice(routes, progression, practice, rewards):
    """Configure the documented purchase chain and require its earned campaign report."""
    cost = practice.silver_cost * len(practice.effects)
    if cost != sum(reward.silver for _, reward in rewards):
        raise ValueError("The four payouts must fund the documented practice purchases")
    nodes = []
    for route in routes:
        for index, (node, bonus) in enumerate(zip(route.practice_nodes, practice.effects, strict=True)):
            gate = {"prerequisite_id": route.practice_nodes[index - 1]} if index else {"mission_id": route.rank_report}
            nodes.append(
                {
                    "node_id": node,
                    "profession": route.profession,
                    "min_level": progression.required_level,
                    "silver_cost": practice.silver_cost,
                    "bonus": bonus,
                    **gate,
                }
            )
    return nodes


def build_world(profiles, policy):
    """Attach the branches and keep both early payouts unique per role."""
    progression = policy.progression
    routes = policy.routes
    professions = [route.profession for route in routes]
    lessons = [route.refinement_report for route in routes]
    quests = profiles["quest"]
    for parent, quest in zip(quests, quests[1:], strict=False):
        if not {"prerequisite_id", "prerequisite_any_of"} & quest.keys():
            quest["prerequisite_id"] = parent["mission_id"]
    by_id = {row["mission_id"]: row for row in quests}
    (rank,) = (rank for rank in profiles["cultivation"]["ranks"] if rank["level"] == progression.rank_value)
    early = {"professions": professions, "any_of": lessons}
    apply_reward(by_id[progression.scout], policy.rewards.scout, progression.city, early)
    apply_reward(
        by_id[progression.pickup], policy.rewards.pickup, progression.city, early | {"all_of": [progression.scout]}
    )
    reports = [
        apply_route(by_id, route, policy.routes, progression, policy.rewards, rank["trial_missions"])
        for route in routes
    ]
    quests.extend(tomlkit.item(report) for report in reports)
    profiles["quest"] = order_quests(quests)
    profiles["practice"] = build_practice(routes, progression, policy.practice, policy.rewards)
    return [report["mission_id"] for report in reports]


def build_combat(source, template, level):
    """Keep the original combat profile and adopt only the checked XP progression."""
    profiles = source["scenario"]["profiles"]
    old = profiles["progression"]["automatic"]
    new = template["scenario"]["profiles"]["progression"]["automatic"]
    if (
        new["max_auto_level"] != level
        or new["server_level"] != level
        or any(new["levels"].get(key) != row for key, row in old["levels"].items())
    ):
        raise ValueError("The checked progression must preserve all original career steps")
    profiles["progression"] = {"automatic": new}


def main(argv=None):
    """Write two local sibling profiles with no legacy save or live world changes."""
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("world", "combat", "level-template", "policy", "output", "combat-output"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    args = parser.parse_args(argv)
    for source, output in ((args.world, args.output), (args.combat, args.combat_output)):
        if source.resolve().parent != output.resolve().parent or output.exists():
            parser.error("Use a new sibling output for each input profile")
    world = tomlkit.parse(args.world.read_text(encoding="utf-8-sig"))
    combat = tomlkit.parse(args.combat.read_text(encoding="utf-8-sig"))
    policy = Pilot.model_validate(read_profile_document(args.policy))
    reports = build_world(world["scenario"]["profiles"], policy)
    profiles = combat["scenario"]["profiles"]
    if isinstance(profiles["progression"], str):
        profiles["progression"] = read_profile_document(args.combat.parent / profiles["progression"])
    build_combat(combat, read_profile_document(args.level_template), policy.progression.required_level)
    created = []
    try:
        for path, data in ((args.output, world), (args.combat_output, combat)):
            with path.open("x", encoding="utf-8") as output:
                created.append(path)
                output.write(tomlkit.dumps(data))
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    print(json.dumps({"rank_reports": reports, "max_level": policy.progression.required_level}))


if __name__ == "__main__":
    main()
