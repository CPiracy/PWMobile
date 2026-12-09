"""Persist invitations and membership for the local campaign."""

import re
import secrets
import sqlite3

from local_rules import require


MATCH_WAIT_SECONDS = 60
MATCH_READY_SECONDS = 30
DEFAULT_MATCH_DESTINATION = "lab-annex"
MATCH_DESTINATIONS = (DEFAULT_MATCH_DESTINATION, "lab-vault")
INVITE_SECONDS = 300
RALLY_SECONDS = 30


def initialize(database):
    """Create and migrate the party, admission, matchmaking, and rally tables.

    Args:
        database: SQLite connection used to initialize the local world.
    """
    database.executescript("""
        CREATE TABLE IF NOT EXISTS parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            leader_id INTEGER NOT NULL REFERENCES characters (id),
            match_destination TEXT,
            leadership_revision INTEGER NOT NULL DEFAULT 0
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
            expires_at INTEGER NOT NULL,
            require_ready INTEGER NOT NULL DEFAULT 0,
            proposal_id INTEGER,
            confirmed INTEGER NOT NULL DEFAULT 0,
            destination TEXT
        );
        CREATE TABLE IF NOT EXISTS party_invites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party_id INTEGER NOT NULL REFERENCES parties (id) ON DELETE CASCADE,
            invitee_id INTEGER NOT NULL REFERENCES characters (id),
            expires_at INTEGER NOT NULL,
            UNIQUE (invitee_id, party_id)
        );
        CREATE TABLE IF NOT EXISTS party_join_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party_id INTEGER NOT NULL REFERENCES parties (id) ON DELETE CASCADE,
            applicant_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            expires_at INTEGER NOT NULL,
            UNIQUE (party_id, applicant_id)
        );
        CREATE INDEX IF NOT EXISTS party_join_requests_by_applicant ON party_join_requests (applicant_id);
        CREATE TABLE IF NOT EXISTS party_rallies (
            party_id INTEGER PRIMARY KEY REFERENCES parties (id) ON DELETE CASCADE,
            leader_membership_id TEXT NOT NULL,
            scene TEXT NOT NULL,
            instance_id TEXT,
            x INTEGER NOT NULL,
            z INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        );
    """)
    with database:
        database.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in database.execute("PRAGMA table_info(party_members)")}
        if "membership_id" not in columns:
            database.execute("ALTER TABLE party_members ADD COLUMN membership_id TEXT NOT NULL DEFAULT ''")
            database.execute("UPDATE party_members SET membership_id = lower(hex(randomblob(16)))")
        database.execute("CREATE UNIQUE INDEX IF NOT EXISTS memberships_by_id ON party_members (membership_id)")
        queue_columns = {row["name"] for row in database.execute("PRAGMA table_info(party_match_queue)")}
        if "require_ready" not in queue_columns:
            database.execute("ALTER TABLE party_match_queue ADD COLUMN require_ready INTEGER NOT NULL DEFAULT 0")
            database.execute("ALTER TABLE party_match_queue ADD COLUMN proposal_id INTEGER")
            database.execute("ALTER TABLE party_match_queue ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 0")
        if "destination" not in queue_columns:
            database.execute("ALTER TABLE party_match_queue ADD COLUMN destination TEXT")
        party_columns = {row["name"] for row in database.execute("PRAGMA table_info(parties)")}
        if "match_destination" not in party_columns:
            database.execute("ALTER TABLE parties ADD COLUMN match_destination TEXT")
        if "leadership_revision" not in party_columns:
            database.execute("ALTER TABLE parties ADD COLUMN leadership_revision INTEGER NOT NULL DEFAULT 0")


def party_for(database, character_id):
    """Read the character's membership and the party's leadership revision.

    Args:
        database: SQLite connection used for the lookup.
        character_id: Character whose membership is requested.
    Returns:
        The membership row with its party metadata, or None if absent.
    """
    return database.execute("""
        SELECT parties.id, parties.leader_id, party_members.membership_id, parties.match_destination,
               parties.leadership_revision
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
    """Return the selected character's membership and pending admissions.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Character whose party is being viewed.
        now: Current Unix time in seconds.

    Returns:
        Party membership and incoming invitations, plus outgoing invitations
        when the character leads a party. Active join requests are included
        when the character submitted them or leads their party.
    """
    party = party_for(database, character_id)
    invitations = database.execute("""
        SELECT party_invites.id, party_invites.party_id, parties.leader_id, party_invites.expires_at
        FROM party_invites JOIN parties ON parties.id = party_invites.party_id
        WHERE party_invites.invitee_id = ? AND party_invites.expires_at > ?
        ORDER BY party_invites.id
    """, (character_id, now))
    result = {"party": None, "invitations": [dict(row) for row in invitations]}
    led_party_id = None
    if party is not None:
        party = dict(party)
        result["membership_id"] = party.pop("membership_id")
        destination = party.pop("match_destination")
        party.pop("leadership_revision")
        if destination is not None:
            party["destination"] = destination
        result["party"] = {**party, "members": [dict(row) for row in members(database, party["id"])]}
        if party["leader_id"] == character_id:
            led_party_id = party["id"]
            result["outgoing_invitations"] = [dict(row) for row in database.execute("""
                SELECT id, invitee_id, expires_at FROM party_invites
                WHERE party_id = ? AND expires_at > ?
                ORDER BY id
            """, (led_party_id, now))]
    requests = [dict(row) for row in database.execute("""
        SELECT id, party_id, applicant_id, expires_at FROM party_join_requests
        WHERE (applicant_id = ? OR party_id = ?) AND expires_at > ? ORDER BY id
    """, (character_id, led_party_id, now))]
    if requests:
        result["join_requests"] = requests
    return result


def join(database, character_id, party_id):
    """Save membership before closing matchmaking entries and join requests.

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
    _cancel_matchmaking(database, character_id)
    database.execute("DELETE FROM party_join_requests WHERE applicant_id = ?", (character_id,))


def rally_location(database, game):
    """Read the scene and instance allowed to publish or receive a rally.

    Check shared status directly because a member's saved view can lag
    behind another member's completion.

    Args:
        database: SQLite connection in the caller's transaction.
        game: Selected character's campaign snapshot.

    Returns:
        The scene and optional instance ID, or None for an inactive instance.
    """
    instance = game.data["instance"]
    if instance is None:
        return game.data["scene"], None
    if instance["status"] != "active" or instance["deadline"] <= game.now:
        return None
    if "party_id" in instance and database.execute("""
        SELECT 1 FROM party_instances WHERE id = ? AND party_id = ? AND status = 'active' AND deadline > ?
    """, (instance["id"], instance["party_id"], game.now)).fetchone() is None:
        return None
    return game.data["scene"], instance["id"]


def publish_rally(database, character_id, game):
    """Replace the party's rally with the current leader's position.

    Bind the point to this leadership and membership so leaving and
    rejoining never restores an old rally.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Selected character calling the rally.
        game: Refreshed campaign for the calling character.

    Raises:
        local_rules.RuleError: The character lacks authority or an active location.
        sqlite3.IntegrityError: The rally was not stored.
    """
    party = party_for(database, character_id)
    require(party is not None and party["leader_id"] == character_id, "leader_required", 403)
    location = rally_location(database, game)
    require(location is not None, "rally_location_unavailable")
    scene, instance_id = location
    x, z = game.data["position"]
    saved = database.execute("""
        INSERT INTO party_rallies (party_id, leader_membership_id, scene, instance_id, x, z, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (party_id) DO UPDATE SET leader_membership_id = excluded.leader_membership_id,
            scene = excluded.scene, instance_id = excluded.instance_id,
            x = excluded.x, z = excluded.z, expires_at = excluded.expires_at
    """, (party["id"], party["membership_id"], scene, instance_id, x, z, game.now + RALLY_SECONDS))
    if saved.rowcount != 1:
        raise sqlite3.IntegrityError("Could not save the party rally")


def active_rally(database, party_id, now):
    """Read an unexpired point created under the current leader's membership.

    Args:
        database: SQLite connection in the caller's transaction.
        party_id: Party of the requesting member.
        now: Current Unix time in seconds.

    Returns:
        The rally point and expiry, or None when no current point exists.
    """
    row = database.execute("""
        SELECT parties.leader_id, rally.scene, rally.instance_id, rally.x, rally.z, rally.expires_at
        FROM party_rallies AS rally JOIN parties ON parties.id = rally.party_id
        JOIN party_members AS leader ON leader.party_id = rally.party_id AND leader.character_id = parties.leader_id
        WHERE rally.party_id = ? AND leader.membership_id = rally.leader_membership_id AND rally.expires_at > ?
    """, (party_id, now)).fetchone()
    if row is None:
        return None
    point = dict(row)
    point["position"] = [point.pop("x"), 0, point.pop("z")]
    return point


def create(database, leader_id, *, match_destination=None):
    """Create a party and preserve its optional matchmaking destination."""
    party_id = database.execute("INSERT INTO parties (leader_id, match_destination) VALUES (?, ?)",
                                (leader_id, match_destination)).lastrowid
    join(database, leader_id, party_id)
    database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (leader_id,))
    return party_id


def _cancel_matchmaking(database, character_id):
    database.execute("""
        DELETE FROM party_match_queue
        WHERE character_id = ? OR proposal_id = (
            SELECT proposal_id FROM party_match_queue WHERE character_id = ?
        )
    """, (character_id, character_id))


def _create_matched_party(database, leader_id, member_id, destination):
    """Create one party for a matched pair and close their queue entries."""
    join(database, member_id, create(database, leader_id, match_destination=destination))
    database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (member_id,))


def _matchmaking_proposal(database, character_id, proposal_id):
    """Return both entries for a proposal that belongs to the selected role.

    Args:
        database: Campaign connection with an active transaction.
        character_id: Selected role whose membership is checked.
        proposal_id: Proposal identifier provided by the caller.

    Returns:
        The two queue entries in their original order.

    Raises:
        RuleError: The proposal no longer exists or excludes the role.
    """
    entries = database.execute("""
        SELECT character_id, confirmed, expires_at, destination FROM party_match_queue
        WHERE proposal_id = ? ORDER BY id
    """, (proposal_id,)).fetchall()
    require(len(entries) == 2 and any(entry["character_id"] == character_id for entry in entries),
            "match_proposal_unavailable")
    return entries


def _confirm_matchmaking(database, character_id, proposal_id, entries):
    """Record readiness or create the party once both participants agree."""
    if any(entry["confirmed"] and entry["character_id"] != character_id for entry in entries):
        first, second = entries
        _create_matched_party(database, first["character_id"], second["character_id"],
                              first["destination"] or second["destination"])
        return
    updated = database.execute("""
        UPDATE party_match_queue SET confirmed = 1 WHERE character_id = ? AND proposal_id = ?
    """, (character_id, proposal_id))
    if updated.rowcount != 1:
        raise sqlite3.IntegrityError("Could not save matchmaking confirmation")


def update_matchmaking(database, character_id, account_id, now, body):
    """Apply a queue change in the same write transaction as party membership.

    A proposal can be withdrawn by either participant after its deadline.
    Confirming readiness requires a proposal whose deadline is still in the future.
    A waiting entry may switch destinations before a proposal is made.

    Args:
        database: Campaign connection with an active write transaction.
        character_id: Selected role requesting the change.
        account_id: Account that owns the selected role.
        now: Current time in epoch seconds.
        body: Validated JSON object with the requested action and arguments.

    Raises:
        RuleError: The requested action cannot be applied to the current queue.
    """
    action = body.get("action")
    if action == "ready" or (action == "cancel" and "proposal_id" in body):
        proposal_id = body.get("proposal_id")
        require(body.keys() == {"action", "proposal_id"}
                and type(proposal_id) is int and 0 < proposal_id < 2**63,
                "invalid_matchmaking_request", 400)
        entries = _matchmaking_proposal(database, character_id, proposal_id)
        if action == "ready":
            require(all(entry["expires_at"] > now for entry in entries), "match_proposal_unavailable")
            _confirm_matchmaking(database, character_id, proposal_id, entries)
        else:
            _cancel_matchmaking(database, character_id)
        return
    if action == "cancel":
        require(body.keys() == {"action"}, "invalid_matchmaking_request", 400)
        active_proposal = database.execute("""
            SELECT 1 FROM party_match_queue
            WHERE character_id = ? AND expires_at > ? AND proposal_id IS NOT NULL
        """, (character_id, now)).fetchone()
        require(active_proposal is None, "match_proposal_id_required")
        _cancel_matchmaking(database, character_id)
        return
    require_ready = body.get("require_ready", False)
    destination = body.get("destination")
    require(action == "join" and body.keys() <= {"action", "require_ready", "destination"}
            and ("destination" not in body or destination in MATCH_DESTINATIONS)
            and type(require_ready) is bool, "invalid_matchmaking_request", 400)
    effective_destination = destination or DEFAULT_MATCH_DESTINATION
    if party_for(database, character_id) is not None:
        return
    entry = database.execute(
        "SELECT expires_at, require_ready, proposal_id, destination FROM party_match_queue WHERE character_id = ?",
        (character_id,),
    ).fetchone()
    if entry is not None and entry["expires_at"] > now:
        require(entry["require_ready"] == require_ready, "match_queue_mode_conflict")
        if entry["destination"] == destination:
            return
        if entry["proposal_id"] is not None:
            require((entry["destination"] or DEFAULT_MATCH_DESTINATION) == effective_destination,
                    "match_proposal_destination_locked")
            return
    _cancel_matchmaking(database, character_id)
    partner = database.execute("""
        SELECT queue.id, queue.character_id, queue.destination FROM party_match_queue AS queue
        JOIN characters ON characters.id = queue.character_id
        WHERE queue.expires_at > ? AND characters.account_id != ?
            AND queue.require_ready = ? AND queue.proposal_id IS NULL
            AND COALESCE(queue.destination, ?) = ?
        ORDER BY queue.id LIMIT 1
    """, (now, account_id, require_ready, DEFAULT_MATCH_DESTINATION, effective_destination)).fetchone()
    if partner is not None and not require_ready:
        _create_matched_party(database, partner["character_id"], character_id, destination or partner["destination"])
        return
    database.execute("""
        INSERT INTO party_match_queue (character_id, expires_at, require_ready, destination) VALUES (?, ?, ?, ?)
    """, (character_id, now + MATCH_WAIT_SECONDS, require_ready, destination))
    if partner is not None:
        offered = database.execute("""
            UPDATE party_match_queue SET proposal_id = ?, expires_at = ?, destination = ?
            WHERE character_id IN (?, ?)
        """, (partner["id"], now + MATCH_READY_SECONDS, destination or partner["destination"],
              character_id, partner["character_id"]))
        if offered.rowcount != 2:
            raise sqlite3.IntegrityError("Could not save matchmaking proposal")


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
        "SELECT expires_at, proposal_id, confirmed, destination FROM party_match_queue WHERE character_id = ?",
        (character_id,),
    ).fetchone()
    if entry is None:
        return {"status": "idle"}
    if entry["expires_at"] <= now:
        return {"status": "expired"}
    result = {"status": "waiting", "expires_at": entry["expires_at"]}
    if entry["destination"] is not None:
        result["destination"] = entry["destination"]
    if entry["proposal_id"] is not None:
        result.update(status="confirming", proposal_id=entry["proposal_id"], confirmed=bool(entry["confirmed"]))
    return result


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


def request_join(database, character_id, party_id, now):
    """Save an application without changing either role's membership.

    A repeated request keeps its pending ID and expiry.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Applicant's selected character.
        party_id: Existing party the character wants to join.
        now: Current Unix time in seconds.
    Raises:
        local_rules.RuleError: The character already belongs to a party, or
            the requested party does not exist.
    """
    require(party_for(database, character_id) is None, "already_in_party")
    require(database.execute("SELECT 1 FROM parties WHERE id = ?", (party_id,)).fetchone() is not None,
            "party_not_found", 404)
    database.execute("DELETE FROM party_join_requests WHERE applicant_id = ? AND expires_at <= ?",
                     (character_id, now))
    database.execute("""
        INSERT INTO party_join_requests (party_id, applicant_id, expires_at) VALUES (?, ?, ?)
        ON CONFLICT (party_id, applicant_id) DO NOTHING
    """, (party_id, character_id, now + INVITE_SECONDS))


def respond_to_join_request(database, leader_id, request_id, now, accept):
    """Resolve a pending application on behalf of the current party leader.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        leader_id: Character submitting the decision.
        request_id: Identifier of the original application.
        now: Current Unix time in seconds.
        accept: Whether to admit the applicant.
    Raises:
        local_rules.RuleError: The decision is no longer available to the leader.
        sqlite3.IntegrityError: The membership was not written.
    """
    party = party_for(database, leader_id)
    require(party is not None and party["leader_id"] == leader_id, "leader_required")
    application = database.execute("""
        SELECT applicant_id FROM party_join_requests WHERE id = ? AND party_id = ? AND expires_at > ?
    """, (request_id, party["id"], now)).fetchone()
    require(application is not None, "join_request_not_pending")
    if accept:
        applicant_id = application["applicant_id"]
        require(party_for(database, applicant_id) is None, "already_in_party")
        join(database, applicant_id, party["id"])
        database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (applicant_id,))
    else:
        database.execute("DELETE FROM party_join_requests WHERE id = ?", (request_id,))


def change_leader(database, party_id, leader_id):
    """Store the new leader and revoke actions issued by the previous leader.

    Pending applications target the party, so the new leader can resolve
    them. Invitations and rally points are issued in the leader's name.
    Advance the revision in the same transaction so pending native invitations
    stay revoked even if the departing leader later regains leadership.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        party_id: Party whose leadership is changing.
        leader_id: Current member taking over the party.

    Raises:
        sqlite3.IntegrityError: The leadership change or revocation was not stored.
    """
    if database.execute("""
        UPDATE parties SET leader_id = ?, leadership_revision = leadership_revision + 1 WHERE id = ?
    """, (leader_id, party_id)).rowcount != 1:
        raise sqlite3.IntegrityError("Party leadership transfer did not update its party row")
    database.execute("DELETE FROM party_invites WHERE party_id = ?", (party_id,))
    database.execute("DELETE FROM party_rallies WHERE party_id = ?", (party_id,))
    if database.execute("""
        SELECT 1 FROM party_invites WHERE party_id = ?
        UNION ALL SELECT 1 FROM party_rallies WHERE party_id = ? LIMIT 1
    """, (party_id, party_id)).fetchone():
        raise sqlite3.IntegrityError("Could not revoke the previous leader's invitations and rally")


def transfer_leadership(database, leader_id, target_id, membership_id):
    """Hand over a party without changing its roster or member identities.

    The membership token binds the request to the leader's selected party.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        leader_id: Current leader requesting the transfer.
        target_id: Different member chosen as the next leader.
        membership_id: Token from the requesting leader's party snapshot.

    Raises:
        local_rules.RuleError: The membership, authority or target is invalid.
        sqlite3.IntegrityError: The leadership change or revocation was not stored.
    """
    require(isinstance(membership_id, str) and re.fullmatch(r"[a-f0-9]{32}", membership_id),
            "invalid_membership_id", 400)
    party = party_for(database, leader_id)
    require(party is not None and party["leader_id"] == leader_id, "leader_required", 403)
    require(party["membership_id"] == membership_id, "party_changed")
    target = party_for(database, target_id)
    require(target_id != leader_id and target is not None and target["id"] == party["id"], "member_required")
    change_leader(database, party["id"], target_id)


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
        sqlite3.IntegrityError: The membership removal, leadership change, or party deletion was not recorded.
    """
    require(isinstance(membership_id, str) and re.fullmatch(r"[a-f0-9]{32}", membership_id),
            "invalid_membership_id", 400)
    party = party_for(database, character_id)
    require(party is not None and party["id"] == party_id and party["membership_id"] == membership_id,
            "party_changed")
    removed = database.execute("DELETE FROM party_members WHERE character_id = ?", (character_id,))
    if removed.rowcount != 1:
        raise sqlite3.IntegrityError("Could not remove the current party membership")
    if party["leader_id"] == character_id:
        remaining = members(database, party_id)
        if remaining:
            change_leader(database, party_id, remaining[0]["id"])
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
    require(isinstance(action, str) and action in {
        "invite", "accept", "decline", "cancel_invite", "leave", "transfer_leadership",
        "apply_to_join", "accept_join_request", "decline_join_request",
    }, "unknown_action", 400)
    require(type(target) is int and 0 < target < 2**63, "invalid_target", 400)
    if action == "invite":
        invite(database, character_id, target, now)
    elif action == "cancel_invite":
        cancel_invite(database, character_id, target, now)
    elif action == "leave":
        leave(database, character_id, target, body.get("membership_id"))
    elif action == "transfer_leadership":
        transfer_leadership(database, character_id, target, body.get("membership_id"))
    elif action == "apply_to_join":
        request_join(database, character_id, target, now)
    elif action in {"accept_join_request", "decline_join_request"}:
        respond_to_join_request(database, character_id, target, now, accept=action == "accept_join_request")
    else:
        respond(database, character_id, target, now, accept=action == "accept")
