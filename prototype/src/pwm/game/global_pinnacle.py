"""Advertise the authored asynchronous Pinnacle bout through native requests."""

from pwm.db import missions
from pwm.db.roles import owned_role
from pwm.protocol.catalog import command_type

LIST = 11116
CHALLENGE = 12972
PLAYER_DATA = 10065
RESULT = 10575
OPPONENTS = 12790
REQUESTS = (LIST, CHALLENGE)


def handle(handler, message, decoded, quest):
    """Advertise or admit the same checked opponent for an active tutorial."""
    server, role_id = handler.server, handler.role_id
    if (
        decoded is None
        or role_id is None
        or not handler.scene_acknowledged
        or handler.role_selection_pending
        or handler.scene.class_id != quest.copy_source_scene_class
        or server.active_handler(handler.account, role_id) is not handler
    ):
        return
    copy = quest.copy_scene
    with server.world.transaction() as db:
        role = owned_role(db, handler.account.id, role_id)
        eligible = (
            role is not None
            and role["hp"] > 0
            and copy.admits(db, role)
            and quest.prerequisite_met(db, role_id)
            and missions.mission_stage(db, role_id, quest.mission_id) == missions.ACCEPTED
        )
    (opponent,) = copy.defeat_targets
    if message == LIST:
        handler.reply(PLAYER_DATA, command_type(PLAYER_DATA)(f1=int(eligible), f3=1, f4=1, f5=1))
        if eligible:
            room = server.scenes[copy.scene_class]
            actor = next(actor for actor in room.npcs if actor.server_id == opponent)
            handler.reply(
                OPPONENTS,
                command_type(OPPONENTS)(
                    f1=1,
                    f2=[actor.level],
                    f3=[copy.encounter.opponent_profession],
                    f4=[server.combat_targets[(room.class_id, opponent)].hp],
                    f5=[copy.encounter.opponent_name],
                    f6=[1],
                    f7=[opponent],
                    f8=[0],
                ),
            )
        return
    if eligible and decoded.f1 == opponent and decoded.f2 == 1 and not decoded.f3:
        handler.enter_mission_copy_scene(quest.mission_id, pinnacle=True)


def result_packet(won):
    """Supply the local bout outcome with the unchanged training rank."""
    return command_type(RESULT)(f1=0, f2=int(not won), f3=1, f4=0, f5=0, f6=0, f7=0)
