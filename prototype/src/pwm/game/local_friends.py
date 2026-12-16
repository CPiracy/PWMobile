"""Persist friendships, private chat blocks, and local inbox messages."""

import json
import re
from base64 import b64decode, b64encode
from sqlite3 import IntegrityError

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
    database.executescript("""
        CREATE TABLE IF NOT EXISTS local_friendships (
            first_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            second_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            sender_id INTEGER NOT NULL CHECK (sender_id IN (first_id, second_id)),
            accepted INTEGER NOT NULL DEFAULT 0 CHECK (accepted IN (0, 1)),
            PRIMARY KEY (first_id, second_id),
            CHECK (first_id < second_id)
        );
        CREATE INDEX IF NOT EXISTS local_friendships_by_second ON local_friendships (second_id);
        CREATE TABLE IF NOT EXISTS local_chat_blocks (
            recipient_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            sender_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            PRIMARY KEY (recipient_id, sender_id),
            CHECK (recipient_id <> sender_id)
        );
        CREATE INDEX IF NOT EXISTS local_chat_blocks_by_sender ON local_chat_blocks (sender_id);
        CREATE TABLE IF NOT EXISTS local_friend_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            recipient_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            request_id TEXT NOT NULL,
            text TEXT NOT NULL,
            audio TEXT,
            UNIQUE (sender_id, request_id)
        );
        CREATE INDEX IF NOT EXISTS friend_inbox_by_role ON local_friend_messages (recipient_id, id);
    """)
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
    for row in database.execute(
        """
        SELECT other.id, other.name, link.sender_id, link.accepted
        FROM local_friendships AS link
        JOIN characters AS other ON other.id = CASE
            WHEN link.first_id = :character THEN link.second_id ELSE link.first_id
        END
        WHERE link.first_id = :character OR link.second_id = :character
        ORDER BY other.id
    """,
        {"character": character_id},
    ):
        direction = "outgoing" if row["sender_id"] == character_id else "incoming"
        result["friends" if row["accepted"] else direction].append({"id": row["id"], "name": row["name"]})
    result["blocked"] = [
        dict(row)
        for row in database.execute(
            """
        SELECT other.id, other.name
        FROM local_chat_blocks AS block
        JOIN characters AS other ON other.id = block.sender_id
        WHERE block.recipient_id = ?
        ORDER BY other.id
    """,
            (character_id,),
        )
    ]
    return result


def blocked_chat_sender_ids(database, recipient_id):
    """Return authors whose messages the recipient has chosen to hide.

    Args:
        database: SQLite connection to the local world.
        recipient_id: Identifier of the character reading chat.
    Returns:
        The set of blocked sender IDs.
    """
    return {
        row[0]
        for row in database.execute(
            "SELECT sender_id FROM local_chat_blocks WHERE recipient_id = ?",
            (recipient_id,),
        )
    }


def blocked_chat_recipient_ids(database, sender_id):
    """Find recipients who have hidden messages from the specified author.

    Args:
        database: SQLite connection in the caller's read transaction.
        sender_id: Character publishing a message.

    Returns:
        The character IDs that have blocked the author.
    """
    return {
        row[0]
        for row in database.execute(
            "SELECT recipient_id FROM local_chat_blocks WHERE sender_id = ?",
            (sender_id,),
        )
    }


def blocks_private_chat(database, recipient_id, sender_id):
    """Check whether the recipient blocks private messages from the sender.

    Args:
        database: SQLite connection to the local world.
        recipient_id: Identifier of the addressed character.
        sender_id: Identifier of the character sending the message.

    Returns:
        True when the recipient has blocked the sender.
    """
    return (
        database.execute(
            """
        SELECT 1 FROM local_chat_blocks WHERE recipient_id = ? AND sender_id = ?
    """,
            (recipient_id, sender_id),
        ).fetchone()
        is not None
    )


def inbox(database, character_id):
    """Return up to 64 recent messages addressed to the selected character.

    Args:
        database: SQLite connection in the caller's read transaction.
        character_id: Local recipient whose inbox is being read.

    Returns:
        Messages from unblocked senders, in delivery order.
    """
    rows = database.execute(
        """
        SELECT message.id, sender.id AS sender_id, sender.name, message.text, message.audio
        FROM local_friend_messages AS message JOIN characters AS sender ON sender.id = message.sender_id
        WHERE message.recipient_id = ? AND NOT EXISTS (
            SELECT 1 FROM local_chat_blocks
            WHERE recipient_id = message.recipient_id AND sender_id = message.sender_id
        )
        ORDER BY message.id DESC LIMIT 64
    """,
        (character_id,),
    ).fetchall()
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
    previous = database.execute(
        """
        SELECT id, recipient_id, text, audio FROM local_friend_messages WHERE sender_id = ? AND request_id = ?
    """,
        (character_id, request_id),
    ).fetchone()
    if previous is not None:
        stored = json.loads(previous["audio"]) if previous["audio"] is not None else {}
        require(
            (previous["recipient_id"], previous["text"], stored.get("sample_id"), stored.get("pcm_u8"))
            == (recipient_id, text, sample_id, clip),
            "request_id_reused",
        )
        return {"id": previous["id"]}
    first, second = sorted((character_id, recipient_id))
    confirmed = database.execute(
        """
        SELECT 1 FROM local_friendships WHERE first_id = ? AND second_id = ? AND accepted = 1
    """,
        (first, second),
    ).fetchone()
    require(
        confirmed is not None and not blocks_private_chat(database, recipient_id, character_id),
        "friend_message_unavailable",
        403,
    )
    audio = None
    if valid_sample:
        audio = json.dumps({"sample_id": sample_id, "sample_rate_hz": 8_000, "samples": SYNTHETIC_TONES[sample_id]})
    elif valid_clip:
        audio = json.dumps({"pcm_u8": clip, "sample_rate_hz": 8_000})
    saved = database.execute(
        """
        INSERT INTO local_friend_messages (sender_id, recipient_id, request_id, text, audio) VALUES (?, ?, ?, ?, ?)
    """,
        (character_id, recipient_id, request_id, text, audio),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save friend message")
    return {"id": saved.lastrowid}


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
    if action == "block":
        other = database.execute("SELECT 1 FROM characters WHERE id = ?", (target,)).fetchone()
        require(other is not None, "character_not_found", 404)
        database.execute(
            """
            INSERT INTO local_chat_blocks (recipient_id, sender_id) VALUES (?, ?)
            ON CONFLICT (recipient_id, sender_id) DO NOTHING
        """,
            (character_id, target),
        )
        return
    if action == "unblock":
        database.execute(
            "DELETE FROM local_chat_blocks WHERE recipient_id = ? AND sender_id = ?", (character_id, target)
        )
        return
    first, second = sorted((character_id, target))
    if action == "invite":
        other = database.execute(
            "SELECT 1 FROM characters WHERE id = ? AND account_id <> ?", (target, account_id)
        ).fetchone()
        require(other is not None, "character_not_found", 404)
        inserted = database.execute(
            """
            INSERT INTO local_friendships (first_id, second_id, sender_id) VALUES (?, ?, ?)
            ON CONFLICT (first_id, second_id) DO NOTHING
        """,
            (first, second, character_id),
        )
        require(inserted.rowcount == 1, "friendship_exists", 409)
        return
    if action == "accept":
        changed = database.execute(
            """
            UPDATE local_friendships SET accepted = 1
            WHERE first_id = ? AND second_id = ? AND sender_id = ? AND accepted = 0
        """,
            (first, second, target),
        )
    else:
        changed = database.execute(
            """
            DELETE FROM local_friendships WHERE first_id = ? AND second_id = ?
            AND (accepted = 1 OR ? = 0)
        """,
            (first, second, confirmed_removal_only),
        )
    require(changed.rowcount == 1, "friendship_not_found", 404)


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
    deleted = database.execute(
        """
        DELETE FROM local_friendships
        WHERE first_id = ? AND second_id = ? AND sender_id = ? AND accepted = 0
    """,
        (first, second, sender_id),
    )
    require(deleted.rowcount == 1, "friendship_not_found", 404)
