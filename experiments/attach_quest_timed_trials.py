"""Attach local timed preparations and repeat their family's private trial."""

import argparse
import itertools
import json
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_choice_outcomes import author_area_report, validate_area_sources
from attach_quest_defeats import append_scene_actors, build_clear_trials, staged_toml
from attach_quest_dialogues import load_profile
from prepare_quest_level_nine import order_quests
from pwm.config.base import read_profile_document
from pwm.config.mission_catalog import (
    localized_rows,
    progress_counts,
    read_mission_links,
)
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions


def area_preparations(root, policy, graph):
    """Confirm each timed step, the sequence and the source count of one victory."""
    routes = policy["routes"]
    counts = progress_counts(root, {row["second_trial"] for row in routes})
    preparations = []
    for row in routes:
        family = [row[field] for field in ("first_trial", "report", "action", "second_trial", "next_report")]
        if (
            any(step not in graph[parent][1].values() for parent, step in itertools.pairwise(family))
            or graph[row["second_trial"]][2][1] != 7
            or counts.get(row["second_trial"]) != [1]
        ):
            raise ValueError(f"Trial sequence {family} does not match the mounted activities")
        preparations.append(
            {
                "id": row["action"],
                "after": row["report"],
                "source_after": row["report"],
                "source_scene": row["source_scene"],
                "minimum_level": policy["minimum_level"],
                "areas": [{"position": row["point"], "radius": row["radius"], "seconds": row["seconds"]}],
                "experience": row["action_experience"],
                "silver": row["action_silver"],
            }
        )
    validate_area_sources(root, preparations, graph)
    return preparations


def build_timed_trials(root, policy, scenes, previous):
    """Use reachable stations and the existing encounter models for authored rematches."""
    graph = read_mission_links(root)
    preparations = area_preparations(root, policy, graph)
    jobs = sorted({job for scene in scenes.values() for job in scene.start_professions})
    reports, trials, models = [], [], set()
    with cache_route_searches():
        for row, event in zip(policy["routes"], preparations, strict=True):
            anchor = previous[row["report"]].turn_in_npc
            scene = scenes[anchor.scene_class]
            contact = {"position": list(anchor.area.position), "data_id": anchor.data_id, "radius": anchor.area.radius}
            point = MissionArea(tuple(row["point"]), row["radius"])
            walk = route_to(scene, anchor.area.position, point, dry_only=True, require_step=True)
            route_to(scene, walk[-1], anchor.area, dry_only=True)
            reports.append(author_area_report(event, contact, scene.class_id))
            first = previous[row["first_trial"]].copy_scene
            (opponent,) = first.defeat_targets
            model = next(actor.data_id for actor in scenes[first.scene_class].npcs if actor.server_id == opponent)
            models.add(model)
            trials.append(
                {
                    "id": row["second_trial"],
                    "room": policy["room"],
                    "opponents": [model],
                    "opponent_hp": row["hp"],
                    "predecessors": [row["action"]],
                    "professions": jobs,
                    "min_level": policy["minimum_level"],
                    "experience": row["battle_experience"],
                    "silver": row["battle_silver"],
                }
            )
    facts = localized_rows(root, "NpcAttr", models, ("ForceId", "CombatNPC"), integers=True)
    if any(int(row["ForceId"]) < 2 or int(row["CombatNPC"]) != 1 for row in facts.values()):
        raise ValueError("A rematch needs a mounted hostile model")
    staged = previous | {row["mission_id"]: parse_mission(row, None) for row in reports}
    battles, actors, targets = build_clear_trials(
        {
            "trials": trials,
            "arenas": [{"room": policy["room"], "contact": policy["contact"]}],
            "mission_count": len(trials),
            "actor_base": policy["actor_base"],
            "slots_per_trial": policy["slots_per_trial"],
        },
        scenes,
        staged,
    )
    for row in battles:
        row["access"]["min_level"] = policy["minimum_level"]
    return [*reports, *battles], actors, targets


def add_existing_routes(quests, prepared):
    """Add the native path through the new battle to the installed letters."""
    quests = {row["mission_id"]: row for row in quests}
    for row in prepared:
        for name, trial in (("report", "first_trial"), ("next_report", "second_trial")):
            profile = quests[row[name]]
            direct = profile.pop("prerequisite_id", None)
            previous = set(profile.get("prerequisite_any_of", []))
            if isinstance(direct, int):
                previous.add(direct)
            if not previous or not profile["action"].get("speak"):
                raise ValueError(f"Report {row[name]} has no installed route to retain")
            profile["prerequisite_any_of"] = sorted({row[trial], *previous})


def attach_timed_trials(config, policy, output, combat_output):
    """Validate both runtime layers before publishing any result."""
    world, combat, *support = config
    settings, start, options = load_profile(config)
    if options["progression"]["automatic"]["max_auto_level"] < policy["minimum_level"]:
        raise ValueError("The timed trials require a reachable ordinary level")
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    previous = parse_missions(options["quest"])
    rows, actors, targets = build_timed_trials(settings["game_profession_cdn_root"], policy, scenes, previous)
    document = tomlkit.parse(world.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    combat_doc = tomlkit.parse(combat.read_text(encoding="utf-8-sig"))
    add_existing_routes(profiles["quest"], policy["routes"])
    profiles["quest"] = order_quests([*profiles["quest"], *map(tomlkit.item, rows)])
    append_scene_actors(document, actors)
    combat_doc["scenario"]["profiles"]["combat"]["targets"].extend(tomlkit.item(targets))
    if output.parent != world.parent or combat_output.parent != combat.parent or output == combat_output:
        raise ValueError("Write new siblings for the mounted map and combat profiles")
    with staged_toml(world, document) as stage, staged_toml(combat, combat_doc) as battle:
        _, _, adjusted = load_profile([stage, battle, *support])
        packed = parse_missions(adjusted["quest"])
        if packed.keys() != previous.keys() | {row["mission_id"] for row in rows}:
            raise ValueError("The timed trial changed an existing mission inventory")
        created = []
        try:
            for path, source in ((output, stage), (combat_output, battle)):
                with path.open("xb") as share:
                    created.append(path)
                    share.write(source.read_bytes())
        except OSError:
            for path in created:
                path.unlink()
            raise
    return {"added": [row["mission_id"] for row in rows], "ordinary_rules": len(packed)}


def main():
    """Compile the two timed trial families from the mounted source and author plan."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World, combat, then support files")
    for option in ("pack", "output", "combat-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    report = attach_timed_trials(
        [path.resolve() for path in args.config],
        read_profile_document(args.pack),
        args.output.resolve(),
        args.combat_output.resolve(),
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
