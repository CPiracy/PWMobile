"""Manage the opt-in Phoenix Vale readiness window for a live local party."""

from contextlib import closing
from dataclasses import dataclass
from sqlite3 import Error

from global_wire import integer
from local_endpoints import record
from local_party import party_for


SOURCE = 6
DESTINATION = 43
OPEN = 10426
ANSWER = 10137
VIEW = 11354
NO = 2
CLOSED = 4
WINDOW_SECONDS = 15
RETRY_BUFFER_SECONDS = 2
OPEN_PAYLOAD = integer(1, DESTINATION) + integer(2, 1)
NO_PAYLOAD = integer(1, DESTINATION) + integer(2, NO)


@dataclass
class Attempt:
    """Bind the countdown to the original team membership and scene players."""

    leader: int
    signature: tuple
    peers: dict
    deadline: float
    ready: set[int]
    outcome: str | None = None

    def publish(self, server, *, initial=False):
        """Send aligned roster and status fields to the original scene players.

        Args:
            server: Local Global game server hosting the party.
            initial: Whether to open a ready window instead of refreshing it.
        """
        body = b"".join(integer(1, role) for role in self.peers)
        body += b"".join(integer(2, CLOSED if self.outcome else int(role in self.ready)) for role in self.peers)
        body += integer(3, DESTINATION) + integer(6, int(initial))
        server.send_team_updates(self.peers, ((role, VIEW, body) for role in self.peers))


class Readiness:
    """Own transient ready checks and keep their original response window closed on retry."""

    def __init__(self):
        """Start with no pending or recently completed attempts."""
        self.attempts = {}

    def handle(self, server, handler, message, payload):
        """Open an authored check or process one answer from its active connection.

        Args:
            server: Local Global game server handling the request.
            handler: Connection that owns the requesting role.
            message: Native open or answer opcode.
            payload: Unmasked native fields.
        """
        valid_payloads = (OPEN_PAYLOAD,) if message == OPEN else (OPEN_PAYLOAD, NO_PAYLOAD)
        if (payload not in valid_payloads or not handler.scene_acknowledged
                or handler.role_selection_pending or not handler.scene.phoenix_readiness):
            return
        with server.team_lock:
            now = server.world.clock()
            peers = server.team_peers()
            try:
                self._advance_locked(server, now, peers)
                if message == OPEN:
                    self._open_check(server, handler, now, peers)
                    return
            except Error as error:
                record("game_phoenix_readiness_unavailable", reason=type(error).__name__)
                return
            role = handler.role_id
            for party, attempt in self.attempts.items():
                peer = attempt.peers.get(role)
                if attempt.outcome is not None or peer is None or peer[0] is not handler:
                    continue
                if payload == NO_PAYLOAD:
                    self._close(server, party, attempt, "refused")
                elif role not in attempt.ready:
                    attempt.ready.add(role)
                    if len(attempt.ready) == len(attempt.peers):
                        self._close(server, party, attempt, "ready")
                    else:
                        attempt.publish(server)
                return

    def _open_check(self, server, handler, now, peers):
        """Start a single ready check for the current three acknowledged members.

        Args:
            server: Local Global game server hosting the party.
            handler: Connection opening the ready window as the leader.
            now: Current time from the world clock.
            peers: Snapshot of the live game handlers and scene players.
        """
        leader = handler.role_id
        state = self._snapshot(server, leader, peers)
        if state is None:
            return
        party, signature, roster = state
        if roster[leader][0] is not handler or any(
            party == existing or roster.keys() & attempt.peers.keys() for existing, attempt in self.attempts.items()
        ):
            return
        attempt = Attempt(leader, signature, roster, now + WINDOW_SECONDS, {leader})
        self.attempts[party] = attempt
        attempt.publish(server, initial=True)

    def advance(self, server):
        """Close expired checks and retire their retry guards between requests.

        Args:
            server: Local Global game server providing its clock and connections.
        """
        if not self.attempts:
            return
        try:
            with server.team_lock:
                self._advance_locked(server, server.world.clock(), server.team_peers())
        except Error as error:
            record("game_phoenix_readiness_unavailable", reason=type(error).__name__)

    def _advance_locked(self, server, now, peers):
        """Invalidate a changed party or session while the team lock is held.

        Keep terminal attempts through the client countdown plus two seconds
        for its final timeout frame, since answers carry no attempt identifier.

        Args:
            server: Local Global game server hosting the party.
            now: Current time from the world clock.
            peers: Snapshot of the live game handlers and scene players.
        """
        for party, attempt in tuple(self.attempts.items()):
            if attempt.outcome is None:
                if now >= attempt.deadline:
                    self._close(server, party, attempt, "expired")
                elif self._snapshot(server, attempt.leader, peers) != (party, attempt.signature, attempt.peers):
                    self._close(server, party, attempt, "party_changed")
            if now >= attempt.deadline + RETRY_BUFFER_SECONDS:
                del self.attempts[party]

    @staticmethod
    def _close(server, party, attempt, outcome):
        """Record one outcome and dismiss the original clients' windows.

        Args:
            server: Local Global game server hosting the party.
            party: ID of the party whose check ends.
            attempt: Active ready check for that party.
            outcome: Reason the check ended, including unanimous readiness.
        """
        attempt.outcome = outcome
        attempt.publish(server)
        record("game_phoenix_readiness_closed", party_id=party, outcome=outcome)

    @staticmethod
    def _snapshot(server, leader, peers):
        """Read the exact three-member roster and bind it to one live source room.

        Args:
            server: Local Global game server hosting the party.
            leader: Role expected to lead the party.
            peers: Snapshot of the live game handlers and scene players.

        Returns:
            Party ID, membership revision signature, and ordered original
            scene players, or None when the party cannot start or remain ready.
        """
        leader_peer = peers.get(leader)
        if leader_peer is None or not leader_peer[1].scene.phoenix_readiness:
            return None
        with closing(server.world.connect()) as database, database:
            database.execute("BEGIN")
            membership = party_for(database, leader)
            if membership is None or membership["leader_id"] != leader:
                return None
            party = membership["id"]
            members = tuple(tuple(row) for row in database.execute("""
                SELECT character_id, membership_id FROM party_members
                WHERE party_id = ? ORDER BY character_id != ?, character_id
            """, (party, leader)))
        room = leader_peer[1].room
        if len(members) != 3 or any(
            role not in peers or peers[role][0].role_selection_pending or peers[role][1].room != room
            for role, _ in members
        ):
            return None
        signature = membership["leadership_revision"], members
        return party, signature, {role: peers[role] for role, _ in members}
