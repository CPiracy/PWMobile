"""Ordinary party packets and shared membership operations for Global 1.799.0."""

from sqlite3 import IntegrityError

from pwm.game import local_party
from pwm.protocol.global_wire import blob, integer, real, scalar_fields

INVITE = 11649
RECEIVE_INVITE = 11422
RESPOND = 12720
ACCEPTED = 10936
SYNC_TEAM = 11665
LEAVE = 10775
KICK_MEMBER = 12245
CHANGE_LEADER = 10109
REQUEST_JOIN = 10058
JOIN_REQUEST_PROMPT = 11993
ACCEPT_JOIN_REQUEST = 12994
JOIN_APPLICANT_STATE = 12563
AUTO_TEAM_REQUEST = 10628
AUTO_TEAM_RESULT = 11938
CHANGE_TARGET = 12199
TARGET_UPDATE = 11011
CONVERT_TO_GROUP = 12485
JOIN_REQUEST_SECONDS = 30
JOIN_REQUEST_QUEUE_SIZE = 16
INVITE_SECONDS = 30
INVITE_QUEUE_SIZE = 16
TEAM_SIZE = 6
ARMY_SIZE = 6 * TEAM_SIZE
NO_TARGET = -1
NO_ARMY = -1
NO_TEAM = -1
UINT64_MAX = 2**64 - 1
INT32_MAX = 2**31 - 1
PHOENIX_VALE_TARGET = 1
PHOENIX_CREEK_TARGETS = (13, 33)
CANCEL_AUTO_TEAM = integer(1, NO_TARGET)
CANCEL_AUTO_TEAM_REQUESTS = (CANCEL_AUTO_TEAM, CANCEL_AUTO_TEAM + integer(9, 0))
TARGET_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_party_targets (
        party_id INTEGER PRIMARY KEY REFERENCES parties (id) ON DELETE CASCADE,
        target_id INTEGER NOT NULL,
        min_level INTEGER NOT NULL CHECK (min_level > 0),
        max_level INTEGER NOT NULL CHECK (max_level >= min_level)
    )
"""
TEAM_ORIENTATIONS = (integer(21, 0) + integer(22, 0)) * TEAM_SIZE
CLEAR_ROSTER = integer(1, NO_TEAM) + TEAM_ORIENTATIONS + integer(26, NO_ARMY)


def invite_target(payload):
    """Parse a single-role invitation or a request to create a solo party."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if (
        len(fields) != len(values)
        or values.get(2, UINT64_MAX) != UINT64_MAX
        or any(values.get(field, 0) > INT32_MAX for field in (3, 4))
    ):
        return None
    target = values.get(1, 0)
    if target == UINT64_MAX:
        return NO_TARGET
    return target if 0 < target <= INT32_MAX else None


def requests_group_conversion(payload):
    """Recognize the no-target group conversion with ordered level bounds."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return False
    values = dict(fields)
    return len(fields) == 3 and values.get(1) == UINT64_MAX and 0 < values.get(2, 0) <= values.get(3, 0) <= INT32_MAX


def change_target(database, role_id, payload):
    """Persist an ordinary team leader's recruitment target and report it to the roster."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return []
    values = dict(fields)
    if len(fields) != 3 or values.keys() != {1, 2, 3}:
        return []
    target, low, high = (values[tag] for tag in (1, 2, 3))
    if target in (0, UINT64_MAX):
        target = NO_TARGET
    if target not in (NO_TARGET, PHOENIX_VALE_TARGET, *PHOENIX_CREEK_TARGETS) or not 1 <= low <= high <= INT32_MAX:
        return []
    party = local_party.party_for(database, role_id)
    if party is None or party["leader_id"] != role_id or party["is_group"]:
        return []
    team_id = party["id"]
    result = database.execute(
        """
        INSERT INTO global_party_targets (party_id, target_id, min_level, max_level) VALUES (?, ?, ?, ?)
        ON CONFLICT(party_id) DO UPDATE SET
            target_id = excluded.target_id, min_level = excluded.min_level, max_level = excluded.max_level
        """,
        (team_id, target, low, high),
    )
    if result.rowcount != 1:
        return []
    body = integer(1, team_id) + integer(2, target) + integer(3, low) + integer(4, high) + integer(5, NO_ARMY)
    return [(member["id"], TARGET_UPDATE, body) for member in local_party.members(database, team_id)]


def member_target(payload):
    """Read the member GUID shared by kick and leadership-change requests.

    Args:
        payload: Protobuf body carrying the selected member GUID in field 1.

    Returns:
        The requested role ID, or None for a malformed request.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if len(fields) != 1:
        return None
    target = fields[0][1]
    return target if 0 < target <= INT32_MAX else None


def join_request_target(payload):
    """Read the selected member from one ordinary-team application.

    Args:
        payload: Encoded request with single-member and ordinary-team flags.

    Returns:
        The selected member ID, or None for any other request shape.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    target = values.get(2, 0)
    if len(fields) == len(values) == 3 and values[1] == 1 and values[3] == 0 and 0 < target <= INT32_MAX:
        return target
    return None


def accepted_applicant(payload):
    """Read the applicant from the native affirmative leader decision.

    Args:
        payload: Encoded applicant ID and consent value.

    Returns:
        The accepted applicant ID, or None for a malformed or unobserved decision.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == len(values) == 2 and values[2] == 1 and 0 < values[1] <= INT32_MAX:
        return values[1]
    return None


def join_request_prompt(database, applicant_id, room):
    """Encode the current applicant details for an ordinary-team prompt.

    Args:
        database: SQLite connection used to read the applicant.
        applicant_id: Character submitting the request.
        room: Confirmed scene class and instance of the applicant.

    Returns:
        The prompt body, or None if the selected character is unavailable.
    """
    applicant = database.execute(
        """
        SELECT c.name, COALESCE(s.level, 1) AS level, g.profession
        FROM characters c JOIN global_roles g ON c.id = g.character_id
        LEFT JOIN global_role_stats s ON c.id = s.character_id
        WHERE c.id = ?
    """,
        (applicant_id,),
    ).fetchone()
    if applicant is None:
        return None
    return (
        integer(1, applicant_id)
        + blob(2, applicant["name"].encode("utf-8"))
        + integer(3, applicant["level"])
        + integer(4, room[0])
        + integer(5, room[1])
        + integer(8, applicant["profession"])
    )


def join_applicant_state(applicant_id, team_id, active):
    """Build the applicant's ordinary-team state update.

    Args:
        applicant_id: Character receiving the state update.
        team_id: Ordinary team to which the character applied.
        active: Whether the application is being shown to the leader.

    Returns:
        Recipient ID, opcode and payload for the team update queue.
    """
    return applicant_id, JOIN_APPLICANT_STATE, integer(2, team_id) + integer(3, int(active))


def invite_response(payload):
    """Parse the invitee's decision and the pending invitation it identifies."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 2, 5: 0, 6: 0, 7: 0}))
        values = dict(fields)
        values.get(4, b"").decode("utf-8")
    except (IndexError, ValueError):
        return None
    result, inviter, sign = (values.get(field, 0) for field in (1, 3, 5))
    if (
        len(fields) != len(values)
        or values.get(1) not in (0, 1)
        or values.get(2, 0) > INT32_MAX
        or (result and values.get(2, 0))
        or not 0 < inviter <= INT32_MAX
        or not 0 < sign <= INT32_MAX
        or values.get(6, UINT64_MAX) != UINT64_MAX
        or values.get(7, 0) != 0
    ):
        return None
    return inviter, sign, bool(result)


def invite_message(inviter, sign, room):
    """Encode the inviter, their current scene, and the reply correlation field."""
    name = inviter["name"].encode("utf-8")
    return (
        integer(1, inviter["id"])
        + blob(2, name)
        + integer(3, sign)
        + integer(4, room[0])
        + integer(5, room[1])
        + integer(7, NO_TARGET)
        + integer(8, inviter["id"])
        + blob(9, name)
        + integer(10, NO_ARMY)
        + integer(11, 0)
    )


def team_members(database, team_id):
    """Read Global character details in the roster order expected by the client."""
    return database.execute(
        """
        SELECT p.is_group, m.membership_id, c.id, c.name, g.sex, g.profession, g.scene_class, g.x, g.y, g.z,
               COALESCE(t.target_id, ?) AS target_id, COALESCE(t.min_level, 1) AS min_level,
               COALESCE(t.max_level, ?) AS max_level,
               COALESCE(s.level, 1) AS level, COALESCE(s.hp, 1) AS hp, COALESCE(s.max_hp, 1) AS max_hp
        FROM party_members m JOIN parties p ON m.party_id = p.id
        JOIN characters c ON m.character_id = c.id
        JOIN global_roles g ON c.id = g.character_id
        LEFT JOIN global_role_stats s ON c.id = s.character_id
        LEFT JOIN global_party_targets t ON p.id = t.party_id AND p.is_group = 0
        WHERE m.party_id = ?
        ORDER BY c.id != p.leader_id, c.id
    """,
        (NO_TARGET, INT32_MAX, team_id),
    ).fetchall()


def membership_attributes(role_id, team_id=NO_TEAM, *, leader=False, group=False):
    """Encode a character's ordinary team state for GC_BROADCAST_ATTR.

    The team panel uses the roster. Actions such as divorce use the actor's
    separate team ID and leader flag, including after a role leaves the team.

    Args:
        role_id: Object ID of the character whose state changed.
        team_id: Committed team ID or the client sentinel for no team.
        leader: Whether this character leads that team.
        group: Include group membership or explicitly clear it when leaving.

    Returns:
        The character ID, team ID, and explicit leader flag on the wire.
    """
    attributes = integer(1, role_id) + integer(21, team_id) + integer(32, leader)
    if group:
        attributes += integer(40, team_id) + integer(41, leader)
    return attributes


def roster_message(team_id, members, rooms, scenes, default_scene, *, partner_guids=()):
    """Encode one complete team with the partner IDs aligned to its members.

    The client reads field 40 by the same index as field 5. Profiles without
    partnership snapshots omit the optional partner list.

    Args:
        team_id: Identifier of the persisted team.
        members: Team members in roster order, with the leader first.
        rooms: Active room keyed by each selected role ID.
        scenes: Configured game scenes keyed by their class IDs.
        default_scene: Scene to use when a member has no registered active scene.
        partner_guids: Partner GUIDs in member order, or an empty tuple to omit them.
    Returns:
        Encoded team snapshot for the native client.
    """
    target, low, high = (
        (members[0]["target_id"], members[0]["min_level"], members[0]["max_level"])
        if members
        else (NO_TARGET, 1, INT32_MAX)
    )
    body = integer(1, team_id) + integer(2, target) + integer(3, low) + integer(4, high)
    for member in members:
        active_room = rooms.get(member["id"])
        scene = scenes.get(member["scene_class"], default_scene)
        scene_class, instance = active_room or (scene.class_id, scene.instance)
        body += (
            integer(5, member["id"])
            + blob(6, member["name"].encode("utf-8"))
            + integer(7, member["level"])
            + integer(8, member["profession"])
            + integer(9, member["hp"])
            + integer(10, member["max_hp"])
            + integer(11, scene_class)
            + integer(12, instance)
            + real(13, member["x"])
            + real(14, member["y"])
            + real(15, member["z"])
            + integer(16, 0 if active_room else 2)
            + integer(17, member["sex"])
            + integer(20, 0)
        )
    army_id = NO_ARMY
    if members and members[0]["is_group"]:
        army_id = team_id
        body += b"".join(integer(25, index // TEAM_SIZE) for index in range(len(members)))
    partners = b"".join(integer(40, guid) for guid in partner_guids)
    return body + TEAM_ORIENTATIONS + integer(26, army_id) + partners


def capacity(membership):
    """Return the roster limit for a party or an army formed by its leader."""
    return ARMY_SIZE if membership["is_group"] else TEAM_SIZE


def inviting_team(database, inviter_id, invitee_id):
    """Find or create an eligible leader's team for a native invitation.

    Args:
        database: SQLite connection in the caller's write transaction.
        inviter_id: Role issuing the invitation.
        invitee_id: Role whose eligibility to join is being checked.
    Returns:
        The team ID, membership ID, and revision, or None if either role is ineligible.
    """
    if local_party.party_for(database, invitee_id) is not None:
        return None
    current = local_party.party_for(database, inviter_id)
    if current is None:
        local_party.create(database, inviter_id)
        current = local_party.party_for(database, inviter_id)
    if current["leader_id"] != inviter_id or len(local_party.members(database, current["id"])) >= capacity(current):
        return None
    return current["id"], current["membership_id"], current["leadership_revision"]


def can_honor_invite(database, inviter_id, team_id, membership_id, leadership_revision):
    """Check that the team has room and that the issuing leadership remains current.

    Args:
        database: SQLite connection used for the lookup.
        inviter_id: Role that issued the invitation.
        team_id: Team bound to the invitation.
        membership_id: Inviter's membership when issuing it.
        leadership_revision: Team's revision when issuing it.
    Returns:
        Whether the invitation can still be honored.
    """
    current = local_party.party_for(database, inviter_id)
    return (
        current is not None
        and current["id"] == team_id
        and current["leader_id"] == inviter_id
        and current["membership_id"] == membership_id
        and current["leadership_revision"] == leadership_revision
        and len(local_party.members(database, team_id)) < capacity(current)
    )


def accept_invite(database, invitee_id, inviter_id, team_id, membership_id, leadership_revision):
    """Save native membership and close durable HTTP invitations atomically.

    Check the issuing leadership while holding the same write transaction
    used to insert the new membership.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        invitee_id: Role accepting the invitation.
        inviter_id: Role that issued it.
        team_id: Team the invitee would join.
        membership_id: Inviter's membership when issuing the invitation.
        leadership_revision: Team's revision when issuing the invitation.
    Returns:
        Whether an eligible invitation was accepted.
    Raises:
        IntegrityError: A membership or invitation change did not persist.
    """
    if local_party.party_for(database, invitee_id) is not None or not can_honor_invite(
        database, inviter_id, team_id, membership_id, leadership_revision
    ):
        return False
    local_party.join(database, invitee_id, team_id)
    database.execute("DELETE FROM party_invites WHERE invitee_id = ?", (invitee_id,))
    if database.execute("SELECT 1 FROM party_invites WHERE invitee_id = ?", (invitee_id,)).fetchone():
        raise IntegrityError("Could not remove the recipient's party invitations")
    return True
