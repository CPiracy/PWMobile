"""Attach the solo route to a native next-day report behind three real fights."""

import argparse
import json
from pathlib import Path
from typing import Annotated

import tomlkit
from attach_quest_attuned import native_bonus
from attach_quest_defeats import (
    COMBAT_OWNER,
    append_scene_actors,
    build_clear_trials,
    build_encounters,
    staged_toml,
)
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_progression_levels import publish_profiles
from attach_quest_veteran_reports import selected_reward_catalog
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, read_mission_links
from pwm.config.profile_fields import Id, Point
from pwm.game.global_combat import parse_combat
from pwm.game.global_missions import parse_mission, parse_missions
from pydantic import Field


class FieldHunt(Model):
    """One public hunting ground with role-owned combat progress."""

    id: Id
    opponent: Id
    count: Id
    hp: Id
    anchor: Point


class MirrorTrial(Model):
    """One private adversary set using already mounted room rules."""

    id: Id
    opponents: Annotated[list[Id], Field(min_length=1)]
    hp: Id


class MirrorWait(Model):
    """Author solo substitute retaining the source fight series and next-day report."""

    briefing: Id
    source_pair: Id
    wait: Id
    minimum_level: Id
    source_class: Id
    contact: Id
    room: Id
    field_actor_base: Id
    trial_actor_base: Id
    field: FieldHunt
    trials: Annotated[list[MirrorTrial], Field(min_length=2, max_length=2)]


def add_mirror_wait(final, wait_id, minimum_level, awards):
    """Queue the calendar report only at the end of a real private challenge."""
    challenge = final["action"].get("copy_scene", {})
    if (
        not challenge.get("defeat_targets")
        or challenge.get("min_level") != minimum_level
        or final.get("auto_accept_next") is not None
    ):
        raise ValueError("The next-day report needs an independent final challenge")
    final["auto_accept_next"] = wait_id
    return {
        "scene_class": final["scene_class"],
        "npc": final["npc"],
        "mission_id": wait_id,
        "prerequisite_id": final["mission_id"],
        "action": {"next_world_reset": True},
        **awards,
    }


def source_rules(policy, root, apk, schema):
    """Verify the original pair, ordered activities, hidden parent, and next-day mode."""
    tables = {
        name: rows
        for name, (rows, _) in load_tables(apk, schema, ("MisBase", "MisBonus", "MisLimit", "NpcAttr")).items()
    }
    links = read_mission_links(root)
    ordered = [policy.source_pair, policy.field.id, *(trial.id for trial in policy.trials), policy.wait]
    kinds = [(12, 15), (12, 28), (12, 28), (12, 28), (5, 19)]
    for parent, key, kind in zip([policy.briefing, *ordered[:-1]], ordered, kinds, strict=True):
        base = tables["MisBase"][key]
        limit = tables["MisLimit"][base["m_LimitID"]]
        if (
            links[key][0]
            or links[key][2] != kind
            or (key != policy.wait and links[parent][1].get("NextMisID0") != key)
            or [value for value in limit["m_PreMisIDOr"] if value > 0] != [parent]
            or limit["m_LowLevel"] != policy.minimum_level
            or base["m_AutoAccept"] != int(key in ordered[2:])
        ):
            raise ValueError(f"Unsupported source activity order at {key}")
    model_ids = {policy.field.opponent, *(model for trial in policy.trials for model in trial.opponents)}
    for key in model_ids:
        row = tables["NpcAttr"][key]
        if not policy.minimum_level <= row["m_Level"] <= policy.minimum_level + 15 or row["m_ForceId"] not in (2, 3):
            raise ValueError(f"Unsupported authored opponent {key}")
    return {key: native_bonus(key, tables, award_experience=True) for key in ordered[1:]}


def plan_encounters(policy, scenes, prior, awards, professions):
    """Build the solo hunt, two role-owned trials and the calendar report."""
    if policy.briefing not in prior or policy.source_pair in prior:
        raise ValueError("This alternate hunt requires the existing briefing and an unmounted pair action")
    hunt = policy.field
    fields = {
        "slots_per_mission": hunt.count,
        "spawn_radius": 2.5,
        "spawn_spacing": 1,
        "actor_base": policy.field_actor_base,
        "opponent_hp": hunt.hp,
        "opponent_level": policy.minimum_level,
        "mission_count": 1,
        "encounters": [
            {
                "mission_id": hunt.id,
                "scene_class": policy.source_class,
                "contact": policy.contact,
                "prerequisite_id": policy.briefing,
                "count": hunt.count,
                "anchor": hunt.anchor,
                "opponent": hunt.opponent,
                **awards[hunt.id],
            }
        ],
    }
    rows, actors, targets, _ = build_encounters(fields, scenes, prior)
    room_policy = {
        "actor_base": policy.trial_actor_base,
        "slots_per_trial": max(len(trial.opponents) for trial in policy.trials),
        "arenas": [{"room": policy.room, "contact": policy.contact}],
        "mission_count": len(policy.trials),
        "trials": [
            {
                "id": trial.id,
                "room": policy.room,
                "predecessors": [parent],
                "opponents": trial.opponents,
                "opponent_hp": trial.hp,
                "min_level": policy.minimum_level,
                "professions": professions,
                "ordered": True,
                **awards[trial.id],
            }
            for parent, trial in zip([hunt.id, policy.trials[0].id], policy.trials, strict=True)
        ],
    }
    installed = prior | {hunt.id: parse_mission(rows[0], None)}
    trials, trial_actors, trial_targets = build_clear_trials(room_policy, scenes, installed)
    actors.update(trial_actors)
    targets.extend(trial_targets)
    rows.extend(trials)
    for row in rows:
        row["access"] = row.get("access", {}) | {"min_level": policy.minimum_level}
    rows.append(add_mirror_wait(rows[-1], policy.wait, policy.minimum_level, awards[policy.wait]))
    return rows, actors, targets


@cache_catalog_reads()
def attach(configs, policy, apk, schema, world_output, combat_output, bag_output):
    """Publish the new quests, their independent actor rules, and the original reward item."""
    owner = configs[0]
    combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
    if len({world_output, combat_output, bag_output}) != 3 or any(
        path.exists() or path in configs or path.parent != original.parent
        for path, original in ((world_output, owner), (combat_output, combat_owner))
    ):
        raise ValueError("Mirror output needs three distinct unused sibling profiles")
    launch, primary, options = load_profile(configs)
    prior = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    professions = sorted({key for key, _ in options["creation_models"]})
    awards = source_rules(policy, Path(launch["game_profession_cdn_root"]), apk, schema.read_text(encoding="utf-8-sig"))
    rows, actors, targets = plan_encounters(policy, scenes, prior, awards, professions)
    items = {item["item_id"] for row in rows for item in row.get("items", ())}
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
    with selected_reward_catalog(configs, bag_output, items) as (bag_world, *extras):
        world = tomlkit.parse(bag_world.read_text(encoding="utf-8-sig"))
        append_scene_actors(world, actors)
        world["scenario"]["profiles"]["quest"].extend(tomlkit.item(toml_values(rows)))
        with staged_toml(owner, world) as map_path, staged_toml(combat_owner, combat) as combat_path:
            _, new_primary, resolved = load_profile(
                [map_path, *(combat_path if path == combat_owner else path for path in extras)]
            )
            merged = parse_missions(resolved["quest"])
            if merged.keys() - prior.keys() != {row["mission_id"] for row in rows} or any(
                merged[key] != value for key, value in prior.items()
            ):
                raise ValueError("The new episode changed an existing mission")
            new_scenes = {scene.class_id: scene for scene in (new_primary, *resolved["extra_scenes"])}
            parse_combat(resolved["combat"], new_scenes, merged)
            publish_profiles(((map_path, world_output), (combat_path, combat_output)))
    return {"added": [row["mission_id"] for row in rows], "targets": len(targets), "reward_items": sorted(items)}


def main(argv=None):
    """Compose a verified solo challenge and next-day report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    for name in ("pack", "apk", "schema", "world-output", "combat-output", "bag-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        MirrorWait.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
        args.combat_output.resolve(),
        args.bag_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
