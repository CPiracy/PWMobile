"""Persist invitations and membership for the local campaign."""

import re
import secrets
import sqlite3

from local_rules import require


MATCH_WAIT_SECONDS = 60
INVITE_SECONDS = 300


def initialize(database):
    database.executescript("""
        CREATE TABLE IF NOT EXISTS parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            leader_id INTEGER NOT NULL REFERENCES characters (id)
        );
        CREATE TABLE IF NOT EXISTS party_members (
            character_id INTEGER PRIMARY KEY REFERENCES characters (id),
            party_id INTEGER NOT NULL REFERENCES parties (id) ON DELETE CASCADE,
            membership_id TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS members_by_party ON party_members (party_id, character_id);
        CREATE TABLE IF NOT EXISTS party_match_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            character_id INTEGER NOT NULL UNIQUE REFERENCES characters (id) ON DELETE CASCADE,
            expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS party_invites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party_id INTEGER NOT NULL REFERENCES parties (id) ON DELETE CASCADE,
            invitee_id INTEGER NOT NULL REFERENCES characters (id),
            expires_at INTEGER NOT NULL,
            UNIQUE (invitee_id, party_id)
        );
    """)
    with database:
        database.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in database.execute("PRAGMA table_info(party_members)")}
        if "membership_id" not in columns:
            database.execute("ALTER TABLE party_members ADD COLUMN membership_id TEXT NOT NULL DEFAULT ''")
            database.execute("UPDATE party_members SET membership_id = lower(hex(randomblob(16)))")
        database.execute("CREATE UNIQUE INDEX IF NOT EXISTS memberships_by_id ON party_members (membership_id)")


def party_for(database, character_id):
    return database.execute("""
        SELECT parties.id, parties.leader_id, party_members.membership_id
        FROM party_members JOIN parties ON parties.id = party_members.party_id
        WHERE party_members.character_id = ?
    """, (character_id,)).fetchone()


def members(database, party_id):
    return database.execute("""
        SELECT characters.id, characters.name
        FROM party_members JOIN characters ON characters.id = party_members.character_id
        WHERE party_members.party_id = ? ORDER BY characters.id
    """, (party_id,)).fetchall()


def snapshot(database, character_id, now):
    """Return membership and active invitations visible to the selected character.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Character whose party is being viewed.
        now: Current Unix time in seconds.

    Returns:
        Party membership and incoming invitations, plus outgoing invitations
        when the character is the party leader.
    """
    party = party_for(database, character_id)
    invitations = database.execute("""
        SELECT party_invites.id, party_invites.party_id, parties.leader_id, party_invites.expires_at
        FROM party_invites JOIN parties ON parties.id = party_invites.party_id
        WHERE party_invites.invitee_id = ? AND party_invites.expires_at > ?
        ORDER BY party_invites.id
    """, (character_id, now))
    result = {"party": None, "invitations": [dict(row) for row in invitations]}
    if party is not None:
        party = dict(party)
        result["membership_id"] = party.pop("membership_id")
        result["party"] = {**party, "members": [dict(row) for row in members(database, party["id"])]}
        if party["leader_id"] == character_id:
            result["outgoing_invitations"] = [dict(row) for row in database.execute("""
                SELECT id, invitee_id, expires_at FROM party_invites
                WHERE party_id = ? AND expires_at > ?
                ORDER BY id
            """, (party["id"], now))]
    return result


def join(database, character_id, party_id):
    """Save membership before removing the character's matchmaking entry.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Character becoming a party member.
        party_id: Party that the character joins.

    Raises:
        sqlite3.IntegrityError: The membership was not written.
    """
    joined = database.execute("""
        INSERT INTO party_members (character_id, party_id, membership_id) VALUES (?, ?, ?)
    """, (character_id, party_id, secrets.token_hex(16)))
    if joined.rowcount != 1:
        raise sqlite3.IntegrityError("Could not save party membership")
    database.execute("DELETE FROM party_match_queue WHERE character_id = ?", (character_id,))


def create(database, leader_id):
    party_id = database.execute("INSERT INTO parties (leader_id) VALUES (?)", (leader_id,)).lastrowid
    join(database, leader_id, party_id)
    database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (leader_id,))
    return party_id


def update_matchmaking(database, character_id, account_id, now, body):
    """Apply a request to join or leave the local party queue.

    Run inside a write transaction so a queued role can form only one
    party, even when several compatible roles join at once. Successful
    membership removes queue entries for both roles through the normal join.

    Args:
        database: Campaign connection with an active write transaction.
        character_id: Selected role whose queue entry may be changed.
        account_id: Role owner, excluded when looking for a partner.
        now: Current time in epoch seconds.
        body: JSON object with a join or cancel action.

    Raises:
        RuleError: The action or request fields are invalid.
    """
    action = body.get("action")
    require(body.keys() == {"action"} and action in ("join", "cancel"),
            "invalid_matchmaking_request", 400)
    if action == "cancel":
        database.execute("DELETE FROM party_match_queue WHERE character_id = ?", (character_id,))
        return
    if party_for(database, character_id) is not None:
        return
    entry = database.execute(
        "SELECT expires_at FROM party_match_queue WHERE character_id = ?", (character_id,),
    ).fetchone()
    if entry is not None and entry["expires_at"] > now:
        return
    partner = database.execute("""
        SELECT queue.character_id FROM party_match_queue AS queue
        JOIN characters ON characters.id = queue.character_id
        WHERE queue.expires_at > ? AND characters.account_id != ?
        ORDER BY queue.id LIMIT 1
    """, (now, account_id)).fetchone()
    if partner is None:
        database.execute("DELETE FROM party_match_queue WHERE character_id = ?", (character_id,))
        database.execute("""
            INSERT INTO party_match_queue (character_id, expires_at) VALUES (?, ?)
        """, (character_id, now + MATCH_WAIT_SECONDS))
        return
    join(database, character_id, create(database, partner["character_id"]))
    database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (character_id,))


def matchmaking_status(database, character_id, now):
    """Return the queue or party visible to the selected role.

    Expired entries remain visible to their owners until they cancel or
    rejoin. Matching queries only consider entries with a future deadline.

    Args:
        database: Campaign connection with an active transaction.
        character_id: Selected role requesting its current queue status.
        now: Current time in epoch seconds.

    Returns:
        A status and, when applicable, the queue deadline or party.
    """
    current_party = snapshot(database, character_id, now)["party"]
    if current_party is not None:
        return {"status": "grouped", "party": current_party}
    entry = database.execute(
        "SELECT expires_at FROM party_match_queue WHERE character_id = ?", (character_id,),
    ).fetchone()
    if entry is None:
        return {"status": "idle"}
    if entry["expires_at"] <= now:
        return {"status": "expired"}
    return {"status": "waiting", "expires_at": entry["expires_at"]}


def invite(database, inviter_id, invitee_id, now, *, lifetime=INVITE_SECONDS):
    require(inviter_id != invitee_id, "self_invitation")
    require(database.execute("SELECT 1 FROM characters WHERE id = ?", (invitee_id,)).fetchone() is not None,
            "character_not_found", 404)
    require(party_for(database, invitee_id) is None, "already_in_party")
    party = party_for(database, inviter_id)
    if party is None:
        party_id = create(database, inviter_id)
    else:
        require(party["leader_id"] == inviter_id, "leader_required")
        party_id = party["id"]
    database.execute("DELETE FROM party_invites WHERE invitee_id = ? AND expires_at <= ?", (invitee_id, now))
    database.execute("""
        INSERT INTO party_invites (party_id, invitee_id, expires_at) VALUES (?, ?, ?)
        ON CONFLICT (invitee_id, party_id) DO NOTHING
    """, (party_id, invitee_id, now + lifetime))
    return party_id


def respond(database, player_id, invite_id, now, accept):
    invitation = database.execute("""
        SELECT party_id FROM party_invites WHERE id = ? AND invitee_id = ? AND expires_at > ?
    """, (invite_id, player_id, now)).fetchone()
    require(invitation is not None, "invitation_not_pending")
    if accept:
        require(party_for(database, player_id) is None, "already_in_party")
        join(database, player_id, invitation["party_id"])
        database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (player_id,))
    else:
        database.execute("DELETE FROM party_invites WHERE id = ?", (invite_id,))


def cancel_invite(database, leader_id, invite_id, now):
    """Revoke one active invitation sent by the leader's current party.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        leader_id: Character requesting cancellation.
        invite_id: Identifier of the original invitation.
        now: Current Unix time in seconds.

    Raises:
        local_rules.RuleError: The character is not a leader or the invitation
            is no longer available to their party.
    """
    party = party_for(database, leader_id)
    require(party is not None and party["leader_id"] == leader_id, "leader_required")
    cancelled = database.execute("""
        DELETE FROM party_invites WHERE id = ? AND party_id = ? AND expires_at > ?
    """, (invite_id, party["id"], now))
    require(cancelled.rowcount == 1, "invitation_not_pending")


def leave(database, character_id, party_id, membership_id):
    """Leave a party within the caller's transaction.

    Transfer leadership to the next member or disband the empty party.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Character leaving the party.
        party_id: Party the character intends to leave.
        membership_id: Token identifying the current membership.

    Raises:
        local_rules.RuleError: The membership is invalid or has changed.
        sqlite3.IntegrityError: The leadership change or party deletion was not recorded.
    """
    require(isinstance(membership_id, str) and re.fullmatch(r"[a-f0-9]{32}", membership_id),
            "invalid_membership_id", 400)
    party = party_for(database, character_id)
    require(party is not None and party["id"] == party_id and party["membership_id"] == membership_id,
            "party_changed")
    database.execute("DELETE FROM party_members WHERE character_id = ?", (character_id,))
    if party["leader_id"] == character_id:
        remaining = members(database, party_id)
        if remaining:
            if database.execute("UPDATE parties SET leader_id = ? WHERE id = ?",
                                (remaining[0]["id"], party_id)).rowcount != 1:
                raise sqlite3.IntegrityError("Party leadership transfer did not update its party row")
            database.execute("DELETE FROM party_invites WHERE party_id = ?", (party_id,))
        elif database.execute("DELETE FROM parties WHERE id = ?", (party_id,)).rowcount != 1:
            raise sqlite3.IntegrityError("Could not disband the empty party")


def apply(database, character_id, body, now):
    """Apply a party action submitted through the local HTTP API.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Active character taking the action.
        body: JSON request containing the action and its target.
        now: Current Unix time in seconds.

    Raises:
        local_rules.RuleError: The action, target, or party state is invalid.
    """
    action, target = body.get("action"), body.get("target")
    require(isinstance(action, str) and action in {"invite", "accept", "decline", "cancel_invite", "leave"},
            "unknown_action", 400)
    require(type(target) is int and 0 < target < 2**63, "invalid_target", 400)
    if action == "invite":
        invite(database, character_id, target, now)
    elif action == "cancel_invite":
        cancel_invite(database, character_id, target, now)
    elif action == "leave":
        leave(database, character_id, target, body.get("membership_id"))
    else:
        respond(database, character_id, target, now, accept=action == "accept")
