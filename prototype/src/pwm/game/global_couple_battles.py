"""Admit two assigned spouses to a shared recurring battle room."""

from pwm.db import couple_trials, missions
from pwm.db.errors import IntegrityError
from pwm.db.roles import owned_role
from pwm.game import global_couple_trials as couples
from pwm.game import global_world_time
from pwm.game.global_combat import load_shared_spawns

INSTANCE_OFFSET = 1_000_000


def register_rooms(game):
    """Validate independent shared foes and exclusive entrances for couple rooms."""
    rooms = {}
    for quest in game.missions.values():
        if quest.paired_mission_id is not None and quest.copy_scene is not None:
            rooms.setdefault(quest.copy_scene.scene_class, []).append(quest)
    for room, quests in rooms.items():
        template = game.scenes[room]
        targets = game.shared_targets.get(room, {})
        configured = {actor_id for (scene_id, actor_id) in game.combat_targets if scene_id == room}
        if (
            template.personal_copy
            or template.copy_progress
            or template.requires_solo_admission
            or room in game.visit_maps
            or set(targets) != configured
            or any(set(quest.copy_scene.defeat_targets) != configured for quest in quests)
            or any(entry.experience or entry.loot or entry.victory_drop_options() for entry in targets.values())
            or any(
                mission.copy_scene is not None
                and mission.copy_scene.scene_class == room
                and mission.paired_mission_id is None
                or mission.arrival_scene == room
                or mission.enter_scene_on_turn_in == room
                for mission in game.missions.values()
            )
        ):
            raise ValueError(f"Couple battle room {room} needs a private entrance and an exact shared enemy roster")
    return rooms


def _available(game, database, role_id, quest, *, completed=False):
    """Resolve the accepted shared attempt and verify both present assignments."""
    current = couples.previous_assignment(database, role_id, quest)
    if current is None or current.participants != 3:
        return None
    if current.completed:
        if completed and missions.mission_stage(database, role_id, quest.mission_id) == missions.COMPLETED:
            return current
        return None
    if (
        current.day == global_world_time.world_day(game.world.clock())
        and couples.pending(database, current.first_role_id, current.first_mission_id, current.day)
        and couples.pending(database, current.second_role_id, current.second_mission_id, current.day)
    ):
        return current
    return None


def _room_attempt(game, database, role_id, scene, *, completed=False):
    """Match the character to one specific instance of the reserved room."""
    for quest in game.couple_rooms[scene.class_id]:
        current = _available(game, database, role_id, quest, completed=completed)
        if current is not None and scene.instance == INSTANCE_OFFSET + current.id:
            return current, quest
    return None


def enter(handler, quest):
    """Resolve a live NPC entrance for the requesting spouse."""
    if not handler.local_action_ready():
        return
    game, role_id = handler.server, handler.role_id
    with game.world.transaction() as database:
        role = owned_role(database, handler.account.id, role_id)
        if role is None or not game.saved_mission_contact_reached(database, role, handler.scene, quest.npc):
            return
        current = _available(game, database, role_id, quest)
    if current is not None:
        room = game.visit_room(INSTANCE_OFFSET + current.id, scene_class=quest.copy_scene.scene_class)
        handler.enter_scene(role, destination=room, copy_mission_id=quest.mission_id)


def restore(game, database, role, template):
    """Restore a still-eligible room with its original attempt-specific instance."""
    instance = role["scene_instance"]
    if type(instance) is not int or instance <= INSTANCE_OFFSET:
        return None
    room = game.visit_room(instance, scene_class=template.class_id)
    return room if permits_action(game, database, role, room) else None


def authorize_entry(game, database, role, scene):
    """Recheck the attempt and public entrance in the position save transaction."""
    if role is None:
        return False
    if role["scene_class"] == scene.class_id and role["scene_instance"] == scene.instance:
        return permits_action(game, database, role, scene)
    result = _room_attempt(game, database, role["id"], scene)
    if result is None:
        return False
    _, quest = result
    source = game.scenes[quest.copy_source_scene_class]
    if role["scene_instance"] not in (None, source.instance):
        source = game.public_line_scene(source, role["scene_instance"])
    return game.saved_mission_contact_reached(database, role, source, quest.npc)


def permits_action(game, database, role, scene):
    """Reject expired, unassigned or unrelated copies even if their class matches."""
    return (
        role["scene_class"] == scene.class_id
        and role["scene_instance"] == scene.instance
        and _room_attempt(game, database, role["id"], scene, completed=True) is not None
    )


def attack_context(game, database, role, scene):
    """Admit combat only while the live spouse is also inside this instance."""
    if role["scene_instance"] != scene.instance:
        return None
    result = _room_attempt(game, database, role["id"], scene)
    if result is None:
        return None
    current, _ = result
    peer_id, _ = current.peer(role["id"])
    peer = couples.active_peer(game, peer_id)
    if peer is None or peer.scene is not scene or not peer.local_action_ready():
        return None
    player = owned_role(database, peer.account.id, peer_id)
    if (
        player is None
        or player["hp"] <= 0
        or player["scene_class"] != scene.class_id
        or player["scene_instance"] != scene.instance
    ):
        return None
    return result


def last_joint_target(current, quest, role_id, health):
    """Keep a live enemy for the spouse who has yet to contribute damage."""
    if current.contributors & (3 ^ current.member_bit(role_id)):
        return None
    return next(
        (actor_id for actor_id in quest.copy_scene.defeat_targets if actor_id not in health or health[actor_id].hp > 0),
        None,
    )


def record_hit(game, database, scene, role_id, context, *, defeated):
    """Commit both assignments after both spouses damage and defeat the roster."""
    current, quest = context
    contributors = couple_trials.record_contribution(database, current, role_id)
    if contributors != 3 or not defeated:
        return None
    health = load_shared_spawns(database, scene.class_id, scene.instance)
    if not all(actor in health and health[actor].hp == 0 for actor in quest.copy_scene.defeat_targets):
        return None
    peer_id, peer_key = current.peer(role_id)
    peer_quest = game.missions[peer_key]
    if not (
        quest.advance(database, role_id, missions.ACCEPTED, missions.COMPLETED)
        and peer_quest.advance(database, peer_id, missions.ACCEPTED, missions.COMPLETED)
    ):
        raise IntegrityError("Could not save both couple battle results")
    couple_trials.complete(database, current.id)
    return quest.mission_id


def publish_peer_win(handler):
    """Send the spouse's completion after shared health and progress commit."""
    game, scene = handler.server, handler.scene
    with game.world.transaction() as database:
        result = _room_attempt(game, database, handler.role_id, scene, completed=True)
        if result is None or not result[0].completed:
            return
        peer_id, peer_key = result[0].peer(handler.role_id)
    peer = couples.active_peer(game, peer_id)
    if peer is not None and (player := peer.scene_player) is not None and player.scene is scene:
        peer.publish_completed_mission(peer_key, expected_player=player)
