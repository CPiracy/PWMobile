"""Form a sworn circle only with current and individually confirmed participants."""

from dataclasses import dataclass, field
from threading import Lock
from unicodedata import category

from pwm.db import missions
from pwm.db import party as parties
from pwm.db import sworn_circles as store
from pwm.db.roles import owned_role
from pwm.protocol.catalog import command_type, exact_arguments, single_values

TRY_CREATE, TRY_RESULT = 12280, 11469
CREATE, CREATE_FAILED, CREATED = 11151, 10467, 11209
CONFIRM, INVITE = 11202, 11087
OWN_CIRCLE, CIRCLE_SYNC = 12677, 10622
COMMANDS = frozenset((TRY_CREATE, CREATE, CONFIRM, OWN_CIRCLE))
PROPOSAL_SECONDS = 60


@dataclass
class Proposal:
    """Snapshot the partner roster, contact and independently consenting roles."""

    mission_id: int
    chief_id: int
    chief_name: str
    members: tuple
    scene: tuple[int, int]
    party_id: int
    leadership_revision: int
    name: str
    deadline: float
    confirmed: set[int] = field(default_factory=set)


def name_allowed(name):
    """Bound the client-visible circle name without accepting control characters."""
    return (
        isinstance(name, str)
        and 1 <= len(name.strip()) <= 24
        and not any(category(letter).startswith("C") for letter in name)
    )


class Brotherhood:
    """Serve the creation dialogue and keep ownership independent of the party."""

    def __init__(self, server, lessons):
        """Use only the attached native circle formation objectives."""
        if any(
            lesson.npc is None or lesson.access is None or not 3 <= lesson.character_objective.target <= 6
            for lesson in lessons
        ):
            raise ValueError("Sworn circle formation requires a public contact, level and roster size")
        self.server = server
        self.lessons = lessons
        self.pending = {}
        self.lock = Lock()

    def snapshot(self, database, handler, *, quest=None):
        """Check the leader's current party, saved position and living members."""
        chief = owned_role(database, handler.account.id, handler.role_id)
        if chief is None:
            return None
        role_id = chief["id"]
        party = parties.party_for(database, role_id)
        if party is None or party["leader_id"] != role_id or party["is_group"]:
            return None
        if quest is None:
            quest = next(
                (
                    lesson
                    for lesson in self.lessons
                    if missions.mission_stage(database, role_id, lesson.mission_id) == missions.ACCEPTED
                ),
                None,
            )
        if (
            quest is None
            or missions.mission_stage(database, role_id, quest.mission_id) != missions.ACCEPTED
            or not quest.prerequisite_met(database, role_id)
        ):
            return None
        peers = self.server.team_peers()
        roster = parties.match_roster(database, party["id"], role_id)
        if not quest.character_objective.target <= len(roster) <= 6 or roster[0][0] != role_id:
            return None
        result = []
        accounts = set()
        for character, enrollment, hp, _ in roster:
            if not hp or not enrollment or character not in peers or store.membership(database, character):
                return None
            peer, player = peers[character]
            if (
                peer.account.id in accounts
                or peer.scene is not handler.scene
                or peer.role_selection_pending
                or not peer.scene_acknowledged
            ):
                return None
            role = owned_role(database, peer.account.id, character)
            if (
                role is None
                or role["level"] < quest.access.min_level
                or not self.server.saved_mission_contact_reached(database, role, handler.scene, quest.npc)
            ):
                return None
            accounts.add(peer.account.id)
            result.append((character, enrollment, role["name"], role["profession"], role["sex"]))
        return quest, chief, party, tuple(result)

    def publish_invitation(self, proposal):
        """Send the actual invite confirmation panel to each still connected candidate."""
        peers = self.server.team_peers()
        packet = command_type(INVITE)(f6=proposal.chief_id)
        for role_id, _, name, profession, sex in proposal.members:
            packet.f1.append(role_id)
            packet.f2.append(name)
            packet.f3.append(profession)
            packet.f4.append(sex)
            packet.f5.append(role_id in proposal.confirmed)
        for role_id, *_ in proposal.members:
            if role_id in peers:
                peer, player = peers[role_id]
                peer.reply(INVITE, packet, expected_player=player)

    def publish_membership(self, handler):
        """Send a durable roster snapshot after creation and on later requests."""
        with self.server.world.transaction() as database:
            circle = store.membership(database, handler.role_id)
            if circle is None:
                return
            roster = store.members(database, circle["id"])
        packet = command_type(CIRCLE_SYNC)(
            f1=circle["id"], f2=circle["name"], f3=circle["chief_id"], f4=0, f5=circle["created_at"], f6=0
        )
        for index, role in enumerate(roster, 1):
            packet.f7.append(role["id"])
            packet.f8.append(role["name"])
            packet.f9.append(role["profession"])
            packet.f10.append(role["level"])
            packet.f11.append(0)
            packet.f12.append(index)
            packet.f13.append(0)
            packet.f14.append(role["sex"])
            packet.f15.append("")
        handler.reply(CIRCLE_SYNC, packet)

    def handle(self, handler, opcode, payload, decoded):
        """Dispatch the reviewed circle creation and durable roster requests."""
        if opcode == OWN_CIRCLE:
            if exact_arguments(decoded, payload):
                self.publish_membership(handler)
            return
        with self.lock:
            now = self.server.world.clock()
            self.pending = {leader: p for leader, p in self.pending.items() if p.deadline > now}
            if opcode == CONFIRM:
                self.confirm(handler, single_values(opcode, payload, decoded=decoded))
            else:
                self.open_creation(handler, opcode, payload, decoded, now)

    def open_creation(self, handler, opcode, payload, decoded, now):
        """Open creation only for the current valid leader at the assigned contact."""
        values = single_values(opcode, payload, decoded=decoded) if opcode == CREATE else None
        if opcode == TRY_CREATE and not exact_arguments(decoded, payload):
            return
        if opcode == CREATE:
            if not values or values.keys() - {1, 2}:
                return
            if values.get(2) is True:
                self.pending.pop(handler.role_id, None)
                return
            if not name_allowed(values.get(1)) or handler.role_id in self.pending:
                return
        with self.server.world.transaction() as database:
            result = self.snapshot(database, handler)
        if opcode == TRY_CREATE:
            handler.reply(TRY_RESULT, command_type(TRY_RESULT)(f1=0 if result else 1))
            return
        if result is None:
            handler.reply(CREATE_FAILED, command_type(CREATE_FAILED)(f1=1))
            return
        quest, chief, party, members = result
        proposal = Proposal(
            quest.mission_id,
            chief["id"],
            chief["name"],
            members,
            (handler.scene.class_id, handler.scene.instance),
            party["id"],
            party["leadership_revision"],
            values[1].strip(),
            now + PROPOSAL_SECONDS,
            {chief["id"]},
        )
        self.pending[chief["id"]] = proposal
        self.publish_invitation(proposal)

    def confirm(self, handler, values):
        """Consume a matching confirmation and commit one unanimous circle."""
        if not values or values.keys() != {1, 2, 3}:
            return
        proposal = self.pending.get(values[2])
        if proposal is None or values[3] != proposal.chief_name:
            return
        members = {member[0] for member in proposal.members}
        if handler.role_id not in members - proposal.confirmed:
            return
        if not values[1]:
            self.pending.pop(proposal.chief_id, None)
            return
        peers = self.server.team_peers()
        chief, _ = peers.get(proposal.chief_id, (None, None))
        if chief is None or chief.scene is not handler.scene:
            return
        settled = False
        with self.server.world.transaction(write=True) as database:
            lesson = self.server.missions[proposal.mission_id]
            current = self.snapshot(database, chief, quest=lesson)
            if (
                current is None
                or (chief.scene.class_id, chief.scene.instance) != proposal.scene
                or current[3] != proposal.members
                or (current[2]["id"], current[2]["leadership_revision"])
                != (proposal.party_id, proposal.leadership_revision)
            ):
                self.pending.pop(proposal.chief_id, None)
                return
            proposal.confirmed.add(handler.role_id)
            if proposal.confirmed == members:
                store.create(database, proposal.chief_id, proposal.name, members, int(self.server.world.clock()))
                for role_id in members:
                    if missions.mission_stage(database, role_id, lesson.mission_id) == missions.ACCEPTED:
                        lesson.advance(database, role_id, missions.ACCEPTED, missions.COMPLETED)
                settled = True
        if not settled:
            self.publish_invitation(proposal)
            return
        self.pending.pop(proposal.chief_id, None)
        for role_id in sorted(members):
            peer, player = peers[role_id]
            peer.reply(CREATED, command_type(CREATED)(), expected_player=player)
            self.publish_membership(peer)
            peer.sync_missions()
