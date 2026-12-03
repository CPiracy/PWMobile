"""Persist invitations and membership for the local campaign."""

from local_campaign import require


INVITE_SECONDS = 300


def initialize(database):
    database.executescript("""
        CREATE TABLE IF NOT EXISTS parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            leader_id INTEGER NOT NULL REFERENCES characters (id)
        );
        CREATE TABLE IF NOT EXISTS party_members (
            character_id INTEGER PRIMARY KEY REFERENCES characters (id),
            party_id INTEGER NOT NULL REFERENCES parties (id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS members_by_party ON party_members (party_id, character_id);
        CREATE TABLE IF NOT EXISTS party_invites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party_id INTEGER NOT NULL REFERENCES parties (id) ON DELETE CASCADE,
            invitee_id INTEGER NOT NULL REFERENCES characters (id),
            expires_at INTEGER NOT NULL,
            UNIQUE (invitee_id, party_id)
        );
    """)


def party_for(database, character_id):
    return database.execute("""
        SELECT parties.id, parties.leader_id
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
    party = party_for(database, character_id)
    if party is not None:
        party = {**dict(party), "members": [dict(row) for row in members(database, party["id"])]}
    invitations = database.execute("""
        SELECT party_invites.id, party_invites.party_id, parties.leader_id, party_invites.expires_at
        FROM party_invites JOIN parties ON parties.id = party_invites.party_id
        WHERE party_invites.invitee_id = ? AND party_invites.expires_at > ?
        ORDER BY party_invites.id
    """, (character_id, now))
    return {"party": party, "invitations": [dict(row) for row in invitations]}


def invite(database, inviter_id, invitee_id, now):
    require(inviter_id != invitee_id, "self_invitation")
    require(database.execute("SELECT 1 FROM characters WHERE id = ?", (invitee_id,)).fetchone() is not None,
            "character_not_found", 404)
    require(party_for(database, invitee_id) is None, "already_in_party")
    party = party_for(database, inviter_id)
    if party is None:
        party_id = database.execute("INSERT INTO parties (leader_id) VALUES (?)", (inviter_id,)).lastrowid
        database.execute("INSERT INTO party_members VALUES (?, ?)", (inviter_id, party_id))
        database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (inviter_id,))
    else:
        require(party["leader_id"] == inviter_id, "leader_required")
        party_id = party["id"]
    database.execute("DELETE FROM party_invites WHERE invitee_id = ? AND expires_at <= ?", (invitee_id, now))
    database.execute("""
        INSERT INTO party_invites (party_id, invitee_id, expires_at) VALUES (?, ?, ?)
        ON CONFLICT (invitee_id, party_id) DO NOTHING
    """, (party_id, invitee_id, now + INVITE_SECONDS))


def respond(database, player_id, invite_id, now, accept):
    invitation = database.execute("""
        SELECT party_id FROM party_invites WHERE id = ? AND invitee_id = ? AND expires_at > ?
    """, (invite_id, player_id, now)).fetchone()
    require(invitation is not None, "invitation_not_pending")
    if accept:
        require(party_for(database, player_id) is None, "already_in_party")
        database.execute("INSERT INTO party_members VALUES (?, ?)", (player_id, invitation["party_id"]))
        database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (player_id,))
    else:
        database.execute("DELETE FROM party_invites WHERE id = ?", (invite_id,))


def leave(database, character_id, party_id):
    party = party_for(database, character_id)
    require(party is not None and party["id"] == party_id, "party_changed")
    database.execute("DELETE FROM party_members WHERE character_id = ?", (character_id,))
    if party["leader_id"] == character_id:
        remaining = members(database, party_id)
        if remaining:
            database.execute("UPDATE parties SET leader_id = ? WHERE id = ?", (remaining[0]["id"], party_id))
            database.execute("DELETE FROM party_invites WHERE party_id = ?", (party_id,))
        else:
            database.execute("DELETE FROM parties WHERE id = ?", (party_id,))


def apply(database, character_id, body, now):
    action, target = body.get("action"), body.get("target")
    require(isinstance(action, str) and action in {"invite", "accept", "decline", "leave"}, "unknown_action", 400)
    require(type(target) is int and 0 < target < 2**63, "invalid_target", 400)
    if action == "invite":
        invite(database, character_id, target, now)
    elif action == "leave":
        leave(database, character_id, target)
    else:
        respond(database, character_id, target, now, accept=action == "accept")
