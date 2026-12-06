"""Ordinary party packets and shared membership operations for Global 1.799.0."""

import local_party
from global_wire import blob, integer, real, scalar_fields


INVITE = 11649
RECEIVE_INVITE = 11422
RESPOND = 12720
ACCEPTED = 10936
SYNC_TEAM = 11665
LEAVE = 10775
INVITE_SECONDS = 30
TEAM_SIZE = 6
NO_TARGET = -1
NO_ARMY = -1
NO_TEAM = -1
UINT64_MAX = 2**64 - 1
INT32_MAX = 2**31 - 1
TEAM_ORIENTATIONS = (integer(21, 0) + integer(22, 0)) * TEAM_SIZE
CLEAR_ROSTER = integer(1, NO_TEAM) + TEAM_ORIENTATIONS + integer(26, NO_ARMY)


def invite_target(payload):
    """Parse a single-role invitation or a request to create a solo party."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if (len(fields) != len(values) or values.get(2, UINT64_MAX) != UINT64_MAX
            or any(values.get(field, 0) > INT32_MAX for field in (3, 4))):
        return None
    target = values.get(1, 0)
    if target == UINT64_MAX:
        return NO_TARGET
    return target if 0 < target <= INT32_MAX else None


def invite_response(payload):
    """Parse the invitee's decision and the pending invitation it identifies."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 2, 5: 0, 6: 0, 7: 0}))
        values = dict(fields)
        values.get(4, b"").decode("utf-8")
    except (IndexError, ValueError):
        return None
    result, inviter, sign = (values.get(field, 0) for field in (1, 3, 5))
    if (len(fields) != len(values) or values.get(1) not in (0, 1) or values.get(2, 0) > INT32_MAX
            or (result and values.get(2, 0)) or not 0 < inviter <= INT32_MAX or not 0 < sign <= INT32_MAX
            or values.get(6, UINT64_MAX) != UINT64_MAX or values.get(7, 0) != 0):
        return None
    return inviter, sign, bool(result)


def invite_message(inviter, sign, room):
    """Encode the inviter, their current scene, and the reply correlation field."""
    name = inviter["name"].encode("utf-8")
    return (integer(1, inviter["id"]) + blob(2, name) + integer(3, sign)
            + integer(4, room[0]) + integer(5, room[1]) + integer(7, NO_TARGET)
            + integer(8, inviter["id"]) + blob(9, name) + integer(10, NO_ARMY) + integer(11, 0))


def team_members(database, team_id):
    """Read Global character details in the roster order expected by the client."""
    return database.execute("""
        SELECT c.id, c.name, g.sex, g.profession, g.scene_class, g.x, g.y, g.z,
               COALESCE(s.level, 1) AS level, COALESCE(s.hp, 1) AS hp, COALESCE(s.max_hp, 1) AS max_hp
        FROM party_members m JOIN parties p ON m.party_id = p.id
        JOIN characters c ON m.character_id = c.id
        JOIN global_roles g ON c.id = g.character_id
        LEFT JOIN global_role_stats s ON c.id = s.character_id
        WHERE m.party_id = ?
        ORDER BY c.id != p.leader_id, c.id
    """, (team_id,)).fetchall()


def roster_message(team_id, members, rooms, scenes, default_scene):
    """Encode one complete team."""
    body = integer(1, team_id) + integer(2, NO_TARGET) + integer(3, 1) + integer(4, INT32_MAX)
    for member in members:
        active_room = rooms.get(member["id"])
        scene = scenes.get(member["scene_class"], default_scene)
        scene_class, instance = active_room or (scene.class_id, scene.instance)
        body += (integer(5, member["id"]) + blob(6, member["name"].encode("utf-8"))
                 + integer(7, member["level"]) + integer(8, member["profession"])
                 + integer(9, member["hp"]) + integer(10, member["max_hp"])
                 + integer(11, scene_class) + integer(12, instance)
                 + real(13, member["x"]) + real(14, member["y"]) + real(15, member["z"])
                 + integer(16, 0 if active_room else 2) + integer(17, member["sex"])
                 + integer(20, 0))
    return body + TEAM_ORIENTATIONS + integer(26, NO_ARMY)


def invite(database, inviter_id, invitee_id, now):
    """Issue a time-limited invitation using the existing party store."""
    current = local_party.party_for(database, inviter_id)
    if current and len(local_party.members(database, current["id"])) >= TEAM_SIZE:
        return None
    team_id = local_party.invite(database, inviter_id, invitee_id, now, lifetime=INVITE_SECONDS)
    return database.execute("""
        SELECT id FROM party_invites WHERE party_id = ? AND invitee_id = ? AND expires_at > ?
    """, (team_id, invitee_id, now)).fetchone()[0]


def respond(database, invitee_id, inviter_id, sign, accept, now):
    """Consume only a matching invitation and return the joined team on acceptance."""
    invite = database.execute("""
        SELECT party_id FROM party_invites JOIN parties ON parties.id = party_invites.party_id
        WHERE party_invites.id = ? AND invitee_id = ? AND leader_id = ? AND expires_at > ?
    """, (sign, invitee_id, inviter_id, now)).fetchone()
    if invite is None:
        return None
    team_id = invite["party_id"]
    if accept and len(local_party.members(database, team_id)) >= TEAM_SIZE:
        return None
    local_party.respond(database, invitee_id, sign, now, accept=accept)
    return team_id if accept else None
