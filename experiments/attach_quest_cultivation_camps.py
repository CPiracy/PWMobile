"""Bind two separate promotion paths to the installed personal challenges."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Literal

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_attuned import native_bonus
from attach_quest_dialogues import load_profile
from attach_quest_rank_ladder import publish_ladder
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, read_mission_links
from pwm.config.mission_cultivation import resolve_cultivation
from pwm.config.profile_fields import Id
from pwm.game.global_missions import parse_missions
from pydantic import Field


class CampPath(Model):
    """Choose one existing local battle layout and preserve its earlier profession permits."""

    camp: Literal[0, 1]
    choice_report: Id
    local_scene: Id
    local_room: Id
    legacy_professions: Annotated[list[int], Field(min_length=1)]


class CampPlan(Model):
    """Expected depth and the two roots of the same faction choice."""

    depth: Id
    paths: Annotated[list[CampPath], Field(min_length=2, max_length=2)]


def follow_paths(plan, links):
    """Read distinct alternating trials and reports without consuming unrelated side links.

    Args:
        plan: Selected roots and depth in the operator profile.
        links: Mission graph indexed by local catalog ID.

    Returns:
        Ordered predecessor, challenge and report triples by faction.

    Raises:
        ValueError: A path crosses another branch or exits the server catalog.
    """
    seen = {path.choice_report for path in plan.paths}
    if len(seen) != 2 or {path.camp for path in plan.paths} != {0, 1}:
        raise ValueError("Both camps need distinct starting reports")

    def successor(key):
        current = links.get(key)
        next_key = current[1].get("NextMisID0") if current and not current[0] else None
        if next_key in seen or next_key not in links or links[next_key][0]:
            raise ValueError(
                f"Missing, private-client or repeated promotion link after {key}"
            )
        seen.add(next_key)
        return next_key

    result = {}
    for path in plan.paths:
        previous = path.choice_report
        result[path.camp] = []
        for _ in range(plan.depth):
            trial = successor(previous)
            report = successor(trial)
            result[path.camp].append((previous, trial, report))
            previous = report
    return result


def verify_step(
    step, camp, previous_rank, proof, ranks, trial_limit, report_limit, bonus
):
    """Cross-check the earned rank against admission, title and predecessor data.

    Args:
        step: Earlier report, existing battle and proposed report.
        camp: Side selected by the character.
        previous_rank: Last transition in this branch.
        proof: Resolved cultivation goal.
        ranks: Mounted numeric rank definitions.
        trial_limit: Battle admission row.
        report_limit: Promotion admission row.
        bonus: Single title and any additional payment.

    Returns:
        Required character level, distinct from the awarded cultivation level.

    Raises:
        ValueError: The sources disagree about who can earn this promotion.
    """
    previous, trial, report = step
    rank_id = proof.get("rank_id")
    rank = ranks.get(rank_id)
    if (
        proof["status"] != "ready"
        or not rank
        or proof["parent"] != trial
        or proof["camp"] != camp
        or rank["m_Camp"] != camp
        or rank_id not in ranks[previous_rank]["m_NextXiuZhenLevel"]
        or trial_limit["m_Camp"] not in (-1, camp)
        or report_limit.get("m_Camp", -1) not in (-1, camp)
        or trial_limit["m_LowLevel"] != rank["m_LevelLimit"]
        or report_limit["m_LowLevel"] != rank["m_LevelLimit"]
        or previous not in trial_limit["m_PreMisIDOr"]
        or trial not in report_limit["m_PreMisIDOr"]
        or rank["m_UnlockTitleId"] != bonus.get("title_id")
    ):
        raise ValueError(
            f"Inconsistent admission, camp or reward for promotion {trial}/{report}"
        )
    return rank["m_LevelLimit"]


def widen_trial(row, previous, path, professions):
    """Separate the existing profession-limited permits from the new rank permit.

    Args:
        row: Mutable rule for the old private battle.
        previous: Report opening its new route.
        path: Existing scene, room and restricted profession set.
        professions: All playable professions eligible for the new route.

    Returns:
        Original permits to check independently of the rank route.

    Raises:
        ValueError: The existing room no longer matches the operator's policy.
    """
    battle = row.get("action", {}).get("copy_scene", {})
    parents = list(row.get("prerequisite_any_of", []))
    if "prerequisite_id" in row:
        if parents:
            raise ValueError("The original trial has two prerequisite forms")
        parents.append(row["prerequisite_id"])
    old_professions = professions if previous in parents else path.legacy_professions
    legacy = [key for key in parents if key != previous]
    if (
        not legacy
        or len(set(parents)) != len(parents)
        or row["scene_class"] != path.local_scene
        or battle.get("scene_class") != path.local_room
        or not battle.get("defeat_targets")
        or battle.get("min_level", 1) != 1
        or set(battle["professions"]) != set(old_professions)
        or not set(path.legacy_professions).issubset(professions)
    ):
        raise ValueError(
            f"Unexpected installed battle or permits before rank after {previous}"
        )
    row.pop("prerequisite_id", None)
    row["prerequisite_any_of"] = [*legacy, previous]
    battle["professions"] = professions
    admission = {"prerequisite_id": legacy[0], "professions": path.legacy_professions}
    if len(legacy) > 1:
        admission["alternative_ids"] = legacy[1:]
    return admission


def extend_camp(
    path, steps, proofs, tables, profiles, scenes, previous, professions, cap
):
    """Append the supported prefix and retain the original locations, targets and payouts.

    Args:
        path: Local binding of one faction to its existing rooms.
        steps: Ordered challenge and report pairs including the incoming edge.
        proofs: Resolved requirements by report.
        tables: Numeric rank, mission, admission and reward tables.
        profiles: World document to extend before validation.
        scenes: Mounted maps used for contact checks.
        previous: Unmodified mission rules.
        professions: Characters eligible through faction progression.
        cap: Highest playable character level in this profile.

    Returns:
        Expected changes to previous trials and newly added report IDs.

    Raises:
        ValueError: The choice, contact or trial cannot support this branch.
    """
    ranks = profiles["cultivation"]["ranks"]
    (root,) = (
        rank
        for rank in ranks
        if rank.get("choice_proof")
        and rank["camp"] == path.camp
        and rank["trial_missions"] == [path.choice_report]
    )
    previous_rank = root["rank_id"]
    rows = {row["mission_id"]: row for row in profiles["quest"]}
    changes, added = {}, []

    def limit(key):
        return tables["MisLimit"][tables["MisBase"][key]["m_LimitID"]]

    for parent, trial, report in steps:
        proof = proofs[report]
        bonus = native_bonus(report, tables, award_experience=False)
        threshold = verify_step(
            (parent, trial, report),
            path.camp,
            previous_rank,
            proof,
            tables["XiuZhenLevel"],
            limit(trial),
            limit(report),
            bonus,
        )
        if threshold > cap:
            break
        if trial not in previous or report in previous:
            raise ValueError(
                f"Expected an installed trial and an unassigned report at {trial}/{report}"
            )
        old = previous[trial]
        npc = old.turn_in_npc
        if not npc or old.scene_class != npc.scene_class:
            raise ValueError(
                f"Trial {trial} requires a public contact in its home scene"
            )
        scene = scenes[old.scene_class]
        route_to(scene, scene.spawn, npc.area, dry_only=True)
        legacy = widen_trial(rows[trial], parent, path, professions)
        changes[trial] = replace(
            old,
            prerequisite_id=None,
            prerequisite_any_of=tuple(rows[trial]["prerequisite_any_of"]),
            copy_scene=replace(old.copy_scene, professions=tuple(professions)),
        )
        profiles["quest"].append(
            {
                "mission_id": report,
                "scene_class": old.scene_class,
                "npc": {
                    "data_id": npc.data_id,
                    "position": list(npc.area.position),
                    "radius": npc.area.radius,
                },
                "prerequisite_id": trial,
                "access": {"min_level": threshold, "all_of": [parent]},
                "action": {
                    "reach_cultivation": proof["min_level"],
                    "cultivation_trial_id": trial,
                },
                **bonus,
            }
        )
        ranks.append(
            {
                "rank_id": proof["rank_id"],
                "camp": path.camp,
                "level": proof["min_level"],
                "previous_rank": previous_rank,
                "trial_missions": [trial],
                "min_role_level": threshold,
                "legacy_admission": legacy,
            }
        )
        previous_rank = proof["rank_id"]
        added.append(report)
    return changes, added


@cache_catalog_reads()
def attach(configs, plan, apk, schema, output):
    """Install both sides of the progression after validating the combined world.

    Args:
        configs: Ordered launch files, beginning with the mission owner.
        plan: Operator's two branch bindings.
        apk: Local numeric table source.
        schema: Corresponding table layout.
        output: New world next to the mission owner.

    Returns:
        Added reports, updated trials and deferred IDs above the level cap.

    Raises:
        ValueError: No enabled branch is consistent with the world and catalog.
    """
    owner = configs[0]
    if output.parent != owner.parent or output in configs or output.exists():
        raise ValueError("Choose a new world beside the installed mission owner")
    if ConfigFiles.load(configs).owners.get(("scenario", "profiles", "quest")) != owner:
        raise ValueError("Pass the world that defines scenario.profiles.quest first")
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    links = read_mission_links(root)
    branches = follow_paths(plan, links)
    reports = {key for steps in branches.values() for _, _, key in steps}
    proofs = resolve_cultivation(root, reports, catalog=links)
    tables = {
        key: values
        for key, (values, _) in load_tables(
            apk,
            schema.read_text(encoding="utf-8-sig"),
            ("MisBase", "MisBonus", "MisLimit", "XiuZhenLevel"),
        ).items()
    }
    cap = options["progression"]["automatic"]["max_auto_level"]
    previous = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    professions = sorted({key for key, _ in options["creation_models"]})
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    updates, added = {}, []
    with cache_route_searches():
        for path in plan.paths:
            changes, batch = extend_camp(
                path,
                branches[path.camp],
                proofs,
                tables,
                profiles,
                scenes,
                previous,
                professions,
                cap,
            )
            updates.update(changes)
            added.extend(batch)
    if not added:
        raise ValueError("No promotion fits the mounted progression")
    publish_ladder(configs, document, previous, updates, added, output)
    return {
        "added": added,
        "updated_trials": sorted(updates),
        "above_cap": sorted(reports - set(added)),
    }


def main(argv=None):
    """Compile the two supported branches as a separate world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World first, then support profiles",
    )
    for name in ("pack", "apk", "schema", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        CampPlan.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
