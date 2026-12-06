"""Plain-text personal chat packets for the Global 1.799.0 client."""

from global_wire import blob, integer, scalar_fields


SEND_PERSONAL_CHAT = 10371
RECEIVE_PERSONAL_CHAT = 10557
PERSONAL_CHAT_REQUEST_FIELDS = {1: 2, 2: 0, 5: 0}
INT32_LIMIT = 2**31
UINT64_LIMIT = 2**64


def personal_chat_request(payload):
    """Return the recipient GUID, text, and optional requested frame style."""
    try:
        fields = list(scalar_fields(payload, wire_types=PERSONAL_CHAT_REQUEST_FIELDS))
        values = dict(fields)
        content = values.get(1, b"").decode("utf-8")
    except (IndexError, ValueError):
        return None
    recipient = values.get(2)
    if len(fields) != len(values) or not recipient or not content:
        return None
    style = values.get(5)
    if style is not None and style >= INT32_LIMIT:
        style -= UINT64_LIMIT
        if style < -INT32_LIMIT:
            return None
    return recipient, content, style


def personal_chat_delivery(sender, recipient, content, *, world_name=None, frame_style=None):
    """Encode a delivered message with the server's sender and recipient records."""
    if not content or any(not 0 < role["id"] < UINT64_LIMIT for role in (sender, recipient)):
        raise ValueError("Personal chat requires text and two valid role GUIDs")
    if frame_style is not None and not -INT32_LIMIT <= frame_style < INT32_LIMIT:
        raise ValueError("Personal chat frame style must fit in an int32")

    payload = integer(1, sender["id"]) + blob(2, sender["name"].encode("utf-8"))
    if world_name is not None:
        payload += blob(3, world_name.encode("utf-8"))
    payload += integer(4, sender["profession"]) + integer(5, sender["sex"])
    payload += integer(11, recipient["id"]) + blob(12, recipient["name"].encode("utf-8"))
    payload += blob(21, content.encode("utf-8"))
    if frame_style is not None:
        payload += integer(25, frame_style)
    return payload
