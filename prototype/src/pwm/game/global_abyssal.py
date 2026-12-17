"""Persist and announce the authored first floor of Abyssal Realm."""

from pwm.db import floors
from pwm.game.global_inventory import spend_material
from pwm.protocol.catalog import command_type

SYNC = 10606
FIRST_LAYER = 1
SCHEMA = floors.ABYSSAL_SCHEMA


def explored(database, role_id, room):
    """Return whether the role explored this specific configured floor.

    Args:
        database: World connection.
        role_id: Current character.
        room: Configured room, or None when no floor is available.

    Returns:
        Whether the current assignment matches the saved event.
    """
    if room is None or room.abyssal_event_id is None:
        return False
    return floors.explored(database, role_id, room.class_id, room.instance, room.abyssal_event_id)


def admit(database, role_id, room):
    """Open the configured event and pay for its first admission together.

    Args:
        database: Existing write transaction that will save the arrival.
        role_id: Character entering the floor.
        room: Resolved destination with a configured backpack key.

    Returns:
        Updated backpack slots, an empty mapping for a free repeat, or None
        when the required key is absent.

    Raises:
        IntegrityError: A validated item or event write was rejected.
    """
    if explored(database, role_id, room):
        return {}
    slots = spend_material(database, role_id, room.abyssal_ticket_item, 1)
    if slots is not None and room.abyssal_event_id is not None:
        floors.open_floor(database, role_id, room.class_id, room.instance, room.abyssal_event_id)
    return slots


def snapshot(event_id, *, active):
    """Encode the first-floor snapshot with independent active and explored state.

    Args:
        event_id: Saved event for the first floor, or None before admission.
        active: Whether the character is currently in that floor.

    Returns:
        The encoded Abyssal snapshot payload.
    """
    snapshot = command_type(SYNC)(f1=0, f2=FIRST_LAYER if active else 0, f3=0, f5=0, f6=0, f7=0, f8=False, f9=0)
    if event_id is not None:
        snapshot.f4.add(f1=FIRST_LAYER, f2=event_id)
    return snapshot.SerializeToString()
