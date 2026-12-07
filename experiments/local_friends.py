"""Persist friendships and private chat blocks for the local world."""

from local_rules import require


def initialize(database):
    """Create the friendship and private chat block tables.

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
    """)


def snapshot(database, character_id):
    """List relationships involving the selected character and their private blocks.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: ID of the character whose relationships are requested.

    Returns:
        Friend, incoming invitation, outgoing invitation, and blocked character lists.
    """
    result = {"friends": [], "incoming": [], "outgoing": []}
    for row in database.execute("""
        SELECT other.id, other.name, link.sender_id, link.accepted
        FROM local_friendships AS link
        JOIN characters AS other ON other.id = CASE
            WHEN link.first_id = :character THEN link.second_id ELSE link.first_id
        END
        WHERE link.first_id = :character OR link.second_id = :character
        ORDER BY other.id
    """, {"character": character_id}):
        direction = "outgoing" if row["sender_id"] == character_id else "incoming"
        result["friends" if row["accepted"] else direction].append({"id": row["id"], "name": row["name"]})
    result["blocked"] = [dict(row) for row in database.execute("""
        SELECT other.id, other.name
        FROM local_chat_blocks AS block
        JOIN characters AS other ON other.id = block.sender_id
        WHERE block.recipient_id = ?
        ORDER BY other.id
    """, (character_id,))]
    return result


def blocks_private_chat(database, recipient_id, sender_id):
    """Check whether the recipient blocks private messages from the sender.

    Args:
        database: SQLite connection to the local world.
        recipient_id: Identifier of the addressed character.
        sender_id: Identifier of the character sending the message.

    Returns:
        True when the recipient has blocked the sender.
    """
    return database.execute("""
        SELECT 1 FROM local_chat_blocks WHERE recipient_id = ? AND sender_id = ?
    """, (recipient_id, sender_id)).fetchone() is not None


def apply(database, character_id, account_id, body):
    """Change a friendship or an incoming private chat block for the selected character.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: ID of the acting character.
        account_id: Account that owns the acting character.
        body: JSON object containing an action and the target character ID.

    Raises:
        local_rules.RuleError: The action, target, or relationship is invalid.
    """
    action, target = body.get("action"), body.get("target")
    require(action in ("invite", "accept", "remove", "block", "unblock"), "invalid_friend_action", 400)
    require(type(target) is int and 0 < target < 2**63 and target != character_id, "invalid_friend_target", 400)
    if action == "block":
        other = database.execute("SELECT 1 FROM characters WHERE id = ?", (target,)).fetchone()
        require(other is not None, "character_not_found", 404)
        database.execute("""
            INSERT INTO local_chat_blocks (recipient_id, sender_id) VALUES (?, ?)
            ON CONFLICT (recipient_id, sender_id) DO NOTHING
        """, (character_id, target))
        return
    if action == "unblock":
        database.execute("DELETE FROM local_chat_blocks WHERE recipient_id = ? AND sender_id = ?",
                         (character_id, target))
        return
    first, second = sorted((character_id, target))
    if action == "invite":
        other = database.execute("SELECT 1 FROM characters WHERE id = ? AND account_id <> ?",
                                 (target, account_id)).fetchone()
        require(other is not None, "character_not_found", 404)
        inserted = database.execute("""
            INSERT INTO local_friendships (first_id, second_id, sender_id) VALUES (?, ?, ?)
            ON CONFLICT (first_id, second_id) DO NOTHING
        """, (first, second, character_id))
        require(inserted.rowcount == 1, "friendship_exists", 409)
        return
    if action == "accept":
        changed = database.execute("""
            UPDATE local_friendships SET accepted = 1
            WHERE first_id = ? AND second_id = ? AND sender_id = ? AND accepted = 0
        """, (first, second, target))
    else:
        changed = database.execute("DELETE FROM local_friendships WHERE first_id = ? AND second_id = ?",
                                   (first, second))
    require(changed.rowcount == 1, "friendship_not_found", 404)
