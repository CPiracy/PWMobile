"""Compile explicitly assigned mission templates into a reviewable rules and reward draft."""

import argparse
import json
from pathlib import Path
from typing import Annotated, Any

import tomlkit
from draft_mission_worklist import draft_worklist
from pydantic import Field
from tomlkit.items import KeyType, SingleKey

from pwm.config.base import Model, Name, read_json_profile, read_profile_document
from pwm.config.mission_rules import FallbackReward, Rule
from pwm.config.quests import DistinctMissionIds
from pwm.config.starter_missions import fixed_reward, mission_documents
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


def bind_rule(fields, limit_id, logic_id, fallback_reward=None, mission_id=None, bonus_id=None):
    """Bind explicit references to authored rule fields and validate the resulting rule.

    Args:
        fields: Authored rule fields without numeric references or selectors.
        limit_id: Positive limit reference.
        logic_id: Positive logic reference.
        fallback_reward: Compiler-provided authored reward for an explicitly null bonus reference.
        mission_id: Explicit assigned mission identity.
        bonus_id: Positive expected bonus reference, if present.

    Returns:
        Structurally validated rule document.

    Raises:
        ValueError: The authored fields override references or violate the rule schema.
    """
    if {"limit_id", "logic_id", "mission_id", "bonus_id", "fallback_reward"}.intersection(fields):
        raise ValueError("Rule fields cannot supply limit_id, logic_id, mission_id, bonus_id or fallback_reward")
    values = {"limit_id": limit_id, "logic_id": logic_id, **fields}
    if mission_id is not None:
        values["mission_id"] = mission_id
    if bonus_id is not None:
        values["bonus_id"] = bonus_id
    if fallback_reward is not None:
        values["fallback_reward"] = fallback_reward
    rule = Rule.model_validate(values)
    return rule.model_dump(mode="json", exclude_unset=True)


def validate_reward(fields, bonus_id, mission_id):
    """Reuse the fixed-reward and mission reward validation with a synthetic scaffold.

    Args:
        fields: Explicit fixed reward fields.
        bonus_id: Positive bonus reference or None for a template or inline reward.
        mission_id: Mission ID for validation diagnostics.

    Returns:
        Validated fixed reward fields, without the temporary mission scaffold.

    Raises:
        ValueError: The fixed reward contains missing, unsupported or invalid values.
    """
    if bonus_id is None:
        reward = FallbackReward.model_validate(fields).model_dump(mode="json", exclude_none=True, exclude_unset=True)
    else:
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


def collect_existing_rewards(documents):
    """Merge disjoint existing fixed reward documents by canonical positive bonus ID.

    Args:
        documents: Pairs of input source and decoded fixed reward object.

    Returns:
        Existing authored rewards indexed by canonical decimal bonus IDs.

    Raises:
        ValueError: A source, bonus ID or document is invalid or duplicated.
    """
    rewards, sources = {}, set()
    for source, entries in documents:
        identity = source.resolve() if isinstance(source, Path) else source
        if identity in sources:
            raise ValueError(f"Duplicate existing reward document {source}")
        sources.add(identity)
        if not isinstance(entries, dict):
            raise ValueError(f"Expected existing fixed rewards keyed by bonus ID in {source}")
        for bonus, reward in entries.items():
            if type(bonus) is not str or not bonus.isdecimal() or int(bonus) <= 0:
                raise ValueError(f"Invalid existing bonus ID {bonus!r} in {source}")
            canonical = str(int(bonus))
            if canonical in rewards:
                raise ValueError(f"Duplicate existing bonus ID {canonical} in {source}")
            rewards[canonical] = reward
    return rewards


def compile_plan(report, document, existing_rewards=None):
    """Compile explicit assignments and validate their reference and reward consistency.

    Args:
        report: Decoded unverified numeric reference report.
        document: Decoded authoring plan with complete templates and explicit assignments.
        existing_rewards: Optional decoded fixed rewards keyed by positive bonus IDs.

    Returns:
        Reviewable rule and fixed reward documents, with assigned and remaining counts.

    Raises:
        ValueError: The plan, references, rules or fixed rewards are invalid.
    """
    references = {entry["mission_id"]: entry for entry in draft_worklist(report)["entries"]}
    plan = AuthoringPlan.model_validate(document)
    existing = (
        collect_existing_rewards([("existing_rewards", existing_rewards)]) if existing_rewards is not None else {}
    )
    for name, template in plan.templates.items():
        try:
            bind_rule(template.rule, 1, 1)
            validate_reward(template.reward, None, 1)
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
            if values["reference_state"] == "invalid":
                raise ValueError(f"Invalid numeric reference for mission {mission_id}")
            limit_id, logic_id, bonus_id = (values[name] for name in ("limit_id", "logic_id", "bonus_id"))
            if limit_id is None or logic_id is None:
                raise ValueError(f"Missing positive references for mission {mission_id}")
            try:
                reward = validate_reward(template.reward | assignment.reward_overrides, bonus_id, mission_id)
                rule = bind_rule(
                    template.rule | assignment.rule_overrides,
                    limit_id,
                    logic_id,
                    fallback_reward=reward if bonus_id is None else None,
                    mission_id=mission_id,
                    bonus_id=bonus_id,
                )
            except ValueError as error:
                raise ValueError(f"Mission {mission_id}: {error}") from error
            if bonus_id is not None:
                bonus = str(bonus_id)
                if bonus in existing:
                    try:
                        previous = validate_reward(existing[bonus], bonus_id, mission_id)
                    except ValueError as error:
                        raise ValueError(f"Invalid existing fixed reward for bonus ID {bonus}: {error}") from error
                    if previous != reward:
                        raise ValueError(f"Conflicting existing fixed reward for bonus ID {bonus}")
                else:
                    if bonus in rewards and rewards[bonus] != reward:
                        raise ValueError(f"Conflicting fixed rewards for bonus ID {bonus}")
                    rewards[bonus] = reward
            rules[mission_id] = rule
    return {
        "rules": list(rules.values()),
        "fixed_rewards": rewards,
        "assigned_mission_ids": list(rules),
        "unassigned_count": len(references) - len(rules),
    }


def export_toml(directory, result):
    """Write new, comment-bearing mission documents for operator review.

    Args:
        directory: New output directory, which must not exist.
        result: Validated compiled draft with rules and fixed rewards.

    Raises:
        OSError: The output directory or documents cannot be created.
    """
    rules = tomlkit.document()
    rules.add(tomlkit.comment("Authored mission rules. Review and validate the draft before enabling."))
    rules.add(
        "rules",
        [
            Rule.model_validate(rule).model_dump(mode="json", exclude_unset=True, exclude_none=True)
            for rule in result["rules"]
        ],
    )
    documents = {"rules.toml": rules.as_string()}
    for key, name, section, description in (
        (
            "fixed_rewards",
            "rewards.toml",
            "rewards",
            "Authored fixed rewards. Existing matching rewards remain in their original files.",
        ),
        (
            "reserved_rewards",
            "reserve-rewards.toml",
            "rewards",
            "Pending bonus prices. Do not load with the reviewed overlay.",
        ),
        (
            "reserved_fallbacks",
            "reserve-fallback.toml",
            "by_mission",
            "Pending inline rewards by mission, without a bonus reference.",
        ),
    ):
        if key != "fixed_rewards" and not result.get(key):
            continue
        rewards = tomlkit.document()
        rewards.add(tomlkit.comment(description))
        entries = tomlkit.table()
        for identifier, reward in result[key].items():
            entries.add(SingleKey(identifier, KeyType.Basic), reward)
        rewards.add(section, entries)
        documents[name] = rewards.as_string()
    directory.mkdir()
    created = []
    try:
        for name, contents in documents.items():
            target = directory / name
            with target.open("x", encoding="utf-8") as stream:
                created.append(target)
                stream.write(contents)
    except OSError:
        for target in created:
            target.unlink()
        directory.rmdir()
        raise


def main(argv=None):
    """Read the authored plan and print a JSON draft, optionally exporting TOML.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="Local inspect_missing_missions --references JSON")
    parser.add_argument(
        "--plan", type=Path, required=True, help="Local explicit templates and assignments TOML or JSON"
    )
    parser.add_argument(
        "--existing-rewards",
        type=Path,
        action="append",
        help="Existing authored fixed rewards TOML or JSON (repeatable)",
    )
    parser.add_argument("--output-dir", type=Path, help="New directory for reviewable rules.toml and rewards.toml")
    args = parser.parse_args(argv)
    try:
        report = read_json_profile(args.report, encoding="utf-8-sig")
        plan = read_profile_document(args.plan)
        existing = (
            collect_existing_rewards(mission_documents(args.existing_rewards, section="rewards"))
            if args.existing_rewards
            else None
        )
        result = compile_plan(report, plan, existing_rewards=existing)
        if args.output_dir is not None:
            export_toml(args.output_dir, result)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
