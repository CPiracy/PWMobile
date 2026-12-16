"""Manage the opt-in Phoenix Vale readiness window for a live local party."""

from contextlib import ExitStack, closing, suppress
from dataclasses import dataclass
from socket import SHUT_RDWR
from sqlite3 import Error

from pwm.events import record
from pwm.game.global_party import TEAM_SIZE
from pwm.game.local_party import party_for
from pwm.protocol.global_wire import integer, scalar_fields

MIN_MEMBERS = 3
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


@dataclass
class Attempt:
    """Bind the countdown to the original team membership and scene players."""

    leader: int
    signature: tuple
    peers: dict
    deadline: float
    ready: set[int]
    outcome: str | None = None

    def publish(self, server, *, initial=False, admitting=False):
        """Send aligned roster and status fields to the original scene players.

        Args:
            server: Local Global game server hosting the party.
            initial: Whether to open a ready window instead of refreshing it.
            admitting: Whether the same roles can change scenes before delivery.
        """
        body = b"".join(integer(1, role) for role in self.peers)
        body += b"".join(integer(2, CLOSED if self.outcome else int(role in self.ready)) for role in self.peers)
        body += integer(3, DESTINATION) + integer(6, int(initial))
        if admitting:
            for role, (peer, _) in self.peers.items():
                peer.write_reply(VIEW, body, expected_present_role=role)
        else:
            server.send_team_updates(self.peers, ((role, VIEW, body) for role in self.peers))


@dataclass(frozen=True)
class Admission:
    """Defer a unanimous admission until the responding account lock is released."""

    party_id: int
    attempt: Attempt


class Readiness:
    """Own transient ready checks and the optional authored copy admission."""

    def __init__(self, admission_roles=()):
        """Start with no window and the optional fixed admission roster."""
        self.attempts = {}
        self.admission_roles = frozenset(admission_roles)

    def handle(self, server, handler, message, payload):
        """Open an authored check or process one answer from its active connection.

        Args:
            server: Local Global game server handling the request.
            handler: Connection that owns the requesting role.
            message: Native open or answer opcode.
            payload: Unmasked native fields.

        Returns:
            A deferred assignment after unanimous approval, or None.
        """
        try:
            first, second = scalar_fields(payload, wire_types={1: 0, 2: 0})
        except (IndexError, ValueError):
            return
        values = dict((first, second))
        choice = values.get(2)
        if (
            values.get(1) != DESTINATION
            or not (choice == 1 or message == ANSWER and choice == NO)
            or not handler.scene_acknowledged
            or handler.role_selection_pending
            or not handler.scene.phoenix_readiness
        ):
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
                if choice == NO:
                    self._close(server, party, attempt, "refused")
                elif role not in attempt.ready:
                    attempt.ready.add(role)
                    if len(attempt.ready) == len(attempt.peers):
                        self._close(server, party, attempt, "ready")
                        if self.admission_roles:
                            return Admission(party, attempt)
                    else:
                        attempt.publish(server)
                return

    def _open_check(self, server, handler, now, peers):
        """Start a single ready check for the current eligible party.

        Args:
            server: Local Global game server hosting the party.
            handler: Connection opening the ready window as the leader.
            now: Current time from the world clock.
            peers: Snapshot of the live game handlers and scene players.
        """
        if self.admission_roles:
            deadline = server.scenes[DESTINATION].copy_deadline
            if deadline is not None and now >= deadline:
                return
        leader = handler.role_id
        state = self._snapshot(server, leader, peers)
        if state is None:
            return
        party, signature, roster = state
        if self.admission_roles and roster.keys() != self.admission_roles:
            return
        if roster[leader][0] is not handler or any(
            party == existing or roster.keys() & attempt.peers.keys() for existing, attempt in self.attempts.items()
        ):
            return
        attempt = Attempt(leader, signature, roster, now + WINDOW_SECONDS, {leader})
        self.attempts[party] = attempt
        attempt.publish(server, initial=True)

    def admit(self, server, admission):
        """Commit one agreed roster before publishing any scene assignments.

        Input processing holds one account lock. Here all involved accounts
        are locked in order before rechecking the live roster under team_lock.
        A connection that fails after commit must rejoin its saved scene.

        Args:
            server: Local Global game server hosting the ready check.
            admission: Deferred assignment returned by the final answer.
        """
        attempt = admission.attempt
        party = admission.party_id
        handlers = tuple(peer for peer, _ in attempt.peers.values())
        destination = server.scenes[DESTINATION]
        with ExitStack() as locks:
            for handler in sorted(handlers, key=lambda peer: peer.account.id):
                locks.enter_context(handler.account.lock)
            try:
                with server.team_lock:
                    if (
                        self.attempts.get(party) is not attempt
                        or attempt.outcome != "ready"
                        or server.world.clock() >= attempt.deadline
                        or self._snapshot(server, attempt.leader, server.team_peers())
                        != (party, attempt.signature, attempt.peers)
                        or any(peer.practice_aircraft is not None or peer.airbus_ride is not None for peer in handlers)
                    ):
                        return
                    entries = tuple((peer.account.id, role) for role, (peer, _) in attempt.peers.items())
                    roles = server.persist_phoenix_admission(entries, destination, ready_deadline=attempt.deadline)
                    if roles is None:
                        return
                    attempt.outcome = "admitted"
            except Error as error:
                record("game_phoenix_admission_unavailable", party_id=party, reason=type(error).__name__)
                return

            record("game_phoenix_party_admitted", party_id=party, instance=destination.instance)
            for peer, role in zip(handlers, roles, strict=True):
                try:
                    peer.enter_scene(role, destination=destination)
                except (Error, OSError) as error:
                    if peer.account.game_socket is peer.request:
                        peer.account.game_socket = None
                    with suppress(OSError):
                        peer.request.shutdown(SHUT_RDWR)
                    record("game_phoenix_assignment_interrupted", role_id=role["id"], reason=type(error).__name__)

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

    def _close(self, server, party, attempt, outcome):
        """Record one outcome and dismiss the original clients' windows.

        Args:
            server: Local Global game server hosting the party.
            party: ID of the party whose check ends.
            attempt: Active ready check for that party.
            outcome: Reason the check ended, including unanimous readiness.
        """
        attempt.outcome = outcome
        attempt.publish(server, admitting=outcome == "ready" and bool(self.admission_roles))
        record("game_phoenix_readiness_closed", party_id=party, outcome=outcome)

    @staticmethod
    def _snapshot(server, leader, peers):
        """Read the eligible party roster and bind it to one live source room.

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
            members = tuple(
                tuple(row)
                for row in database.execute(
                    """
                SELECT m.character_id, m.membership_id, COALESCE(s.level, 1)
                FROM party_members AS m LEFT JOIN global_role_stats AS s ON s.character_id = m.character_id
                WHERE m.party_id = ? ORDER BY m.character_id != ?, m.character_id
            """,
                    (party, leader),
                )
            )
        room = leader_peer[1].room
        minimum = leader_peer[1].scene.phoenix_min_level
        if not MIN_MEMBERS <= len(members) <= TEAM_SIZE or any(
            level < minimum or role not in peers or peers[role][0].role_selection_pending or peers[role][1].room != room
            for role, _, level in members
        ):
            return None
        signature = membership["leadership_revision"], tuple((role, revision) for role, revision, _ in members)
        return party, signature, {role: peers[role] for role, _, _ in members}
