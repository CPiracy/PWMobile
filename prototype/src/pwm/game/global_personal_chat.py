"""Plain-text personal chat packets for the Global 1.799.0 client."""

from pwm.protocol.catalog import command_type, single_values

SEND_PERSONAL_CHAT = 10371
RECEIVE_PERSONAL_CHAT = 10557
SEND_WORLD_CHAT = 10879
RECEIVE_WORLD_CHAT = 12560
TELL_CHANNEL = 9
INT32_LIMIT = 2**31
UINT64_LIMIT = 2**64


def personal_chat_request(payload, *, decoded=None):
    """Return the recipient GUID, text, and optional requested frame style."""
    values = single_values(SEND_PERSONAL_CHAT, payload, decoded=decoded)
    if values and values.keys() <= {1, 2, 5} and values.get(1) and values.get(2):
        return values[2], values[1], values.get(5)
    return None


def tell_chat_request(payload, *, values=None):
    """Return the GUID and text from a plain CG_CHAT request on the Tell channel."""
    if values is None:
        values = single_values(SEND_WORLD_CHAT, payload)
    if (
        values
        and values.keys() <= {1, 2, 5, 6, 7, 9}
        and values.get(2) == TELL_CHANNEL
        and values.get(5)
        and values.get(1)
        and values.get(6)
    ):
        return values[5], values[1]
    return None


def chat_actor(role):
    """Return server-owned nested actor fields for GC_CHAT."""
    return {"f1": role["id"], "f2": role["name"], "f3": role["profession"], "f4": role["sex"], "f5": role["level"]}


def chat_delivery(content, channel, sender, *, style=None):
    """Encode the shared server actor and optional frame for a public channel."""
    return command_type(RECEIVE_WORLD_CHAT)(f1=content, f2=channel, f5=chat_actor(sender), f9=style).SerializeToString()


def tell_chat_delivery(sender, recipient, content):
    """Encode a Tell payload with both server-owned actor records."""
    return command_type(RECEIVE_WORLD_CHAT)(
        f1=content, f2=TELL_CHANNEL, f5=chat_actor(sender), f6=chat_actor(recipient)
    ).SerializeToString()


def personal_chat_delivery(sender, recipient, content, *, world_name=None, frame_style=None):
    """Encode a delivered message with the server's sender and recipient records."""
    if not content or any(not 0 < role["id"] < UINT64_LIMIT for role in (sender, recipient)):
        raise ValueError("Personal chat requires text and two valid role GUIDs")
    if frame_style is not None and not -INT32_LIMIT <= frame_style < INT32_LIMIT:
        raise ValueError("Personal chat frame style must fit in an int32")

    return command_type(RECEIVE_PERSONAL_CHAT)(
        f1=sender["id"],
        f2=sender["name"],
        f3=world_name,
        f4=sender["profession"],
        f5=sender["sex"],
        f11=recipient["id"],
        f12=recipient["name"],
        f21=content,
        f25=frame_style,
    ).SerializeToString()
