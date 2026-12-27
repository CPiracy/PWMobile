"""Announce the Normal Tower window and track independent runs."""

from pwm.db import floors
from pwm.db.query import run_ddl
from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import command_type

CHALLENGE = 12497
NEXT_FLOOR = 12593
NEXT_RESULT = 10437
FIGHT_RESULT = 10761
SYNC = 12628
OPEN_FIELD = 499
FUNCTIONS = (83, 84)
SCENE = 242
MIN_LEVEL = 27
FIRST_FLOOR = 1
DAILY_ATTEMPTS = 10

SCHEMA = floors.HEAVENFALL_SCHEMA


def ensure_stages(database):
    """Prepare saved progression for profiles with multiple tower floors."""
    run_ddl(database, floors.HEAVENFALL_STAGE_SCHEMA)


def selected_floor(database, role_id):
    """Read the selected floor for the actor's admitted run."""
    return floors.heavenfall_stage(database, role_id)


def reset_floor(database, role_id):
    """Begin a newly charged run on the first floor."""
    floors.set_heavenfall_stage(database, role_id, FIRST_FLOOR)


def current_floor(bosses, health):
    """Report the earliest undefeated floor in this run."""
    return next((floor for floor, boss in enumerate(bosses, 1) if health.get(boss) != 0), len(bosses) or FIRST_FLOOR)


def validate_bosses(scene, targets):
    """Check that the tower's independent bosses appear in floor order."""
    for index, boss in enumerate(scene.heavenfall_bosses):
        target = targets.get((scene.class_id, boss))
        predecessors = scene.heavenfall_bosses[index - 1 : index] if index else ()
        if (
            target is None
            or target.requires_mission is not None
            or target.shared_respawn_ms is not None
            or target.requires_defeated != predecessors
        ):
            raise ValueError(f"Heavenfall floor {index + 1} needs its own ordered private boss")


def advance(database, role_id, bosses, health, requested):
    """Select one newly unlocked floor without spending a new attempt."""
    active = selected_floor(database, role_id)
    if requested != active + 1 or requested != current_floor(bosses, health):
        return False
    floors.set_heavenfall_stage(database, role_id, requested)
    return True


def victory(database, role_id, now):
    """Notify the client that the selected floor's actual opponent fell."""
    attempts = max(0, DAILY_ATTEMPTS - floors.used(database, role_id, world_day(now)))
    floor = selected_floor(database, role_id)
    return command_type(FIGHT_RESULT)(f1=1, f2=1, f4=attempts, f6=floor).SerializeToString()


def snapshot(database, role_id, now, floor=FIRST_FLOOR):
    """Encode the available floor and the role's remaining attempts for this world day."""
    remaining = max(0, DAILY_ATTEMPTS - floors.used(database, role_id, world_day(now)))
    return command_type(SYNC)(f1=floor, f2=remaining).SerializeToString()


def admit(database, role_id, now):
    """Reserve one attempt in the caller's transaction for arrival at the first floor."""
    return floors.reserve(database, role_id, world_day(now), DAILY_ATTEMPTS)
