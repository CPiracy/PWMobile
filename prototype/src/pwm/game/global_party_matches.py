"""Match two confirmed parties in the same local lobby."""

import sqlite3
from contextlib import ExitStack, closing, suppress
from dataclasses import replace
from socket import SHUT_RDWR
from threading import Lock
from time import monotonic

from pwm.events import record
from pwm.game import local_round
from pwm.game.local_match_queue import MatchQueue, PartyEntry
from pwm.game.local_party import party_for
from pwm.game.local_rules import RuleError


def snapshot(database, leader, peers, lobby):
    """Bind the leader's request to the current membership and live lobby."""
    party = party_for(database, leader)
    if party is None or party["leader_id"] != leader or party["is_group"]:
        return None
    roster = database.execute(
        """
        SELECT m.character_id, m.membership_id, s.hp FROM party_members m
        LEFT JOIN global_role_stats s ON s.character_id = m.character_id
        WHERE m.party_id = ? ORDER BY m.character_id != ?, m.character_id
    """,
        (party["id"], leader),
    ).fetchall()
    if len(roster) != 3 or roster[0][0] != leader:
        return None
    for role, membership, hp in roster:
        if hp == 0 or not membership or role not in peers:
            return None
        peer, player = peers[role]
        if (
            player.room != lobby
            or peer.role_selection_pending
            or peer.practice_aircraft is not None
            or peer.airbus_ride is not None
        ):
            return None
    members = tuple((role, membership) for role, membership, _ in roster)
    connections = tuple(peers[role][1] for role, _ in members)
    return PartyEntry(party["id"], party["leadership_revision"], members, lobby, connections)


class PartyMatches:
    """Serialize signup and consume a pair only after its assignments commit."""

    def __init__(self):
        """Keep pending entries and their lock local to this server."""
        self.queue = MatchQueue()
        self.lock = Lock()

    def signup(self, server, handler):
        """Recheck the initiating connection after releasing its account lock."""
        with self.lock:
            try:
                peers = server.team_peers()
                if handler.role_id not in peers or peers[handler.role_id][0] is not handler:
                    return
                lobby = peers[handler.role_id][1].room
                if lobby[0] != server.cuju_lobby.class_id:
                    return
                with closing(server.world.connect()) as database:
                    entry = snapshot(database, handler.role_id, peers, lobby)
                    if entry is None:
                        return

                    def valid(candidate):
                        """Check the waiting snapshot against the current roster."""
                        return snapshot(
                            database, candidate.role_ids[0], peers, candidate.lobby
                        ) == candidate and not local_round.has_active_round(
                            database, candidate.role_ids, server.world.clock()
                        )

                    self.queue.offer(
                        entry, monotonic(), valid, lambda first, second: self.admit(server, peers, first, second)
                    )
            except (sqlite3.Error, RuleError) as error:
                record("party_match_unavailable", role_id=handler.role_id, reason=type(error).__name__)

    @staticmethod
    def admit(server, peers, first, second):
        """Lock accounts in a stable order and commit all destinations before notifying anyone."""
        ids = first.role_ids + second.role_ids
        handlers = [peers[role][0] for role in ids]
        if len({peer.account.id for peer in handlers}) != len(ids):
            return False
        with ExitStack() as locks:
            for peer in sorted(handlers, key=lambda value: value.account.id):
                locks.enter_context(peer.account.lock)
            with server.team_lock, closing(server.world.connect()) as database, database:
                database.execute("BEGIN IMMEDIATE")
                if monotonic() >= first.deadline:
                    return False
                current = server.team_peers()
                if any(role not in current or current[role][1] is not peers[role][1] for role in ids):
                    return False
                if any(snapshot(database, team.role_ids[0], current, team.lobby) != team for team in (first, second)):
                    return False
                lobby = server.cuju_lobby
                arena = server.scenes[lobby.practice_admission.scene_class]
                round_id = local_round.start_team_round(
                    database, first.role_ids, second.role_ids, int(server.world.clock())
                )
                destination = replace(arena, instance=round_id, ball_round_id=round_id)
                roles = server.save_party_match(database, handlers, destination)
            for peer, role in zip(handlers, roles, strict=True):
                try:
                    peer.enter_scene(role, destination=destination)
                except (sqlite3.Error, OSError) as error:
                    record("party_match_reconnect", role_id=role["id"], reason=type(error).__name__)
                    with suppress(OSError):
                        peer.request.shutdown(SHUT_RDWR)
            return True
