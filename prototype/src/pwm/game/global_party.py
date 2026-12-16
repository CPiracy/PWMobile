"""Ordinary party packets and shared membership operations for Global 1.799.0."""

from sqlite3 import IntegrityError

from pwm.game import local_party
from pwm.protocol.catalog import command_type, single_values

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
AutoTeamRequest = command_type(AUTO_TEAM_REQUEST)
TeamRoster = command_type(SYNC_TEAM)
Membership = command_type(10716)
CANCEL_AUTO_TEAM = AutoTeamRequest(f1=NO_TARGET).SerializeToString()
CANCEL_AUTO_TEAM_REQUESTS = (CANCEL_AUTO_TEAM, AutoTeamRequest(f1=NO_TARGET, f9=False).SerializeToString())
TARGET_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_party_targets (
        party_id INTEGER PRIMARY KEY REFERENCES parties (id) ON DELETE CASCADE,
        target_id INTEGER NOT NULL,
        min_level INTEGER NOT NULL CHECK (min_level > 0),
        max_level INTEGER NOT NULL CHECK (max_level >= min_level)
    )
"""
TEAM_ORIENTATIONS = TeamRoster(f21=[0], f22=[0]).SerializeToString() * TEAM_SIZE
CLEAR_ROSTER = (
    TeamRoster(f1=NO_TEAM).SerializeToString() + TEAM_ORIENTATIONS + TeamRoster(f26=NO_ARMY).SerializeToString()
)


def invite_target(payload, *, decoded=None):
    """Parse a single-role invitation or a request to create a solo party."""
    values = single_values(INVITE, payload, decoded=decoded)
    if values is None or values.get(2, NO_TARGET) != NO_TARGET or any(values.get(i, 0) < 0 for i in (3, 4)):
        return None
    target = values.get(1, 0)
    if target == UINT64_MAX:
        return NO_TARGET
    return target if 0 < target <= INT32_MAX else None


def requests_group_conversion(payload, *, decoded=None):
    """Recognize the no-target group conversion with ordered level bounds."""
    values = single_values(CONVERT_TO_GROUP, payload, decoded=decoded)
    return values is not None and values.get(1) == NO_TARGET and 0 < values.get(2, 0) <= values.get(3, 0)


def change_target(database, role_id, payload, *, decoded=None):
    """Persist an ordinary team leader's recruitment target and report it to the roster."""
    values = single_values(CHANGE_TARGET, payload, decoded=decoded)
    if values is None or values.keys() != {1, 2, 3}:
        return []
    target, low, high = (values[tag] for tag in (1, 2, 3))
    if target == 0:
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
    body = command_type(TARGET_UPDATE)(f1=team_id, f2=target, f3=low, f4=high, f5=NO_ARMY).SerializeToString()
    return [(member["id"], TARGET_UPDATE, body) for member in local_party.members(database, team_id)]


def member_target(payload, *, message=KICK_MEMBER, decoded=None):
    """Read the member GUID shared by kick and leadership-change requests.

    Args:
        payload: Protobuf body carrying the selected member GUID in field 1.

    Returns:
        The requested role ID, or None for a malformed request.
    """
    values = single_values(message, payload, decoded=decoded)
    target = values.get(1, 0) if values else 0
    return target if 0 < target <= INT32_MAX else None


def join_request_target(payload, *, decoded=None):
    """Read the selected member from one ordinary-team application.

    Args:
        payload: Encoded request with single-member and ordinary-team flags.

    Returns:
        The selected member ID, or None for any other request shape.
    """
    values = single_values(REQUEST_JOIN, payload, decoded=decoded)
    if values and values.get(1) is True and values.get(3) is False and 0 < (target := values.get(2, 0)) <= INT32_MAX:
        return target
    return None


def accepted_applicant(payload, *, decoded=None):
    """Read the applicant from the native affirmative leader decision.

    Args:
        payload: Encoded applicant ID and consent value.

    Returns:
        The accepted applicant ID, or None for a malformed or unobserved decision.
    """
    values = single_values(ACCEPT_JOIN_REQUEST, payload, decoded=decoded)
    if values and values.get(2) == 1 and 0 < values.get(1, 0) <= INT32_MAX:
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
    return command_type(JOIN_REQUEST_PROMPT)(
        f1=applicant_id, f2=applicant["name"], f3=applicant["level"], f4=room[0], f5=room[1], f8=applicant["profession"]
    ).SerializeToString()


def join_applicant_state(applicant_id, team_id, active):
    """Build the applicant's ordinary-team state update.

    Args:
        applicant_id: Character receiving the state update.
        team_id: Ordinary team to which the character applied.
        active: Whether the application is being shown to the leader.

    Returns:
        Recipient ID, opcode and payload for the team update queue.
    """
    return (
        applicant_id,
        JOIN_APPLICANT_STATE,
        command_type(JOIN_APPLICANT_STATE)(f2=team_id, f3=active).SerializeToString(),
    )


def invite_response(payload, *, decoded=None):
    """Parse the invitee's decision and the pending invitation it identifies."""
    values = single_values(RESPOND, payload, decoded=decoded)
    if values is None:
        return None
    result, inviter, sign = (values.get(field, 0) for field in (1, 3, 5))
    if (
        values.get(1) not in (0, 1)
        or values.get(2, 0) < 0
        or (result and values.get(2, 0))
        or not 0 < inviter <= INT32_MAX
        or not 0 < sign <= INT32_MAX
        or values.get(6, NO_TARGET) != NO_TARGET
        or values.get(7, 0) != 0
    ):
        return None
    return inviter, sign, bool(result)


def invite_message(inviter, sign, room):
    """Encode the inviter, their current scene, and the reply correlation field."""
    return command_type(RECEIVE_INVITE)(
        f1=inviter["id"],
        f2=inviter["name"],
        f3=sign,
        f4=room[0],
        f5=room[1],
        f7=NO_TARGET,
        f8=inviter["id"],
        f9=inviter["name"],
        f10=NO_ARMY,
        f11=False,
    ).SerializeToString()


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
    attributes = Membership(f1=role_id, f21=team_id, f32=leader)
    if group:
        attributes.f40 = team_id
        attributes.f41 = leader
    return attributes.SerializeToString()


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
    parts = [TeamRoster(f1=team_id, f2=target, f3=low, f4=high).SerializeToString()]
    for member in members:
        active_room = rooms.get(member["id"])
        scene = scenes.get(member["scene_class"], default_scene)
        scene_class, instance = active_room or (scene.class_id, scene.instance)
        entry = TeamRoster(
            f5=[member["id"]],
            f6=[member["name"]],
            f7=[member["level"]],
            f8=[member["profession"]],
            f9=[member["hp"]],
            f10=[member["max_hp"]],
            f11=[scene_class],
            f12=[instance],
            f13=[member["x"]],
            f14=[member["y"]],
            f15=[member["z"]],
            f16=[0 if active_room else 2],
            f17=[member["sex"]],
            f20=[0],
        )
        parts.append(entry.SerializeToString())
    army_id = NO_ARMY
    if members and members[0]["is_group"]:
        army_id = team_id
        parts.append(TeamRoster(f25=[i // TEAM_SIZE for i in range(len(members))]).SerializeToString())
    parts.append(TEAM_ORIENTATIONS)
    parts.append(TeamRoster(f26=army_id, f40=partner_guids).SerializeToString())
    return b"".join(parts)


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
