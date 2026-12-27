"""Validate and resolve ordered transitions between owned story copies."""

from dataclasses import replace

from pwm.db import missions


def private_transfers(scenes, quests):
    """Index the confirmed mission that can open each nested personal scene."""
    transfers = {}
    for quest in quests.values():
        destination = scenes.get(quest.enter_scene_on_turn_in)
        if destination is None or not destination.arrival_only:
            continue
        source = scenes.get(quest.scene_class)
        if (
            source is None
            or not source.arrival_only
            or quest.arrival_route is None
            or destination.exit_to != source.class_id
            or destination.class_id in transfers
            or not source.accepts_entry_position(destination.exit_position or source.spawn, source.ground_profile)
        ):
            raise ValueError("A private passage requires one qualified source and a checked return")
        transfers[destination.class_id] = quest
    return transfers


def entrance_to_resume(game, quest, current_scene):
    """Find a paid passage request or its active objective at the local entrance."""
    if quest is None:
        return None
    direct = game.arrival_transfers.get(quest.enter_scene_on_turn_in)
    if direct is quest and quest.scene_class == current_scene:
        return quest
    entrance = game.arrival_transfers.get(quest.scene_class)
    if entrance is not None and quest.arrival_route == entrance.mission_id and entrance.scene_class == current_scene:
        return entrance
    return None


def resume_allowed(game, database, role, quest):
    """Require the character's original paid passage and its current fixed contact."""
    source = replace(game.scenes[quest.scene_class], instance=role["id"])
    area = quest.action if quest.requires_interaction else quest.turn_in_npc.area
    return (
        missions.mission_stage(database, role["id"], quest.mission_id) == missions.TURNED_IN
        and game.private_arrival_role(database, role, quest, source)
        and source.reaches_objective(tuple(role[axis] for axis in "xyz"), area)
    )


def return_candidate(game, database, role, destination):
    """Recover the parent's own receipt when explicitly leaving its child copy."""
    child = game.scenes.get(role["scene_class"])
    if (
        child is None
        or child.exit_to != destination.class_id
        or child.class_id not in game.arrival_transfers
        or not game.can_restore_arrival(database, role, child)
    ):
        return role
    return dict(role, scene_class=destination.class_id, scene_instance=role["id"])
