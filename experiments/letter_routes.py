"""Rank reachable public report checkpoints for manually authored letter routes."""

import argparse
import json
import math
import sys
from contextlib import redirect_stdout
from itertools import pairwise
from pathlib import Path

from acceptance_navigation import route_to
from compile_quest_balance import BalancePlan

from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_letters import read_letter_sources
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_missions import MissionArea, parse_missions


def objectives_for(fields, goal, actors):
    """Return the mounted next objective and report without guessing a destination.

    Args:
        fields: Numeric child mission contacts.
        goal: Authored child objective.
        actors: Mounted NPC dialogue radii.

    Returns:
        Scene ID, report NPC ID and sequential areas, or None for unknown objectives.
    """
    city, actor = int(fields["ComitNpcSceneID"]), int(fields["ComitNpcDataID"])
    report = tuple(float(fields[f"ComitPos{axis}"]) for axis in "XYZ")
    if city <= 0 or actor not in actors or any(not math.isfinite(y) or y == -1 for y in report):
        return None
    radius = float(actors[actor]["DialogRadius"])
    if radius <= 0 or not math.isfinite(radius):
        return None
    areas = [MissionArea(report, radius)]
    if goal.kind == "reach":
        if int(fields["TarNpcSceneID0"]) != city or goal.radius is None or goal.radius <= 0:
            return None
        point = tuple(float(fields[f"TarPos{axis}0"]) for axis in "XYZ")
        if any(not math.isfinite(y) or y == -1 for y in point):
            return None
        areas.insert(0, MissionArea(point, goal.radius))
    elif goal.kind != "speak":
        return None
    return city, actor, areas


def rank_checkpoints(scene, objectives, report_npc, checkpoints, *, planner=route_to, limit=8):
    """Rank checked paths while preserving the explicit need for author review.

    Args:
        scene: Live registered public terrain.
        objectives: Ordered mounted areas of the next mission.
        report_npc: Its actual delivery NPC.
        checkpoints: Allowed earned parent IDs mapped to NPC and position.
        planner: Checked walking-route planner.
        limit: Maximum nearby checkpoints to examine.

    Returns:
        Ranked numeric results, with failures retained and no automatic approval.
    """
    target = objectives[0].position
    ordered = sorted(
        checkpoints.items(),
        key=lambda item: (
            item[1][0] != report_npc,
            abs(item[1][1][1] - target[1]),
            math.dist(item[1][1], target),
            item[0],
        ),
    )
    records = []
    for key, (npc, point) in ordered[:limit]:
        current, steps, length, verified = point, 0, 0.0, False
        try:
            for area in objectives:
                path = planner(scene, current, area)
                if not all(scene.accepts_move(a, b) for a, b in pairwise((current, *path))):
                    raise AssertionError("unverified step")
                steps += len(path)
                length += sum(math.dist(a, b) for a, b in pairwise((current, *path)))
                current = path[-1] if path else current
            verified = True
        except AssertionError:
            pass
        records.append(
            dict(
                mission_id=key,
                npc=npc,
                position=list(point),
                layers=list(scene.ground.surfaces_at(point[0], point[2])),
                same_report_npc=npc == report_npc,
                distance=math.dist(point, target),
                route_verified=verified,
                steps=steps if verified else None,
                route_length=length if verified else None,
                manual_review=True,
            )
        )
    return sorted(
        records,
        key=lambda row: (
            not row["route_verified"],
            not row["same_report_npc"],
            row["route_length"] if row["route_verified"] else row["distance"],
            row["mission_id"],
        ),
    )


def downstream_ids(catalog, missions, letter):
    """Find every mounted or already configured descendant of a letter.

    Args:
        catalog: Mounted graph with all client and server links.
        missions: Existing runtime missions with independently authored prerequisites.
        letter: Starting mission ID.

    Returns:
        The letter and its dependents, which cannot become a prerequisite.
    """
    outgoing = {key: set(links.values()) for key, (_, links, _) in catalog.items()}
    for key, mission in missions.items():
        for parent in mission.prerequisites:
            outgoing.setdefault(parent, set()).add(key)
    seen, pending = {letter}, [letter]
    while pending:
        new = outgoing.get(pending.pop(), set()) - seen
        seen.update(new)
        pending.extend(new)
    return seen


def find_letter_routes(root, ids, goals, missions, scenes, policy, *, limit=8):
    """Review standalone mounted letters against earned, noncompeting public checkpoints.

    Args:
        root: Mounted numeric resource directory.
        ids: Authored letter mission IDs.
        goals: Authored objectives by mission.
        missions: Already loaded runtime missions.
        scenes: Available scene profiles.
        policy: Existing operator-approved conditions.
        limit: Maximum checked checkpoints per letter.

    Returns:
        Numeric suggestions or an independent refusal for every selected letter.
    """
    catalog = read_mission_links(root)
    rows = read_mission_server_rows(root)
    letters = read_letter_sources(root, ids, catalog=catalog)
    incoming = predecessor_links(catalog, ids)
    result = {}
    successors = {
        key: next(iter(catalog[key][1].values()))
        for key in ids
        if key in catalog
        and catalog[key][1].keys() == {"NextMisID0"}
        and not incoming[key]
        and letters[key]["reason"] is None
        and next(iter(catalog[key][1].values())) in catalog
        and not catalog[next(iter(catalog[key][1].values()))][0]
    }
    contacts = read_mission_contacts(root, set(successors.values())) if successors else {}
    actors = {int(row["ComitNpcDataID"]) for row in contacts.values() if int(row["ComitNpcDataID"]) > 0}
    attributes = localized_rows(root, "NpcAttr", actors, ("DialogRadius",)) if actors else {}
    for key in sorted(ids):
        report = result[key] = dict(manual_review=True, candidates=[])
        child = successors.get(key)
        if child is None:
            report["reason"] = letters[key]["reason"] or "mounted_or_ambiguous_route"
            continue
        report["child"] = child
        goal = goals.get(child)
        target = objectives_for(contacts[child], goal, attributes) if goal else None
        if target is None:
            report["reason"] = "unreviewed_child_target"
            continue
        city, npc, objectives = target
        scene = scenes.get(city)
        report.update(
            scene=city,
            target_npc=npc,
            objectives=[dict(position=list(x.position), radius=x.radius) for x in objectives],
        )
        if scene is None or not scene.supports_public_return or not scene.require_ground_contact or scene.arrival_only:
            report["reason"] = "unavailable_public_scene"
            continue
        reserved = {
            condition["prerequisite_id"]
            for other, condition in policy.get("conditions", {}).items()
            if int(other) != key
            and "prerequisite_id" in condition
            and (condition.get("turn_in_trigger") or getattr(goals.get(int(other)), "kind", None) == "read_message")
        }
        eligible = {}
        downstream = downstream_ids(catalog, missions, key)
        for parent, mission in missions.items():
            npc_contact = mission.turn_in_npc
            if (
                parent in downstream
                or mission.scene_class != city
                or npc_contact is None
                or npc_contact.scene_class != city
                or npc_contact.data_id is None
                or mission.enter_scene_on_turn_in
                or mission.arrival_report
                or mission.choice
                or mission.auto_accept_next not in (None, key)
                or parent in reserved
            ):
                continue
            if any(
                child_id != key and child_id in rows and rows[child_id]["AutoAccept"] == "1"
                for child_id in catalog.get(parent, (False, {}, ()))[1].values()
            ):
                continue
            point = npc_contact.area.position
            if (
                scene.accepts_saved_position(point, scene.ground_profile)
                and scene.accepts_move(point, point)
                and (
                    scene.ground.on_surface(point)
                    or scene.ground_mesh is not None
                    and scene.ground_mesh.supports(scene.ground, point, point)
                )
            ):
                eligible[parent] = (npc_contact.data_id, point)
        report["eligible"] = len(eligible)
        report["candidates"] = rank_checkpoints(scene, objectives, npc, eligible, limit=limit)
        report["reason"] = (
            None if any(row["route_verified"] for row in report["candidates"]) else "no_checked_checkpoint"
        )
    return result


def main(argv=None):
    """Print numeric candidate checkpoints for individually reviewed letter sources."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="append", type=Path, required=True)
    parser.add_argument("--balance", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--letter", action="append", type=int)
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args(argv)
    if args.limit <= 0:
        parser.error("limit must be positive")
    _, options = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(ConfigFiles.load(args.profile)),
    )
    with redirect_stdout(sys.stderr):
        primary, settings = game_options(options)
    plan = BalancePlan.model_validate(read_profile_document(args.balance))
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    ids = set(args.letter or (key for key, goal in goals.items() if goal.kind == "read_message"))
    if any(key not in goals or goals[key].kind != "read_message" for key in ids):
        parser.error("letters must be authored reading objectives")
    scenes = {scene.class_id: scene for scene in [primary, *settings["extra_scenes"]]}
    with redirect_stdout(sys.stderr):
        result = find_letter_routes(
            options.game_profession_cdn_root,
            ids,
            goals,
            parse_missions(settings["quest"]),
            scenes,
            read_profile_document(args.policy),
            limit=args.limit,
        )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
