"""Compile explicitly assigned mission templates into a reviewable rules and reward draft."""

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from pwm.config.base import Model, Name, read_json_profile
from pwm.config.mission_rules import Rule
from pwm.config.quests import DistinctMissionIds
from pwm.config.starter_missions import fixed_reward
from pwm.game.global_missions import parse_mission


class Template(Model):
    """Complete authored rule fields and fixed reward values, without reference IDs."""

    rule: dict[str, Any]
    reward: dict[str, Any]


class Assignment(Model):
    """Explicit mission IDs sharing a template and optional top-level overrides."""

    template: Name
    mission_ids: Annotated[DistinctMissionIds, Field(min_length=1)]
    rule_overrides: dict[str, Any] = Field(default_factory=dict)
    reward_overrides: dict[str, Any] = Field(default_factory=dict)


class AuthoringPlan(Model):
    """Named authored templates and a nonempty explicit assignment list."""

    templates: Annotated[dict[Name, Template], Field(min_length=1)]
    assignments: Annotated[list[Assignment], Field(min_length=1)]


def report_references(report):
    """Index the report and collect ambiguous limits without deriving any objective values.

    Args:
        report: Decoded numeric reference report from inspect_missing_missions.

    Returns:
        Mission reference rows indexed by ID, and ambiguous limit IDs.

    Raises:
        ValueError: Report rows or the required reference summary are invalid.
    """
    if not isinstance(report, dict) or not isinstance(report.get("missions"), list):
        raise ValueError("Expected mission rows from inspect_missing_missions --references")
    summary = report.get("reference_summary")
    if not isinstance(summary, dict) or not isinstance(summary.get("ambiguous_limit_ids"), list):
        raise ValueError("Expected reference_summary.ambiguous_limit_ids from inspect_missing_missions --references")
    ambiguous = set()
    for entry in summary["ambiguous_limit_ids"]:
        if not isinstance(entry, dict) or type(entry.get("limit_id")) is not int or entry["limit_id"] <= 0:
            raise ValueError("Invalid ambiguous limit in reference_summary")
        ambiguous.add(entry["limit_id"])
    references, counts = {}, Counter()
    for row in report["missions"]:
        if not isinstance(row, dict) or type(row.get("mission_id")) is not int or row["mission_id"] <= 0:
            raise ValueError("Invalid mission ID in reference report")
        mission_id = row["mission_id"]
        if mission_id in references:
            raise ValueError(f"Duplicate mission ID {mission_id} in reference report")
        values = row.get("references")
        references[mission_id] = values
        if isinstance(values, dict) and type(limit := values.get("limit_id")) is int and limit > 0:
            counts[limit] += 1
    ambiguous.update(limit for limit, count in counts.items() if count > 1)
    return references, ambiguous


def bind_rule(fields, limit_id, logic_id):
    """Bind explicit references to authored rule fields and validate the resulting rule.

    Args:
        fields: Authored rule fields without numeric limit or logic references.
        limit_id: Positive limit reference.
        logic_id: Positive logic reference.

    Returns:
        Structurally validated rule document.

    Raises:
        ValueError: The authored fields override references or violate the rule schema.
    """
    if {"limit_id", "logic_id"}.intersection(fields):
        raise ValueError("Rule fields cannot supply limit_id or logic_id")
    rule = Rule.model_validate({"limit_id": limit_id, "logic_id": logic_id, **fields})
    return rule.model_dump(mode="json", exclude_unset=True)


def validate_reward(fields, bonus_id, mission_id):
    """Reuse the fixed-reward and mission reward validation with a synthetic scaffold.

    Args:
        fields: Explicit fixed reward fields.
        bonus_id: Positive bonus reference.
        mission_id: Mission ID for validation diagnostics.

    Returns:
        Validated fixed reward fields, without the temporary mission scaffold.

    Raises:
        ValueError: The fixed reward contains missing, unsupported or invalid values.
    """
    bonus = str(bonus_id)
    reward = fixed_reward({bonus: fields}, {"BonusID": bonus}, mission_id)
    parse_mission(
        {
            "scene_class": 1,
            "mission_id": mission_id,
            "npc": {"data_id": 1, "position": [0, 0, 0], "radius": 1},
            "action": {"complete_on_accept": True},
            **reward,
        },
        None,
    )
    return reward


def compile_plan(report, document):
    """Compile only explicitly assigned missions and reject ambiguous or conflicting inputs.

    Args:
        report: Decoded unverified numeric reference report.
        document: Decoded authoring plan with complete templates and explicit assignments.

    Returns:
        Reviewable rule and fixed reward documents, with assigned and remaining counts.

    Raises:
        ValueError: The plan, references, rules or fixed rewards are invalid.
    """
    references, ambiguous = report_references(report)
    plan = AuthoringPlan.model_validate(document)
    for name, template in plan.templates.items():
        try:
            bind_rule(template.rule, 1, 1)
            validate_reward(template.reward, 1, 1)
        except ValueError as error:
            raise ValueError(f"Template {name!r}: {error}") from error
    rules, rewards = {}, {}
    for assignment in plan.assignments:
        template = plan.templates.get(assignment.template)
        if template is None:
            raise ValueError(f"Unknown template {assignment.template!r}")
        for mission_id in assignment.mission_ids:
            if mission_id in rules:
                raise ValueError(f"Duplicate assignment for mission {mission_id}")
            if mission_id not in references:
                raise ValueError(f"Mission {mission_id} is absent from the reference report")
            values = references[mission_id]
            names = ("limit_id", "logic_id", "bonus_id")
            if not isinstance(values, dict) or not all(
                type(values.get(name)) is int and values[name] > 0 for name in names
            ):
                raise ValueError(f"Missing positive references for mission {mission_id}")
            limit_id, logic_id, bonus_id = (values[name] for name in names)
            if limit_id in ambiguous:
                raise ValueError(f"Ambiguous limit ID {limit_id} for mission {mission_id}")
            try:
                rule = bind_rule(template.rule | assignment.rule_overrides, limit_id, logic_id)
                reward = validate_reward(template.reward | assignment.reward_overrides, bonus_id, mission_id)
            except ValueError as error:
                raise ValueError(f"Mission {mission_id}: {error}") from error
            bonus = str(bonus_id)
            if bonus in rewards and rewards[bonus] != reward:
                raise ValueError(f"Conflicting fixed rewards for bonus ID {bonus}")
            rules[mission_id] = rule
            rewards[bonus] = reward
    return {
        "rules": list(rules.values()),
        "fixed_rewards": rewards,
        "assigned_mission_ids": list(rules),
        "unassigned_count": len(references) - len(rules),
    }


def main(argv=None):
    """Read the report and authored plan and print one complete draft as JSON.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="Local inspect_missing_missions --references JSON")
    parser.add_argument("--plan", type=Path, required=True, help="Local explicit templates and assignments JSON")
    args = parser.parse_args(argv)
    try:
        report = read_json_profile(args.report, encoding="utf-8-sig")
        plan = read_json_profile(args.plan, encoding="utf-8-sig")
        result = compile_plan(report, plan)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
