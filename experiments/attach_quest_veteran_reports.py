"""Attach the ordinary veteran level series with a mounted author contact."""

import argparse
import json
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import route_to
from attach_quest_attuned import RelocatedContact, contact, native_bonus
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import attach_quests
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows, read_mission_contacts, read_mission_links
from pwm.config.mission_levels import LEVEL_PATTERNS, parse_level_threshold, read_level_text
from pwm.config.profile_fields import Distance, Id
from pwm.config.scenario import resolve_scenario
from pwm.game.global_game import progression_rules
from pwm.game.global_missions import MissionArea
from pydantic import Field


class LevelStep(Model):
    """A fixed ordinary level and its reviewed public or personal admission."""

    mission_id: Id
    level: Id
    automatic: bool = False


class LevelSeries(Model):
    """An ordinary level sequence after an installed dialogue."""

    parent: Id
    scene_class: Id
    contact: RelocatedContact
    radius: Distance
    steps: Annotated[list[LevelStep], Field(min_length=1)]


def build_series(plan, npc, floors, rewards):
    """Build the manual objectives and chain the native personal tail."""
    rows = []
    parent = plan.parent
    for step in plan.steps:
        key = step.mission_id
        if step.automatic:
            rows[-1]["auto_accept_next"] = key
            admission = {"personal_level_report": True}
        else:
            admission = {"access": {"min_level": floors[key]}} if floors[key] > 1 else {}
        rows.append(
            {
                "mission_id": key,
                "scene_class": plan.scene_class,
                "npc": None if step.automatic else npc,
                "prerequisite_id": parent,
                "action": {"reach_level": step.level},
                **admission,
                **rewards[key],
            }
        )
        parent = key
    return rows


def verify_series(plan, root, tables):
    """Check all ordinary thresholds, stage links, and contact-free source records."""
    selected = {step.mission_id for step in plan.steps}
    if len(selected) != len(plan.steps) or plan.steps[0].automatic:
        raise ValueError("The veteran series needs distinct objectives and a manual introduction")
    links = read_mission_links(root)
    contacts = read_mission_contacts(root, selected)
    base = localized_rows(
        root, "MisBase", selected, ("AutoAccept", "AutoAcceptTrigerType", "AutoComit"), canonical_integers=True
    )
    targets = {locale: read_level_text(root, locale, selected) for locale in LEVEL_PATTERNS}
    floors, rewards = {}, {}
    parent, prior_level = plan.parent, 1
    for step in plan.steps:
        key = step.mission_id
        record = tables["MisBase"][key]
        limit = tables["MisLimit"][record["m_LimitID"]]
        goal = tables["MisLevelUp"][record["m_LogicID"][0]]
        floor = limit["m_LowLevel"]
        row = base[key]
        native_mode = tuple(row[name] for name in ("AutoAccept", "AutoAcceptTrigerType", "AutoComit"))
        expected_mode = (
            ("1", "3", "0") if step.automatic else (("1", "1", "0") if parent == plan.parent else ("0", "1", "0"))
        )
        if (
            links[key][0]
            or links[key][2] != (2, 8)
            or links[parent][1].get("NextMisID0") != key
            or {value for value in limit["m_PreMisIDOr"] if value > 0} != {parent}
            or any(value > 0 for name in ("m_PreMisIDAnd", "m_PreMisIDNot") for value in limit[name])
            or goal["m_MisTraceType"] != 1
            or not prior_level < step.level
            or not 1 <= floor <= (prior_level if step.automatic else step.level)
            or native_mode != expected_mode
            or any(value != ("0" if "Fly" in name else "-1") for name, value in contacts[key].items())
            or any(parse_level_threshold(locale, text[key]) != (0, step.level) for locale, text in targets.items())
        ):
            raise ValueError(f"Veteran report {key} has changed or needs another objective")
        floors[key] = floor
        rewards[key] = native_bonus(key, tables, award_experience=True)
        prior_level, parent = step.level, key
    return floors, rewards


@contextmanager
def selected_reward_catalog(configs, bag_output, items):
    """Stage a world over an additional bag selection and roll back on failure."""
    owner = configs[0]
    if bag_output.parent != owner.parent or bag_output in configs:
        raise ValueError("The new backpack must be beside the world")
    if ConfigFiles.load(configs).owners.get(("scenario", "profiles", "bag")) != owner:
        raise ValueError("The first world must own the backpack selection")
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = world["scenario"]["profiles"]
    bag_path = owner.parent / profiles["bag"]
    bag = tomlkit.parse(bag_path.read_text(encoding="utf-8-sig"))
    for key in sorted(items):
        bag["items"].setdefault(str(key), {"bound": True})
    profiles["bag"] = bag_output.name
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as output:
            cleanup.callback(bag_output.unlink)
            output.write(tomlkit.dumps(bag))
        with staged_toml(owner, world) as stage:
            yield [stage.resolve(), *configs[1:]]
        cleanup.pop_all()


@cache_catalog_reads()
def attach(configs, plan, apk, schema, output, bag_output):
    """Add the whole sequence while preserving all effective previous quest rules."""
    launch = resolve_scenario(ConfigFiles.load(configs))
    automatic, _ = progression_rules(launch.get("game_progression"))
    if automatic is None or automatic.max_auto_level < max(step.level for step in plan.steps):
        raise ValueError("The active ordinary curve cannot reach the end of the veteran series")
    root = Path(launch["game_profession_cdn_root"])
    tables = {
        key: values
        for key, (values, _) in load_tables(
            apk, schema.read_text(encoding="utf-8-sig"), ("MisBase", "MisBonus", "MisLimit", "MisLevelUp")
        ).items()
    }
    floors, rewards = verify_series(plan, root, tables)

    def build(scenes, previous):
        """Bind the existing public contact without moving any actors."""
        scene = scenes[plan.scene_class]
        guide = plan.contact
        actors = [
            actor
            for actor in scene.npcs
            if actor.server_id == guide.server_id
            and actor.data_id == guide.data_id
            and actor.force in (0, 1)
            and MissionArea(tuple(guide.position), plan.radius).contains(actor.position)
        ]
        if plan.parent not in previous or len(actors) != 1:
            raise ValueError("The veteran series needs its installed parent and public contact")
        (actor,) = actors
        route_to(scene, scene.spawn, MissionArea(actor.position, plan.radius), dry_only=True)
        return build_series(plan, contact(actor, plan.radius), floors, rewards)

    items = {entry["item_id"] for reward in rewards.values() for entry in reward.get("items", ())}
    with selected_reward_catalog(configs, bag_output, items) as staged:
        result = attach_quests(
            staged, output, build, "Includes the authored veteran level reports through level 120.", with_previous=True
        )
    return result | {"reward_items": sorted(items)}


def main(argv=None):
    """Write a new world with the vetted ordinary level series."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World first, then launch support")
    for name in ("pack", "apk", "schema", "world-output", "bag-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        LevelSeries.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
        args.bag_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
