"""Audit the mounted geometry of a reviewed trade chain without granting rewards."""

import math
from collections import Counter
from itertools import pairwise

from acceptance_navigation import cache_route_searches, route_to
from quest_source_spawns import compact_route

from pwm.game.global_missions import MissionArea


def _contact(contact, scenes):
    """Resolve one exact public report to a unique peaceful, grounded actor.

    Args:
        contact: Source-verified giver or recipient from the trade plan.
        scenes: Loaded gameplay scenes keyed by their numeric class.
    Returns:
        Contact identity, verified actor ID on success, and a precise refusal reason otherwise.
    """
    point = tuple(contact.position)
    record = {"scene_id": contact.scene_id, "npc_id": contact.npc_id, "position": list(point), "radius": contact.radius}
    scene = scenes.get(contact.scene_id)
    if scene is None or scene.class_id != contact.scene_id:
        return record | {"status": "scene_unconfigured"}
    if scene.arrival_only or not scene.supports_public_return:
        return record | {"status": "scene_not_public"}
    actors = [actor for actor in scene.npcs if actor.data_id == contact.npc_id]
    if not actors:
        return record | {"status": "npc_missing"}
    if len(actors) != 1:
        return record | {"status": "npc_ambiguous", "candidate_server_ids": [actor.server_id for actor in actors]}
    actor = actors[0]
    if actor.position != point:
        return record | {
            "status": "npc_position_mismatch",
            "candidate_positions": [list(actor.position)],
        }
    if actor.force != 1 or actor.recovery_silver is not None:
        return record | {"status": "npc_not_peaceful", "candidate_force": actor.force}
    if (
        not scene.require_ground_contact
        or scene.ground is None
        or scene.ground.in_water(point)
        or not scene.accepts_entry_position(point, scene.ground_profile)
        or not scene.reaches_objective(point, MissionArea(point, contact.radius))
    ):
        return record | {"status": "contact_ground_unverified"}
    return record | {"status": "verified", "actor_server_id": actor.server_id}


def _dry_step(scene, start, end):
    """Check actual terrain movement and exclude segments needing swimming.

    Args:
        scene: Loaded public scene without changes to its terrain or actor settings.
        start: Last confirmed position.
        end: Next checked position.
    Returns:
        Whether the segment has continuous dry walking support.
    """
    ground = scene.ground
    if not scene.accepts_move(start, end) or not (
        ground.supports_grounded_move(start, end)
        or scene.ground_mesh is not None
        and scene.ground_mesh.supports(ground, start, end)
    ):
        return False
    samples = max(1, math.ceil(math.dist(start, end) * 2 / ground.step))
    return all(
        not ground.in_water(tuple(a + (b - a) * index / samples for a, b in zip(start, end, strict=True)))
        for index in range(samples + 1)
    )


def _walk(scene, start, recipient):
    """Find and check a dry route from the actual previous endpoint to the next report.

    Args:
        scene: Public scene containing both verified contacts.
        start: Grounded start position or previous route endpoint.
        recipient: Exact authored recipient contact.
    Returns:
        Checked path details or an explicit walking refusal without shifting the destination.
    """
    area = MissionArea(tuple(recipient.position), recipient.radius)
    try:
        walk = route_to(scene, start, area)
        endpoint = tuple(walk[-1]) if walk else start
        if (
            not all(_dry_step(scene, a, b) for a, b in pairwise((start, *walk)))
            or not scene.reaches_objective(endpoint, area, inclusive=False)
            or not _dry_step(scene, endpoint, area.position)
        ):
            return {"status": "walk_unverified"}
        short = compact_route(scene, start, walk)
        if not all(_dry_step(scene, a, b) for a, b in pairwise((start, *short))):
            short = walk
    except (ValueError, AssertionError):
        return {"status": "walk_unverified"}
    return {
        "status": "walk_verified",
        "start": list(start),
        "walk_steps": len(walk),
        "waypoints": [list(point) for point in short],
        "endpoint": list(endpoint),
    }


def audit_trade_routes(plan, scenes):
    """Validate physical routes and independent contact failures for every trade step.

    A route starts at the ordinary public giver. Its actual last point is reused
    for the next step. A blocked leg never becomes an implicit teleport. Later
    steps are still inspected locally as independent candidates. The scene-only
    input has no generic world transition evidence: private mission portals and
    copy exits cannot substitute for a public transport route.

    Args:
        plan: Validated review-only TradePlan containing four ten-step variants.
        scenes: Configured Scene instances indexed by scene class ID.
    Returns:
        JSON-compatible per-step diagnostics, status counts and complete route variants.
    """
    results = []
    ready, blocked = [], []
    walk_cache = {}
    with cache_route_searches():
        for variant in plan.variants:
            previous = None
            prefix = True
            for index, step in enumerate(variant.steps):
                giver = _contact(step.giver, scenes)
                recipient = _contact(step.recipient, scenes)
                cross = step.giver.scene_id != step.recipient.scene_id
                row = {
                    "root_mission_id": variant.root_mission_id,
                    "mission_id": step.mission_id,
                    "index": index + 1,
                    "giver": giver,
                    "recipient": recipient,
                    "requires_public_transition": cross,
                }
                if giver["status"] != "verified" or recipient["status"] != "verified":
                    row["status"] = "contact_unverified"
                elif cross:
                    row["status"] = "public_transition_unverified"
                else:
                    start = previous if previous is not None else tuple(step.giver.position)
                    scene = scenes[step.giver.scene_id]
                    source_area = MissionArea(tuple(step.giver.position), step.giver.radius)
                    if not scene.reaches_objective(start, source_area, inclusive=False) or not _dry_step(
                        scene, start, source_area.position
                    ):
                        row["status"] = "giver_approach_unverified"
                    else:
                        key = (scene.class_id, start, tuple(step.recipient.position), step.recipient.radius)
                        if key not in walk_cache:
                            walk_cache[key] = _walk(scene, start, step.recipient)
                        row.update(walk_cache[key])
                        row["start_source"] = "previous_endpoint" if previous is not None else "checked_giver"
                prefix = prefix and row["status"] == "walk_verified"
                row["chain_reachable"] = prefix
                previous = tuple(row["endpoint"]) if "endpoint" in row else None
                results.append(row)
            (ready if prefix else blocked).append(variant.root_mission_id)
    return {
        "scope": "trade_route_geometry_only",
        "summary": dict(Counter(row["status"] for row in results)),
        "steps": results,
        "ready_variants": ready,
        "blocked_variants": blocked,
    }
