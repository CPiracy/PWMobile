"""Prepare author-owned trade merchants at verified contacts without changing the source world."""

import math
from dataclasses import replace

from compile_quest_trade_plan import TradePlan

from pwm.config.mission_catalog import localized_rows
from pwm.config.mission_trade_cycle import TradeCycle
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea

_ACTOR_FIELDS = (
    "Level",
    "ForceId",
    "DialogRadius",
    "NpcType",
    "CombatNPC",
    "IsBoss",
    "ScriptID",
    "SkillstrategyIndex",
    "MissionNpcFlag",
)


def _actor_attributes(row, contact):
    """Verify the mounted ordinary NPC level, force and exact dialogue radius.

    Args:
        row: Agreeing numeric NpcAttr fields for the requested contact.
        contact: Source-verified trade contact.
    Returns:
        The mounted level and peaceful force ID.
    Raises:
        ValueError: The actor has different or unsupported attributes.
    """
    level, force, radius = int(row["Level"]), int(row["ForceId"]), float(row["DialogRadius"])
    if (
        not 0 <= level < 2**31
        or force != 1
        or int(row["NpcType"]) != 0
        or any(int(row[field]) not in (-1, 0) for field in _ACTOR_FIELDS[4:])
        or not math.isfinite(radius)
        or radius <= 0
        or contact.radius != radius
    ):
        raise ValueError(f"Merchant {contact.npc_id}: incompatible mounted actor attributes or radius")
    return level, force


def _checked_point(scene, point, radius):
    """Require an actual dry registered public contact supported by the loaded terrain."""
    return (
        scene is not None
        and not scene.arrival_only
        and scene.supports_public_return
        and scene.require_ground_contact
        and scene.ground is not None
        and not scene.ground.in_water(point)
        and scene.accepts_entry_position(point, scene.ground_profile)
        and scene.reaches_objective(point, MissionArea(point, radius))
    )


def _nearest_surface(ground, point):
    """Return the unique nearest supported POLE layer, refusing an ambiguous elevation."""
    if not ground.on_surface(point):
        return None
    heights = ground.surfaces_at(point[0], point[2])
    distance = min(abs(height - point[1]) for height in heights)
    closest = [height for height in heights if math.isclose(abs(height - point[1]), distance, abs_tol=1e-8)]
    return closest[0] if len(closest) == 1 else None


def _existing_position(scene, contact, actor):
    """Retain an existing exact actor or a uniquely equivalent point on the same POLE layer.

    Args:
        scene: Registered public scene containing the existing actor.
        contact: Raw mounted trade contact.
        actor: Existing configured actor with already verified identity and attributes.
    Returns:
        The existing actor position, without correcting or moving the actor.
    Raises:
        ValueError: The different source point does not prove the same dry contact.
    """
    source, position = tuple(contact.position), actor.position
    if source == position:
        return position
    first = _nearest_surface(scene.ground, source)
    second = _nearest_surface(scene.ground, position)
    if (
        source[::2] != position[::2]
        or not _checked_point(scene, position, contact.radius)
        or first is None
        or first != second
        or any(
            not scene.accepts_move(a, b)
            or not scene.reaches_objective(a, MissionArea(b, contact.radius))
            or not (
                scene.ground.supports_grounded_move(a, b)
                or scene.ground_mesh is not None
                and scene.ground_mesh.supports(scene.ground, a, b)
            )
            for a, b in ((source, position), (position, source))
        )
    ):
        raise ValueError(
            f"Merchant {contact.npc_id}: existing position {position} cannot be reconciled with mounted contact {source}"
        )
    return position


def prepare_trade_merchants(root, plan, scenes, *, first_server_id):
    """Build a copy of the trade world and synchronize contact positions with existing merchants.

    The plan has already verified the four equivalent variants and their
    source metadata. Recheck the ten ordinary actor definitions and actual
    public terrain before allocating local IDs. Only the exact existing
    merchant may retain a different height on the same checked ground layer.
    No actor, input scene, plan, reward or running world is modified.

    Args:
        root: Mounted numeric resource directory with agreeing NPC attribute tables.
        plan: Validated review-only TradePlan from the trade compiler.
        scenes: Registered Scene instances by scene class ID.
        first_server_id: Beginning of the deterministic local actor ID range.
    Returns:
        Validated concrete TradeCycle and a new scene mapping containing the merchants.
    Raises:
        ValueError: Any source, scene, actor, terrain or allocation is inconsistent.
    """
    if not isinstance(plan, TradePlan) or plan.mode != "review_only" or plan.runtime_verified:
        raise ValueError("Merchant construction requires a review-only trade plan")
    cycle = TradeCycle.model_validate(plan.model_dump(include=set(TradeCycle.model_fields)))
    contacts = [step.giver for step in cycle.variants[0].steps]
    ids = {contact.npc_id for contact in contacts}
    if len(ids) != 10:
        raise ValueError("Trade route must have ten unique merchant data IDs")
    if type(first_server_id) is not int or first_server_id <= 0 or first_server_id + len(contacts) > 2**31:
        raise ValueError("Invalid merchant server ID range")
    for language in ("CN", "EN"):
        if not (root / "UpdateResPackage" / "ResData" / language / "Table/NpcAttr_JD.txt").is_file():
            raise ValueError(f"Missing {language} merchant NPC attributes")
    rows = localized_rows(root, "NpcAttr", ids, _ACTOR_FIELDS)
    occupied = {actor.server_id for scene in scenes.values() for actor in scene.npcs}
    additions, positions = {}, {}
    for index, contact in enumerate(contacts):
        key = contact.scene_id
        scene = scenes.get(key)
        point = tuple(contact.position)
        level, force = _actor_attributes(rows[contact.npc_id], contact)
        if scene is None or scene.class_id != key or not _checked_point(scene, point, contact.radius):
            raise ValueError(f"Merchant {contact.npc_id}: missing checked public contact")
        existing = [
            (city, actor)
            for city, profile in scenes.items()
            for actor in profile.npcs
            if actor.data_id == contact.npc_id
        ]
        if existing:
            if len(existing) != 1:
                raise ValueError(f"Merchant {contact.npc_id}: ambiguous existing actors")
            city, actor = existing[0]
            if city != key:
                raise ValueError(f"Merchant {contact.npc_id}: existing scene {city} differs from mounted scene {key}")
            if actor.level != level or actor.force != force:
                raise ValueError(
                    f"Merchant {contact.npc_id}: existing level/force ({actor.level}, {actor.force}) "
                    f"differs from mounted ({level}, {force})"
                )
            positions[contact.npc_id] = _existing_position(scene, contact, actor)
        else:
            number = first_server_id + index
            if number in occupied:
                raise ValueError(f"Merchant {contact.npc_id}: occupied server ID {number}")
            occupied.add(number)
            additions.setdefault(key, []).append(SceneNpc(number, contact.npc_id, point, level, force))
            positions[contact.npc_id] = point
    document = cycle.model_dump()
    for variant in document["variants"]:
        for step in variant["steps"]:
            for label in ("giver", "recipient"):
                contact = step[label]
                contact["position"] = list(positions[contact["npc_id"]])
    updated = dict(scenes)
    for key, actors in additions.items():
        updated[key] = replace(scenes[key], npcs=(*scenes[key].npcs, *actors))
    return TradeCycle.model_validate(document), updated
