"""Persist and announce the authored first floor of Abyssal Realm."""

from sqlite3 import IntegrityError

from pwm.game.global_inventory import spend_material
from pwm.protocol.global_wire import blob, integer

SYNC = 10606
FIRST_LAYER = 1
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_abyssal_first_floors (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        event_id INTEGER NOT NULL
    )
"""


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
    return (
        database.execute(
            """
            SELECT 1 FROM global_abyssal_first_floors
            WHERE character_id=? AND scene_class=? AND scene_instance=? AND event_id=?
            """,
            (role_id, room.class_id, room.instance, room.abyssal_event_id),
        ).fetchone()
        is not None
    )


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
        write = database.execute(
            """
            INSERT INTO global_abyssal_first_floors (character_id, scene_class, scene_instance, event_id)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(character_id) DO UPDATE SET
                scene_class=excluded.scene_class, scene_instance=excluded.scene_instance, event_id=excluded.event_id
            """,
            (role_id, room.class_id, room.instance, room.abyssal_event_id),
        )
        if write.rowcount != 1:
            raise IntegrityError("Could not save the opened Abyssal floor")
    return slots


def snapshot(event_id, *, active):
    """Encode the first-floor snapshot with independent active and explored state.

    Args:
        event_id: Saved event for the first floor, or None before admission.
        active: Whether the character is currently in that floor.

    Returns:
        The encoded Abyssal snapshot payload.
    """
    payload = integer(1, 0) + integer(2, FIRST_LAYER if active else 0) + integer(3, 0)
    if event_id is not None:
        payload += blob(4, integer(1, FIRST_LAYER) + integer(2, event_id))
    return payload + b"".join(integer(field, 0) for field in range(5, 10))
