"""One temporary chat frame for the opt-in local World profile."""

from pwm.db import chat_frames as store
from pwm.db.chat_frames import CHAT_FRAME_SCHEMA as CHAT_FRAME_SCHEMA
from pwm.db.chat_frames import DEFAULT_STYLE, UNLOCKED_STYLE
from pwm.protocol.catalog import command_type, single_values

SET_CHAT_FRAME = 11124
SYNC_CHAT_FRAME = 10767
OPEN_CHAT_FRAME = 396
CHAT_FRAME_ITEM = 142201
FRAME_SECONDS = 604_800
FRAME_SLOTS = 64


def request_chat_frame_style(payload, *, decoded=None):
    """Return the supported style from a single-field request, or None.

    Args:
        payload: Encoded frame selection request.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested style ID or None for an unsupported request.
    """
    fields = single_values(SET_CHAT_FRAME, payload, decoded=decoded)
    if fields and fields.keys() == {1} and fields[1] in (DEFAULT_STYLE, UNLOCKED_STYLE):
        return fields[1]
    return None


def server_chat_frame_info(style, expires=None, *, newly_unlocked=False):
    """Encode a changed selection or a full positional entitlement list.

    The client overwrites only the slots it receives, so include every slot
    in a full update to clear state left from a previous role.

    Args:
        style: The currently effective style ID.
        expires: The third slot's wire value, or None for a selection change.
        newly_unlocked: Refresh the open style list after a successful grant.

    Returns:
        The encoded synchronization payload.
    """
    packet = command_type(SYNC_CHAT_FRAME)(f1=int(expires is None), f2=style)
    if expires is not None:
        packet.f3.extend([-1, 0, expires] + [0] * (FRAME_SLOTS - 3))
        if newly_unlocked:
            packet.f4 = True
    return packet.SerializeToString()


def load_chat_frame(database, role_id, now):
    """Read the effective selection and third slot for the supplied time.

    Args:
        database: Connection used to look up the role's entitlement.
        role_id: Current character ID.
        now: Current Unix time in seconds.

    Returns:
        The effective style and the expiry, 0 for locked or -2 for expired.
    """
    row = store.entitlement(database, role_id)
    if row is None:
        return DEFAULT_STYLE, 0
    style, expires = row
    return (style, expires) if expires > now else (DEFAULT_STYLE, -2)


def grant_chat_frame(database, role_id, now):
    """Grant a fresh entitlement in the caller's backpack transaction.

    Args:
        database: Connection with an open write transaction.
        role_id: Character receiving the entitlement.
        now: Current Unix time in seconds.

    Returns:
        The expiry in Unix seconds or None if no entitlement changed.
    """
    expires = now + FRAME_SECONDS
    return expires if store.grant(database, role_id, expires, now) else None


def select_chat_frame(database, role_id, style, now):
    """Save a supported style only when the character can wear it.

    Args:
        database: Connection with an open write transaction.
        role_id: Character selecting the frame.
        style: Style ID from a validated request.
        now: Current Unix time in seconds.

    Returns:
        Whether the selection was accepted.
    """
    _, expires = load_chat_frame(database, role_id, now)
    if style == UNLOCKED_STYLE and expires <= 0:
        return False
    if expires == 0:
        return True
    return store.set_style(database, role_id, style)
