"""Manage the opt-in Phoenix Vale readiness window for a live local party."""

from contextlib import ExitStack, suppress
from dataclasses import dataclass
from socket import SHUT_RDWR

from pwm.db.errors import Error
from pwm.db.party import match_roster
from pwm.db.roles import level
from pwm.events import record
from pwm.game import global_party, local_party
from pwm.game.global_party import TEAM_SIZE
from pwm.game.local_party import party_for
from pwm.game.local_rules import require
from pwm.protocol.catalog import command_type, request, single_values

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
OPEN_PAYLOAD = command_type(OPEN)(f1=DESTINATION, f2=1).SerializeToString()
VALE_QUEUE = "phoenix-vale"
AutoTeamResult = command_type(global_party.AUTO_TEAM_RESULT)
STOP_MATCHING = AutoTeamResult(f1=0, f2=-1).SerializeToString()


def solo_range(payload, *, decoded=None):
    """Read the unrestricted Global Vale search with six vacant positions."""
    if decoded is None:
        decoded = request(global_party.AUTO_TEAM_REQUEST, payload)
    if decoded is None:
        return None
    fields = {field.number: value for field, value in decoded.ListFields()}
    low, high = fields.get(4, 0), fields.get(5, 0)
    if not 15 <= low <= high <= global_party.INT32_MAX:
        return None
    expected = global_party.AutoTeamRequest(
        f1=global_party.PHOENIX_VALE_TARGET,
        f2=DESTINATION,
        f4=low,
        f5=high,
        f6=False,
        f7=[3] * TEAM_SIZE,
        f8=[-1] * TEAM_SIZE,
        f9=False,
    )
    return (low, high) if payload == expected.SerializeToString() else None


def _solo_candidates(database, peers, role_id, queue, bounds, now):
    """Select distinct accounts in arrival order for the configured roster.

    Returns:
        The other members of a complete group, an empty list while waiting,
        or None if the requesting player cannot join this queue.
    """
    handler, player = peers[role_id]
    low, high = bounds
    required = player.scene.phoenix_admission_roles

    def eligible(role):
        """Check online and party eligibility for the current encounter.

        Args:
            role: ID of the candidate character.

        Returns:
            True if the candidate is eligible in this room and character selection is complete.
        """
        if required and role not in required:
            return False
        if role not in peers or peers[role][0].role_selection_pending or peers[role][1].room != player.room:
            return False
        current = level(database, role)
        return (
            current is not None
            and max(low, player.scene.phoenix_min_level) <= current <= high
            and party_for(database, role) is None
        )

    if not eligible(role_id):
        return None
    accounts = {handler.account.id}
    roster = []
    for role, candidate in queue.items():
        if (
            candidate.destination == VALE_QUEUE
            and candidate.level_range == bounds
            and candidate.expires_at > now
            and candidate.account_id not in accounts
            and eligible(role)
        ):
            roster.append(role)
            accounts.add(candidate.account_id)
            if len(roster) + 1 == (player.scene.party_instance_size or len(required) or MIN_MEMBERS):
                return roster
    return []


def match_solo(server, peers, role_id, payload, *, decoded=None):
    """Stage a Vale party under the team lock and publish only committed membership."""
    handler, player = peers[role_id]
    bounds = solo_range(payload, decoded=decoded)
    if not bounds or not player.scene.phoenix_readiness:
        return []
    low, high = bounds
    now = server.world.clock()
    queue = server.world.matchmaking_queue.copy()
    prior = queue.get(role_id)
    if prior and (prior.proposal_id is not None or prior.destination != VALE_QUEUE):
        return []
    with server.world.transaction(write=True) as database:
        roster = _solo_candidates(database, peers, role_id, queue, bounds, now)
        if roster is None:
            return []
        entry = local_party.MatchEntry(
            handler.account.id, now + local_party.MATCH_WAIT_SECONDS, False, VALE_QUEUE, level_range=bounds
        )
        if prior is None or prior.expires_at <= now or prior.level_range != bounds:
            queue.pop(role_id, None)
            queue[role_id] = entry
        if not roster:
            body = AutoTeamResult(f1=1, f2=global_party.PHOENIX_VALE_TARGET, f3=DESTINATION).SerializeToString()
            updates = [(role_id, global_party.AUTO_TEAM_RESULT, body)]
        else:
            roster.append(role_id)
            team_id = local_party.create_matched_party(database, queue, roster, None)
            target = command_type(global_party.CHANGE_TARGET)(
                f1=global_party.PHOENIX_VALE_TARGET, f2=low, f3=high
            ).SerializeToString()
            require(global_party.change_target(database, roster[0], target), "match_target_unavailable")
            updates = [(role, global_party.AUTO_TEAM_RESULT, STOP_MATCHING) for role in roster[:-1]]
            updates.extend(server.team_updates(database, team_id, peers))
    server.world.matchmaking_queue = queue
    return updates


@dataclass
class Attempt:
    """Bind the countdown to the original team membership and scene players."""

    leader: int
    signature: tuple
    peers: dict
    deadline: float
    ready: set[int]
    outcome: str | None = None
    destination: int = DESTINATION

    def publish(self, server, *, initial=False, admitting=False):
        """Send aligned roster and status fields to the original scene players.

        Args:
            server: Local Global game server hosting the party.
            initial: Whether to open a ready window instead of refreshing it.
            admitting: Whether the same roles can change scenes before delivery.
        """
        body = command_type(VIEW)(
            f1=list(self.peers),
            f2=[CLOSED if self.outcome else int(role in self.ready) for role in self.peers],
            f3=self.destination,
            f6=initial,
        ).SerializeToString()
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
    readiness: "Readiness"


class Readiness:
    """Own transient ready checks and the optional authored copy admission."""

    def __init__(self, admission_roles=(), party_size=None, *, source=SOURCE, destination=DESTINATION, dungeon=None):
        """Start with no window and the optional fixed admission roster."""
        self.attempts = {}
        self.admission_roles = frozenset(admission_roles)
        self.party_size = party_size or len(self.admission_roles)
        self.source = source
        self.destination = destination
        self.dungeon = dungeon

    @property
    def is_admission(self):
        """Return whether a unanimous roster enters an authored room."""
        return bool(self.party_size or self.dungeon is not None)

    def has_source(self, scene, position):
        """Verify the route's acknowledged public origin and the leader's approach."""
        if self.dungeon is None:
            return scene.phoenix_readiness
        return scene.class_id == self.source and scene.reaches_objective(position, self.dungeon.entrance)

    def handle(self, server, handler, message, payload, *, decoded=None):
        """Open an authored check or process one answer from its active connection.

        Args:
            server: Local Global game server handling the request.
            handler: Connection that owns the requesting role.
            message: Native open or answer opcode.
            payload: Unmasked native fields.
            decoded: Optional model from the TCP dispatcher.

        Returns:
            A deferred assignment after unanimous approval, or None.
        """
        values = single_values(message, payload, decoded=decoded)
        if values is None or values.keys() != {1, 2}:
            return
        choice = values.get(2)
        if (
            values.get(1) != self.destination
            or not (choice == 1 or message == ANSWER and choice == NO)
            or not handler.scene_acknowledged
            or handler.role_selection_pending
            or (self.dungeon is None and not handler.scene.phoenix_readiness)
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
                        if self.is_admission:
                            return Admission(party, attempt, self)
                    else:
                        attempt.publish(server)
                return

    def permits(self, role_id):
        """Check a participant against the optional list of eligible characters."""
        return self.is_admission and (not self.admission_roles or role_id in self.admission_roles)

    def accepts(self, roles):
        """Check the current team size and every participant before admission."""
        if self.dungeon is not None:
            return self.dungeon.minimum_members <= len(roles) <= TEAM_SIZE
        return bool(roles) and len(roles) == self.party_size and all(self.permits(role) for role in roles)

    def _open_check(self, server, handler, now, peers):
        """Start a single ready check for the current eligible party.

        Args:
            server: Local Global game server hosting the party.
            handler: Connection opening the ready window as the leader.
            now: Current time from the world clock.
            peers: Snapshot of the live game handlers and scene players.
        """
        if self.is_admission:
            deadline = server.scenes[self.destination].copy_deadline
            if deadline is not None and now >= deadline:
                return
        leader = handler.role_id
        state = self._snapshot(server, leader, peers)
        if state is None:
            return
        party, signature, roster = state
        if self.is_admission and not self.accepts(roster):
            return
        if roster[leader][0] is not handler or any(
            party == existing or roster.keys() & attempt.peers.keys() for existing, attempt in self.attempts.items()
        ):
            return
        attempt = Attempt(leader, signature, roster, now + WINDOW_SECONDS, {leader}, destination=self.destination)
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
        destination = server.scenes[self.destination]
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
                    roles = (
                        server.persist_phoenix_admission(entries, destination, ready_deadline=attempt.deadline)
                        if self.dungeon is None
                        else server.persist_ready_admission(
                            entries, destination, self, ready_deadline=attempt.deadline, leader_id=attempt.leader
                        )
                    )
                    if roles is None:
                        return
                    attempt.outcome = "admitted"
            except Error as error:
                record("game_phoenix_admission_unavailable", party_id=party, reason=type(error).__name__)
                return

            with server.world.transaction() as database:
                destination = server.assigned_copy(database, roles[0])
            if destination is None:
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
        attempt.publish(server, admitting=outcome == "ready" and self.is_admission)
        record("game_phoenix_readiness_closed", party_id=party, outcome=outcome)

    def _snapshot(self, server, leader, peers):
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
        if leader_peer is None or not self.has_source(leader_peer[1].scene, leader_peer[0].position):
            return None
        with server.world.transaction() as database:
            membership = party_for(database, leader)
            if membership is None or membership["leader_id"] != leader:
                return None
            party = membership["id"]
            members = match_roster(database, party, leader)
        room = leader_peer[1].room
        minimum = leader_peer[1].scene.phoenix_min_level if self.dungeon is None else self.dungeon.minimum_level
        if not MIN_MEMBERS <= len(members) <= TEAM_SIZE or any(
            level < minimum or role not in peers or peers[role][0].role_selection_pending or peers[role][1].room != room
            for role, _, _, level in members
        ):
            return None
        signature = membership["leadership_revision"], tuple((role, revision) for role, revision, _, _ in members)
        return party, signature, {role: peers[role] for role, _, _, _ in members}
