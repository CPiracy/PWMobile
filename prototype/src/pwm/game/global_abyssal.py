"""Persist Abyssal admissions and report verified layer progress."""

from pwm.db import floors
from pwm.game.global_inventory import spend_material
from pwm.protocol.catalog import command_type

ENTER = 12052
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


def cleared_floors(track, health):
    """Count successive cleared layers from the first up to the first living boss."""
    return next((index for index, (boss, _) in enumerate(track) if health.get(boss) != 0), len(track))


def validate_track(room, targets, missions):
    """Ensure every logical layer has its own persistent, sequential opponent."""
    if room.abyssal_entry_mission not in missions:
        raise ValueError(f"Abyssal route {room.class_id} lacks its entry receipt")
    predecessor = ()
    for layer, (boss, _) in enumerate(room.abyssal_stages, 1):
        target = targets.get((room.class_id, boss))
        if target is None or target.shared_respawn_ms is not None or target.requires_defeated != predecessor:
            raise ValueError(f"Abyssal layer {layer} needs its own ordered opponent")
        predecessor = (boss,)


def snapshot(event_id, *, active, floor=FIRST_LAYER, cleared=0, events=()):
    """Encode the first-floor snapshot with independent active and explored state.

    Args:
        event_id: Saved event for the first floor, or None before admission.
        active: Whether the character is currently in that floor.

    Returns:
        The encoded Abyssal snapshot payload.
    """
    snapshot = command_type(SYNC)(f1=0, f2=floor if active else 0, f3=cleared, f5=0, f6=0, f7=0, f8=False, f9=0)
    if event_id is not None:
        for index, event in enumerate(events or (event_id,), FIRST_LAYER):
            snapshot.f4.add(f1=index, f2=event)
    return snapshot.SerializeToString()
