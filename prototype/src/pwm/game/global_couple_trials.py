"""Verify recurring couple trials against one accepted partnership and two missions."""

from pwm.db import couple_trials, missions, partners
from pwm.db.errors import IntegrityError
from pwm.db.roles import owned_role
from pwm.game import global_world_time

ensure_schema = couple_trials.ensure_schema
GESTURE_WINDOW_SECONDS = 6


def _assignment(database, partnership, day, quest):
    """Read the canonical assignment of the linked mission IDs."""
    first, second = sorted((quest.mission_id, quest.paired_mission_id))
    return couple_trials.assignment(database, partnership.id, day, first, second)


def mission_admission(game, database, role, quest, scene, *, commit):
    """Require the current marriage, a local contact and the correct trial assignment."""
    contact = quest.turn_in_npc if commit else quest.npc
    if not game.saved_mission_contact_reached(database, role, scene, contact):
        return None
    role_id = role["id"]
    partnership = partners.accepted(database, role_id)
    if partnership is None:
        return None
    day = (
        missions.current_daily_attempt(database, role_id, quest.mission_id)
        if commit
        else global_world_time.world_day(game.world.clock())
    )
    current = _assignment(database, partnership, day, quest)
    if current is None:
        return None if commit else partnership
    if not current.includes(role_id, quest.mission_id) or (
        commit and not (current.completed and current.joined(role_id))
    ):
        return None
    return partnership


def reserve(database, partnership, role_id, quest):
    """Record the two mission assignments alongside the character's acceptance."""
    peer = partnership.recipient_id if role_id == partnership.proposer_id else partnership.proposer_id
    day = missions.current_daily_attempt(database, role_id, quest.mission_id)
    first, second = sorted(((quest.mission_id, role_id), (quest.paired_mission_id, peer)))
    couple_trials.reserve(database, partnership.id, day, first, second)
    current = _assignment(database, partnership, day, quest)
    if current is None or not current.includes(role_id, quest.mission_id):
        raise IntegrityError("Could not reserve the accepted couple mission")
    couple_trials.participation(database, current, role_id, joined=True)


def previous_assignment(database, role_id, quest):
    """Find this role's still-valid reservation for the stored acceptance."""
    partnership = partners.accepted(database, role_id)
    day = missions.current_daily_attempt(database, role_id, quest.mission_id)
    if partnership is None or day is None:
        return None
    current = _assignment(database, partnership, day, quest)
    return (
        current
        if current is not None and current.includes(role_id, quest.mission_id) and current.joined(role_id)
        else None
    )


def prepare_acceptance(database, account_id, role_id, quest, now):
    """Free unpaid stale progress at a fresh manual admission."""
    stage = missions.mission_stage(database, role_id, quest.mission_id)
    if stage not in (missions.ACCEPTED, missions.COMPLETED):
        return
    current = previous_assignment(database, role_id, quest)
    if current is None or (not current.completed and current.day < global_world_time.world_day(now)):
        abandon(database, account_id, role_id, quest, current=current)


def abandon(database, account_id, role_id, quest, *, current):
    """Remove a pending personal acceptance without discarding paid history."""
    if not quest.can_abandon or current is not None and current.completed:
        return False
    if not missions.discard_unpaid_daily_attempt(database, account_id, role_id, quest.mission_id):
        return False
    if current is not None:
        couple_trials.participation(database, current, role_id, joined=False)
    return True


def _role_ready(handler, database, quest):
    """Verify persisted position and the acknowledged, grounded session."""
    if not handler.local_action_ready():
        return False
    role = owned_role(database, handler.account.id, handler.role_id)
    return (
        role is not None
        and role["hp"] > 0
        and handler.server.public_walk_contact(database, role, quest, handler.scene, quest.action, inclusive=False)
    )


def _pending(database, role_id, mission_id, day):
    """Verify this role still has the matching accepted daily attempt."""
    return (
        missions.mission_stage(database, role_id, mission_id) == missions.ACCEPTED
        and missions.current_daily_attempt(database, role_id, mission_id) == day
    )


def _peer_handler(game, role_id):
    """Find the peer connection for verification in the same world transaction."""
    with game.connections_lock:
        return next(
            (
                peer
                for peer in game.connections
                if peer.role_id == role_id and peer.scene_acknowledged and not peer.role_selection_pending
            ),
            None,
        )


def perform_gesture(handler, quest):
    """Apply two independent native gestures within one shared attempt."""
    game, role_id = handler.server, handler.role_id
    now = game.world.clock()
    day = global_world_time.world_day(now)
    with game.world.transaction(write=True) as database:
        if not _role_ready(handler, database, quest) or not _pending(database, role_id, quest.mission_id, day):
            return False
        partnership = partners.accepted(database, role_id)
        current = _assignment(database, partnership, day, quest) if partnership is not None else None
        if (
            current is None
            or current.completed
            or not current.includes(role_id, quest.mission_id)
            or current.participants != 3
        ):
            return False
        peer_id, peer_mission_id = current.peer(role_id)
        peer = _peer_handler(game, peer_id)
        peer_quest = game.missions[peer_mission_id]
        if (
            peer is None
            or peer.scene is not handler.scene
            or not _pending(database, peer_id, peer_mission_id, day)
            or not _role_ready(peer, database, peer_quest)
        ):
            return False
        handler.couple_gesture_proof = current.id, now, handler.position
        proof = peer.couple_gesture_proof
        if (
            proof is None
            or proof[0] != current.id
            or proof[2] != peer.position
            or not 0 <= now - proof[1] <= GESTURE_WINDOW_SECONDS
        ):
            return True
        if not (
            quest.advance(database, role_id, missions.ACCEPTED, missions.COMPLETED)
            and peer_quest.advance(database, peer_id, missions.ACCEPTED, missions.COMPLETED)
        ):
            raise IntegrityError("Could not commit both partners' completed gestures")
        couple_trials.complete(database, current.id)
    handler.couple_gesture_proof = peer.couple_gesture_proof = None
    handler.publish_completed_mission(quest.mission_id)
    peer.publish_completed_mission(peer_mission_id)
    return True
