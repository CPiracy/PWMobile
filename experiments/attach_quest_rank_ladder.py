"""Attach the next cultivation reports while preserving earlier private battles."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_attuned import native_bonus
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import publish_profiles
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, read_mission_links
from pwm.config.mission_cultivation import resolve_cultivation
from pwm.config.profile_fields import Id
from pwm.config.scenario import decode_nulls
from pwm.game.global_game import parse_cultivation
from pwm.game.global_missions import parse_mission, parse_missions
from pydantic import Field


class LadderStep(Model):
    """Source-bound rank transition and its existing battle and terminal report."""

    rank_id: Id
    minimum_level: Id
    cultivation: Id
    trial_id: Id
    report_id: Id
    legacy_parent: Id


class RankLadder(Model):
    """Neutral advancement after Attuned with the source-only client bridge."""

    previous_rank: Id
    previous_report: Id
    client_bridge: Id
    attuned_approach: Id
    steps: Annotated[list[LadderStep], Field(min_length=1)]


def bind_existing_trial(row, legacy_parent, rank_parent, professions):
    """Open the chapter without changing the existing battle, payout or older contact."""
    battle = row.get("action", {}).get("copy_scene")
    if (
        row.get("prerequisite_id") != legacy_parent
        or "prerequisite_any_of" in row
        or not battle
        or not battle.get("defeat_targets")
        or battle.get("min_level") != 1
        or not battle.get("professions")
        or set(battle["professions"]) - set(professions)
    ):
        raise ValueError(f"Unexpected existing battle {row['mission_id']}")
    legacy = {"prerequisite_id": legacy_parent, "professions": list(battle["professions"])}
    del row["prerequisite_id"]
    row["prerequisite_any_of"] = [legacy_parent, rank_parent]
    battle["professions"] = professions
    return legacy


def order_missions(definitions, mounted=()):
    """Keep independent rows ordered while delaying a new forward reference."""
    pending = list(definitions)
    ordered, installed = [], set(mounted)
    while pending:
        deferred = []
        for key in pending:
            rule = definitions[key]
            access = rule.access
            if (
                not installed.issuperset(rule.prerequisites)
                or access
                and (not installed.issuperset(access.all_of) or access.any_of and installed.isdisjoint(access.any_of))
            ):
                deferred.append(key)
                continue
            ordered.append(key)
            installed.add(key)
        if len(deferred) == len(pending):
            raise ValueError(f"Unresolved cultivation rule dependencies {deferred}")
        pending = deferred
    return ordered


def keep_first_rank_access(profile, previous, approach):
    """Allow a proven first-rank battle when a profession has no separate report."""
    row = next(item for item in profile["quest"] if item["mission_id"] == approach)
    access = previous[approach].access
    (first_rank,) = (rank for rank in profile["cultivation"]["ranks"] if not rank.get("previous_rank"))
    if not access or not access.any_of or not previous[approach].action or first_rank["level"] != 11:
        raise ValueError("The installed approach and first rank must identify a real advancement gate")
    alternatives = tuple(dict.fromkeys((*access.any_of, *first_rank["trial_missions"])))
    row["access"]["any_of"] = list(alternatives)
    return replace(previous[approach], access=replace(access, any_of=alternatives))


def verify_ladder(pack, root, tables):
    """Check all ordinary thresholds and report-to-trial links in the mounted sources."""
    links = read_mission_links(root)
    ranks = resolve_cultivation(root, {step.report_id for step in pack.steps}, catalog=links)
    raw_ranks, bases, limits = (tables[key] for key in ("XiuZhenLevel", "MisBase", "MisLimit"))
    bridge_key = pack.client_bridge
    trial0 = pack.steps[0].trial_id
    bridge_limit = limits[bases[bridge_key]["m_LimitID"]]
    if (
        not links[bridge_key][0]
        or links[bridge_key][1].get("NextMisID1") != trial0
        or pack.previous_report not in bridge_limit["m_PreMisIDOr"]
    ):
        raise ValueError("The Attuned client bridge no longer matches the ladder")
    previous_rank, source_parent = pack.previous_rank, bridge_key
    for step in pack.steps:
        trial, report = step.trial_id, step.report_id
        raw_rank, resolved = raw_ranks[step.rank_id], ranks[report]
        trial_limit = limits[bases[trial]["m_LimitID"]]
        report_limit = limits[bases[report]["m_LimitID"]]
        if (
            step.rank_id not in raw_ranks[previous_rank]["m_NextXiuZhenLevel"]
            or raw_rank["m_LevelLimit"] != step.minimum_level
            or raw_rank["m_Camp"] != -1
            or trial_limit["m_LowLevel"] != step.minimum_level
            or report_limit["m_LowLevel"] != step.minimum_level
            or source_parent not in trial_limit["m_PreMisIDOr"]
            or trial not in report_limit["m_PreMisIDOr"]
            or links[trial] != (False, {"NextMisID0": report}, (1, 17))
            or resolved["status"] != "ready"
            or resolved["parent"] != trial
            or resolved["rank_id"] != step.rank_id
            or resolved["min_level"] != step.cultivation
        ):
            raise ValueError(f"Cultivation sources for {trial} and {report} do not agree")
        previous_rank, source_parent = step.rank_id, report


def build_ladder(pack, profiles, scenes, previous, tables, professions):
    """Attach the verified reports to their battles and derive the exact expected edits."""
    quest_rows = {row["mission_id"]: row for row in profiles["quest"]}
    rank_parent, previous_rank = pack.previous_report, pack.previous_rank
    if rank_parent not in previous or previous[rank_parent].reach_cultivation is None:
        raise ValueError("The ladder requires a mounted Attuned report")
    updates, added = {}, []
    for step in pack.steps:
        trial, report = step.trial_id, step.report_id
        if trial not in previous or report in previous or report in added:
            raise ValueError(f"Unexpected installed cultivation missions {trial} and {report}")
        old = previous[trial]
        legacy = bind_existing_trial(quest_rows[trial], step.legacy_parent, rank_parent, professions)
        if old.turn_in_npc is None or old.turn_in_npc.scene_class != old.scene_class:
            raise ValueError(f"Cultivation trial {trial} needs a public report contact")
        scene, area = scenes[old.scene_class], old.turn_in_npc.area
        route_to(scene, scene.spawn, area, dry_only=True)
        updates[trial] = replace(
            old,
            prerequisite_id=None,
            prerequisite_any_of=(step.legacy_parent, rank_parent),
            copy_scene=replace(old.copy_scene, professions=tuple(professions)),
        )
        profiles["quest"].append(
            {
                "mission_id": report,
                "scene_class": old.scene_class,
                "npc": {"data_id": old.turn_in_npc.data_id, "position": list(area.position), "radius": area.radius},
                "prerequisite_id": trial,
                "access": {"min_level": step.minimum_level},
                "action": {"reach_cultivation": step.cultivation, "cultivation_trial_id": trial},
                **native_bonus(report, tables, award_experience=False),
            }
        )
        profiles["cultivation"]["ranks"].append(
            {
                "rank_id": step.rank_id,
                "camp": -1,
                "level": step.cultivation,
                "previous_rank": previous_rank,
                "trial_missions": [trial],
                "min_role_level": step.minimum_level,
                "legacy_admission": legacy,
            }
        )
        previous_rank, rank_parent = step.rank_id, report
        added.append(report)
    return updates, added


@cache_catalog_reads()
def attach(configs, pack, apk, schema, output):
    """Write a separate world with the original combat profiles and four new reports."""
    owner = configs[0]
    if output.parent != owner.parent or output in configs:
        raise ValueError("Output must be a new profile beside the original quest owner")
    if output.exists():
        raise FileExistsError(output)
    if ConfigFiles.load(configs).owners.get(("scenario", "profiles", "quest")) != owner:
        raise ValueError("Pass the world that defines scenario.profiles.quest first")
    launch, primary, options = load_profile(configs)
    tables = {
        key: values
        for key, (values, _) in load_tables(
            apk, schema.read_text(encoding="utf-8-sig"), ("MisBase", "MisBonus", "MisLimit", "XiuZhenLevel")
        ).items()
    }
    verify_ladder(pack, Path(launch["game_profession_cdn_root"]), tables)
    if options["progression"]["automatic"]["max_auto_level"] < max(step.minimum_level for step in pack.steps):
        raise ValueError("All ladder steps must fit the current ordinary progression")
    previous = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    professions = sorted({key for key, _ in options["creation_models"]})
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    with cache_route_searches():
        updates, added = build_ladder(pack, profiles, scenes, previous, tables, professions)
    updates[pack.attuned_approach] = keep_first_rank_access(profiles, previous, pack.attuned_approach)
    publish_ladder(configs, document, previous, updates, added, output)
    return {
        "added": added,
        "updated_trials": [row.trial_id for row in pack.steps],
        "attuned_approach": pack.attuned_approach,
    }


def publish_ladder(configs, document, previous, updates, added, output):
    """Reorder dependencies and validate the entire rank graph before installing a world."""
    owner = configs[0]
    profiles = document["scenario"]["profiles"]
    rows = {row["mission_id"]: row for row in profiles["quest"]}
    expected = previous | updates | {key: parse_mission(decode_nulls(rows[key].unwrap()), None) for key in added}
    definitions = {key: expected[key] for key in rows}
    for key, row in rows.items():
        if not {"prerequisite_id", "prerequisite_any_of"} & row.keys():
            row["prerequisite_id"] = definitions[key].prerequisite_id or {"json_null": True}
    profiles["quest"] = [rows[key] for key in order_missions(definitions, previous.keys() - rows.keys())]
    with staged_toml(owner, document) as stage:
        _, _, combined = load_profile([stage, *configs[1:]])
        after = parse_missions(combined["quest"])
        if after != expected:
            raise ValueError("The cultivation ladder changed an unrelated mission rule")
        parse_cultivation(combined["cultivation"], after)
        publish_profiles(((stage, output),))


def main(argv=None):
    """Write a new local world after validating the source-backed rank ladder."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World first, then launch support")
    for name in ("pack", "apk", "schema", "world-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        RankLadder.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
