"""Announce the Normal Tower window and track authored first-floor admissions."""

from pwm.db import floors
from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import command_type

CHALLENGE = 12497
SYNC = 12628
OPEN_FIELD = 499
FUNCTIONS = (83, 84)
SCENE = 242
MIN_LEVEL = 27
FIRST_FLOOR = 1
DAILY_ATTEMPTS = 10

SCHEMA = floors.HEAVENFALL_SCHEMA


def snapshot(database, role_id, now):
    """Encode the available floor and the role's remaining attempts for this world day."""
    remaining = max(0, DAILY_ATTEMPTS - floors.used(database, role_id, world_day(now)))
    return command_type(SYNC)(f1=FIRST_FLOOR, f2=remaining).SerializeToString()


def admit(database, role_id, now):
    """Reserve one attempt in the caller's transaction for arrival at the first floor."""
    return floors.reserve(database, role_id, world_day(now), DAILY_ATTEMPTS)
