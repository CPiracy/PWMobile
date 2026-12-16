"""Persist friendships, private chat blocks, and local inbox messages."""

import json
import re
from base64 import b64decode, b64encode

from pwm.db import friends
from pwm.db.friends import blocked_chat_recipient_ids as blocked_chat_recipient_ids
from pwm.db.friends import blocked_chat_sender_ids as blocked_chat_sender_ids
from pwm.db.friends import blocks_private_chat as blocks_private_chat
from pwm.db.roles import account_for_role
from pwm.game.local_rules import require

SYNTHETIC_TONES = {
    "low-tone": ([112] * 8 + [144] * 8) * 40,
    "high-tone": ([112] * 4 + [144] * 4) * 80,
}


def validate_pcm_u8(clip):
    """Return decoded canonical PCM bytes, or raise ValueError for invalid input."""
    if not isinstance(clip, str):
        raise ValueError("PCM clip must be Base64 text")
    try:
        pcm = b64decode(clip, validate=True)
    except ValueError as error:
        raise ValueError("PCM clip must be valid Base64") from error
    if not 0 < len(pcm) <= 8_000 or b64encode(pcm).decode("ascii") != clip:
        raise ValueError("PCM clip must contain 1 to 8000 canonical bytes")
    return pcm


def initialize(database):
    """Create the friendship, private chat block, and inbox tables.

    Args:
        database: SQLite connection used to initialize the local world.
    """
    database.executescript(friends.SCHEMA)
    with database:
        database.execute("BEGIN IMMEDIATE")
        if not any(row[1] == "audio" for row in database.execute("PRAGMA table_info(local_friend_messages)")):
            database.execute("ALTER TABLE local_friend_messages ADD COLUMN audio TEXT")


def snapshot(database, character_id):
    """List relationships involving the selected character and their private blocks.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: ID of the character whose relationships are requested.

    Returns:
        Friend, incoming invitation, outgoing invitation, and blocked character lists.
    """
    result = {"friends": [], "incoming": [], "outgoing": []}
    for row in friends.relationships(database, character_id):
        direction = "outgoing" if row["sender_id"] == character_id else "incoming"
        result["friends" if row["accepted"] else direction].append({"id": row["id"], "name": row["name"]})
    result["blocked"] = [dict(row) for row in friends.blocked_characters(database, character_id)]
    return result


def inbox(database, character_id):
    """Return up to 64 recent messages addressed to the selected character.

    Args:
        database: SQLite connection in the caller's read transaction.
        character_id: Local recipient whose inbox is being read.

    Returns:
        Messages from unblocked senders, in delivery order.
    """
    rows = friends.inbox(database, character_id)
    return [
        {
            "id": row["id"],
            "author": {"id": row["sender_id"], "name": row["name"]},
            **({"audio": json.loads(row["audio"])} if row["audio"] is not None else {"text": row["text"]}),
        }
        for row in reversed(rows)
    ]


def send_message(database, character_id, body):
    """Save one addressed message or return its existing receipt.

    The selected sender can recover an exact receipt after friendship or
    blocking changes. Current delivery rules apply to new messages.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Authenticated sender's selected character.
        body: Recipient and request IDs with text, a sample ID, or a PCM clip.

    Returns:
        The stored message identifier.

    Raises:
        local_rules.RuleError: The request, friendship or recipient prevents sending.
        IntegrityError: A new message was not written.
    """
    recipient_id, raw, request_id = body.get("recipient_id"), body.get("text"), body.get("request_id")
    text = raw.strip() if isinstance(raw, str) else ""
    sample_id = body.get("sample_id")
    valid_text = body.keys() == {"recipient_id", "text", "request_id"} and 1 <= len(text) <= 256 and text.isprintable()
    valid_sample = (
        body.keys() == {"recipient_id", "sample_id", "request_id"}
        and isinstance(sample_id, str)
        and sample_id in SYNTHETIC_TONES
    )
    clip = body.get("pcm_u8")
    valid_clip = body.keys() == {"recipient_id", "request_id", "pcm_u8"} and isinstance(clip, str)
    if valid_clip:
        try:
            validate_pcm_u8(clip)
        except ValueError:
            valid_clip = False
    require(
        (valid_text or valid_sample or valid_clip)
        and type(recipient_id) is int
        and 0 < recipient_id < 2**63
        and recipient_id != character_id
        and isinstance(request_id, str)
        and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", request_id),
        "invalid_friend_message",
        400,
    )
    previous = friends.receipt(database, character_id, request_id)
    if previous is not None:
        stored = json.loads(previous["audio"]) if previous["audio"] is not None else {}
        require(
            (previous["recipient_id"], previous["text"], stored.get("sample_id"), stored.get("pcm_u8"))
            == (recipient_id, text, sample_id, clip),
            "request_id_reused",
        )
        return {"id": previous["id"]}
    first, second = sorted((character_id, recipient_id))
    require(
        friends.confirmed(database, first, second) and not blocks_private_chat(database, recipient_id, character_id),
        "friend_message_unavailable",
        403,
    )
    audio = None
    if valid_sample:
        audio = json.dumps({"sample_id": sample_id, "sample_rate_hz": 8_000, "samples": SYNTHETIC_TONES[sample_id]})
    elif valid_clip:
        audio = json.dumps({"pcm_u8": clip, "sample_rate_hz": 8_000})
    message_id = friends.save_message(database, character_id, recipient_id, request_id, text, audio)
    return {"id": message_id}


def apply(database, character_id, account_id, body, *, confirmed_removal_only=False):
    """Change a friendship or an incoming private chat block for the selected character.

    Block requests without a world scope apply to local characters.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: ID of the acting character.
        account_id: Account that owns the acting character.
        body: JSON object containing an action and the target character ID.
        confirmed_removal_only: Whether removal requires an accepted friendship.

    Raises:
        local_rules.RuleError: The action, target, or relationship is invalid.
    """
    action, target = body.get("action"), body.get("target")
    require(action in ("invite", "accept", "remove", "block", "unblock"), "invalid_friend_action", 400)
    require(action not in ("block", "unblock") or "world_id" not in body, "unsupported_chat_block_scope", 400)
    require(type(target) is int and 0 < target < 2**63 and target != character_id, "invalid_friend_target", 400)
    if action in ("block", "unblock"):
        if action == "block":
            require(account_for_role(database, target) is not None, "character_not_found", 404)
        friends.set_block(database, character_id, target, action == "block")
        return
    first, second = sorted((character_id, target))
    if action == "invite":
        owner = account_for_role(database, target)
        require(owner is not None and owner != account_id, "character_not_found", 404)
        require(friends.invite(database, first, second, character_id), "friendship_exists", 409)
        return
    if action == "accept":
        changed = friends.respond(database, first, second, target, accept=True)
    else:
        changed = friends.remove(database, first, second, confirmed_only=confirmed_removal_only)
    require(changed, "friendship_not_found", 404)


def decline(database, recipient_id, sender_id):
    """Delete an unaccepted application addressed to the acting character.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        recipient_id: ID of the character declining the application.
        sender_id: ID of the character who sent the application.

    Raises:
        local_rules.RuleError: No matching pending application was deleted.
    """
    first, second = sorted((recipient_id, sender_id))
    require(friends.respond(database, first, second, sender_id, accept=False), "friendship_not_found", 404)
