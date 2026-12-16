"""One temporary chat frame for the opt-in local World profile."""

from pwm.protocol.catalog import command_type, single_values

SET_CHAT_FRAME = 11124
SYNC_CHAT_FRAME = 10767
OPEN_CHAT_FRAME = 396
CHAT_FRAME_ITEM = 142201
DEFAULT_STYLE = 1
UNLOCKED_STYLE = 3
FRAME_SECONDS = 604_800
FRAME_SLOTS = 64
CHAT_FRAME_SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS global_chat_frames (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        expires_at INTEGER NOT NULL CHECK (expires_at > 0),
        style INTEGER NOT NULL CHECK (style IN ({DEFAULT_STYLE}, {UNLOCKED_STYLE}))
    )
"""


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
    row = database.execute(
        "SELECT style, expires_at FROM global_chat_frames WHERE character_id = ?", (role_id,)
    ).fetchone()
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
    grant = database.execute(
        """
        INSERT INTO global_chat_frames (character_id, expires_at, style) VALUES (?, ?, ?)
        ON CONFLICT (character_id) DO UPDATE SET expires_at = excluded.expires_at, style = excluded.style
        WHERE global_chat_frames.expires_at <= ?
    """,
        (role_id, expires, DEFAULT_STYLE, now),
    )
    return expires if grant.rowcount == 1 else None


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
    return (
        database.execute("UPDATE global_chat_frames SET style = ? WHERE character_id = ?", (style, role_id)).rowcount
        == 1
    )
