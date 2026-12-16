"""Collect Guild League confirmations from a live army at Patriot."""

import sqlite3
from contextlib import ExitStack, closing, suppress
from dataclasses import dataclass
from math import dist
from socket import SHUT_RDWR

from pwm.events import record
from pwm.game import local_party
from pwm.protocol.global_wire import integer

REQUEST = 12674
AGREE = 10422
REFUSE = 11646
LEAVE_LOUNGE = 13059
SYNC = 12110
PATRIOT = 3415
LOUNGE = 517
READY_SECONDS = 20
MIN_MEMBERS = 18
MAX_MEMBERS = 24


@dataclass
class Signup:
    """Hold only the current poll, bound to the exact memberships and scene entries."""

    team: int
    revision: int
    members: tuple
    players: tuple
    deadline: float
    states: dict[int, int]

    def packet(self, created):
        """Encode role IDs and their states in the same leader-first order."""
        return (
            b"".join(integer(1, role) for role in self.states)
            + b"".join(integer(2, state) for state in self.states.values())
            + integer(3, int(created))
        )


def roster(database, party, peers, lounge):
    """Check all roster slots, including offline roles and unanswered guild invitations.

    Args:
        database: Connection in the current read transaction.
        party: Converted army membership with its current leader.
        peers: Active scene entries keyed by role.
        lounge: Optional preparation scene with configured armies.

    Returns:
        Ordered membership records and scene identities, or None for an ineligible roster.
    """
    members = tuple(
        database.execute(
            """
        SELECT m.character_id, m.membership_id, g.guild_id, g.membership_id, s.level >= 55
        FROM party_members m
        LEFT JOIN local_guild_relationships g ON g.character_id = m.character_id AND g.accepted = 1
        LEFT JOIN global_role_stats s ON s.character_id = m.character_id
        WHERE m.party_id = ? ORDER BY m.character_id != ?, m.character_id
    """,
            (party["id"], party["leader_id"]),
        )
    )
    if not MIN_MEMBERS <= len(members) <= MAX_MEMBERS or members[0][0] != party["leader_id"]:
        return None
    admission = lounge.practice_admission if lounge else None
    if admission and not admission.accepts_army(members[0][2], (row[0] for row in members)):
        return None
    players = []
    for role, membership, guild, accepted, eligible in members:
        if not membership or not accepted or guild != members[0][2] or not eligible or role not in peers:
            return None
        peer, player = peers[role]
        if (
            peer.role_selection_pending
            or peer.practice_aircraft is not None
            or peer.airbus_ride is not None
            or (players and player.room != players[0].room)
        ):
            return None
        players.append(player)
    return members, tuple(players)


def expire(server):
    """Release expired scene references even when no further requests arrive."""
    if server.guild_signups:
        with server.team_lock:
            now = server.world.clock()
            for team, poll in list(server.guild_signups.items()):
                if poll.deadline <= now:
                    del server.guild_signups[team]


def handle(server, handler, message, payload):
    """Start or answer the readiness vote at Patriot.

    Args:
        server: Local game server holding outstanding votes under the team lock.
        handler: Connection submitting its own decision.
        message: Guild League signup, agreement or refusal.
        payload: Type one on signup and empty for a participant response.

    Returns:
        The unanimous vote for admission after releasing the sender's account lock.
    """
    created = message == REQUEST
    if payload != (integer(1, 1) if created else b""):
        return
    with server.team_lock:
        peers = server.team_peers()
        role = handler.role_id
        if role not in peers or peers[role][0] is not handler:
            return
        now = server.world.clock()
        polls = server.guild_signups
        with closing(server.world.connect()) as database:
            database.execute("BEGIN")
            party = local_party.party_for(database, role)
            if party is None or not party["is_group"]:
                return
            team = party["id"]
            current = roster(database, party, peers, server.scenes.get(LOUNGE))
        poll = polls.get(team)
        revision = party["leadership_revision"]
        if poll and (now >= poll.deadline or poll.revision != revision or current != (poll.members, poll.players)):
            del polls[team]
            poll = None
        if current is None:
            return
        if created:
            if (
                poll
                or role != party["leader_id"]
                or handler.scene.class_id == LOUNGE
                or not any(
                    npc.data_id == PATRIOT and dist(handler.position, npc.position) <= 6 for npc in handler.scene.npcs
                )
            ):
                return
            members, players = current
            states = {row[0]: int(row[0] == role) for row in members}
            polls[team] = poll = Signup(team, revision, members, players, now + READY_SECONDS, states)
        else:
            if poll is None or poll.states.get(role) != 0:
                return
            poll.states[role] = 1 if message == AGREE else 2
            if message == REFUSE:
                del polls[team]
        packet = poll.packet(created)
        for recipient in poll.states:
            peer, player = peers[recipient]
            peer.write_reply(SYNC, packet, expected_player=player)
        if all(state == 1 for state in poll.states.values()):
            return poll


def admit(server, poll):
    """Move the entire confirmed army to the configured Big World lounge.

    Acquire accounts in a stable order before the team lock. A broken connection
    after commit recovers from its saved assignment on the next login.

    Args:
        server: Local server with the source and preparation scene profiles.
        poll: Unanimous vote bound to the original players.
    """
    destination = server.scenes.get(LOUNGE)
    peers = server.team_peers()
    if any(role not in peers for role in poll.states):
        return
    handlers = [peers[role][0] for role in poll.states]
    if len({peer.account.id for peer in handlers}) != len(handlers):
        return
    with ExitStack() as locks:
        for peer in sorted(handlers, key=lambda member: member.account.id):
            locks.enter_context(peer.account.lock)
        try:
            with server.team_lock, closing(server.world.connect()) as database, database:
                if server.guild_signups.get(poll.team) is not poll:
                    return
                del server.guild_signups[poll.team]
                if destination is None or destination.exit_to != poll.players[0].scene.class_id:
                    return
                database.execute("BEGIN IMMEDIATE")
                leader = handlers[0].role_id
                party = local_party.party_for(database, leader)
                if (
                    party is None
                    or party["id"] != poll.team
                    or not party["is_group"]
                    or party["leader_id"] != leader
                    or party["leadership_revision"] != poll.revision
                    or server.world.clock() >= poll.deadline
                    or roster(database, party, server.team_peers(), destination) != (poll.members, poll.players)
                ):
                    return
                roles = server.save_league_entry(database, handlers, destination)
        except sqlite3.Error as error:
            record("game_league_entry_failed", team=poll.team, reason=type(error).__name__)
            return
        for peer, role in zip(handlers, roles, strict=True):
            try:
                peer.enter_scene(role, destination=destination)
            except (sqlite3.Error, OSError) as error:
                record("game_league_reconnect", role_id=role["id"], reason=type(error).__name__)
                with suppress(OSError):
                    peer.request.shutdown(SHUT_RDWR)
