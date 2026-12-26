"""Resolve festival shows against an accepted assignment and an authoritative actor."""

from pwm.db import missions
from pwm.db.roles import owned_role
from pwm.game.global_missions import MissionArea, MissionNpc
from pwm.protocol import catalog

LAUNCH = 12726
WATCH = 12339
SHOW = 11910


def load_sites(scenes, quests):
    """Index objective markers by the two selectors actually present on the wire.

    Args:
        scenes: Installed public scenes keyed by class.
        quests: Validated mission definitions.

    Returns:
        One mission and contact per scene and festival operation.

    Raises:
        ValueError: The action identifies no unique, reachable actor.
    """
    sites = {}
    for quest in quests.values():
        action = quest.fireworks
        if action is None:
            continue
        scene = scenes[quest.scene_class]
        key = (scene.class_id, LAUNCH if action.kind == "launch" else WATCH)
        actors = [actor for actor in scene.npcs if actor.data_id == action.npc_data_id]
        if len(actors) != 1 or key in sites:
            raise ValueError(f"Mission {quest.mission_id} requires a unique fireworks site")
        marker = MissionArea(actors[0].position, action.radius)
        if not scene.reaches_objective(marker.position, marker):
            raise ValueError(f"Mission {quest.mission_id} requires an accessible fireworks site")
        sites[key] = quest, MissionNpc(action.npc_data_id, scene.class_id, marker)
    return sites


def perform(handler, message, payload, decoded):
    """Preview or perform one mission show without consuming private item fireworks.

    Args:
        handler: Player connection in an acknowledged scene.
        message: Launch request or an empty observation request.
        payload: Original request for strict argument checks.
        decoded: Request decoded by the game dispatcher.
    """
    server = handler.server
    site = server.fireworks.get((handler.scene.class_id, message))
    if site is None:
        return
    quest, contact = site
    values = catalog.single_values(message, payload, decoded=decoded)
    if values is None or (message == WATCH and values):
        return
    effects = quest.fireworks.effects
    operation = values.get(1, 0) if message == LAUNCH else 1
    effect = values.get(2, 0) if message == LAUNCH and operation else effects[0]
    if operation not in (0, 1) or effect not in effects or values.get(4, 0) != 0:
        return
    with server.world.transaction(write=True) as db:
        role = owned_role(db, handler.account.id, handler.role_id)
        if (
            not server.saved_mission_contact_reached(db, role, handler.scene, contact)
            or missions.mission_stage(db, handler.role_id, quest.mission_id) != missions.ACCEPTED
        ):
            return
        if operation and not quest.advance(db, handler.role_id, missions.ACCEPTED, missions.COMPLETED):
            return
    x, y, z = contact.area.position
    handler.reply(SHOW, catalog.command_type(SHOW)(f1=operation, f2=effect, f4=x, f5=y, f6=z))
    if operation:
        handler.publish_completed_mission(quest.mission_id)
