"""Resolve flag contests and Werewolf meetings from server-observed actions."""

from collections import Counter

from pwm.db import activity_matches as store
from pwm.db import missions
from pwm.db.errors import IntegrityError
from pwm.db.roles import owned_role
from pwm.game.global_combat import SHOW_DAMAGE, TARGET_DAMAGE_FROM_PLAYER
from pwm.game.global_missions import MISSION_STATE, MissionArea, mission_target_state
from pwm.protocol.catalog import command_type

FLAG, START_MEETING, VOTE, ABSTAIN = 10308, 10830, 10529, 10938
REQUESTS = frozenset((FLAG, START_MEETING, VOTE, ABSTAIN))
FLAG_BEGIN, FLAG_CANCEL, FLAG_FINISH = 101, 102, 103
WOLF_TYPE, WOLF_STATE, WOLF_ALIVE, WOLF_RESULT = 10920, 12943, 12073, 10951
MEETING_START, MEETING_STOP = 10059, 12861
FLAG_RESULT, FLAG_SCORE, FLAG_STATE, FLAG_UPDATE = 10398, 10848, 11161, 10513
VOID_RESULT, VOID_SCORE, VOID_STATE = 11616, 10330, 12492
VOID_FLAG_STATE = 10307
SCORE_CHANNELS = {
    "heavenfall_war": (FLAG_STATE, FLAG_SCORE),
    "void_war": (VOID_STATE, VOID_SCORE),
}
RESULT_CHANNELS = {"heavenfall_war": FLAG_RESULT, "void_war": VOID_RESULT, "werewolf": WOLF_RESULT}
MATCH_HEALTH = 100
DELIVERY_RADIUS = 0.9


def saved_role(board, db, handler):
    """Read the selected role only through its authenticated account."""
    return owned_role(db, handler.account.id, handler.role_id)


def living(roster):
    """Return participants that can still act in the current phase."""
    return {
        key: member
        for key, member in roster.items()
        if member["entered"] and not member["withdrew"] and member["health"] > 0
    }


def active(board, db, role, scene, now):
    """Validate instance and phase before accepting a contribution."""
    state = board.context(db, role, scene)
    if state is None:
        return None
    match, quest, _, member = state
    if (
        match["result"] is not None
        or match["ready_at"] is None
        or not match["ready_at"] <= now < match["deadline"]
        or not member["entered"]
        or not member["health"]
        or not board.valid_membership(db, quest.activity_match, member)
    ):
        return None
    return state


def settle(board, db, match, quest, winner, roster):
    """Freeze the final result and all eligible quest progress together."""
    if not store.update_match(db, match["id"], result=winner, channel_role=None, channel_at=None):
        return
    checked = {
        key: member
        for key, member in roster.items()
        if member["contributed"]
        and member["entered"]
        and not member["withdrew"]
        and board.valid_membership(db, quest.activity_match, member)
    }
    if winner == -1 or len(checked) < 2:
        return
    if quest.activity_match.kind != "werewolf" and {row["side"] for row in checked.values()} != {1, 2}:
        return
    for role_id in checked:
        store.update_member(db, match["id"], role_id, qualified=True)
        if (
            missions.mission_stage(db, role_id, quest.mission_id) == missions.ACCEPTED
            and quest.prerequisite_met(db, role_id)
            and not quest.advance(db, role_id, missions.ACCEPTED, missions.COMPLETED)
        ):
            raise IntegrityError("Could not save an eligible activity result")


def flag_at(board, quest, scene, point):
    """Use one checked neutral flag and its grounded action radius."""
    marker = board.flags[quest.mission_id]
    return scene.reaches_objective(point, MissionArea(marker.position, quest.activity_match.strike_radius))


def flag(board, db, state, role, scene, action, now):
    """Commit a capture only after an uninterrupted, nearby channel."""
    match, quest, roster, member = state
    instance, role_id, side = match["id"], role["id"], member["side"]
    if quest.activity_match.kind == "werewolf":
        return
    current = match["channel_role"] == role_id
    if current and action == FLAG_CANCEL:
        store.update_match(db, instance, channel_role=None, channel_at=None)
        return
    peers = board.server.team_peers()
    if (
        match["flag_owner"] is not None
        or not flag_at(board, quest, scene, tuple(role[axis] for axis in "xyz"))
        or not any(
            peer["side"] != side
            and peer_id in peers
            and peers[peer_id][1].room == (scene.class_id, scene.instance)
            and board.valid_membership(db, quest.activity_match, peer)
            for peer_id, peer in living(roster).items()
        )
    ):
        return
    if action == FLAG_BEGIN:
        if match["channel_role"] is None or now >= match["channel_at"] + quest.activity_match.capture_seconds * 3:
            store.update_match(db, instance, channel_role=role_id, channel_at=now)
        return
    if action != FLAG_FINISH or not current or now < match["channel_at"] + quest.activity_match.capture_seconds:
        return
    store.update_match(db, instance, flag_side=side, flag_owner=role_id, channel_role=None, channel_at=None)
    store.update_member(db, instance, role_id, contributed=True)


def move(board, db, role, scene, position):
    """Cancel an interrupted channel or score a carrier's grounded return."""
    state = board.context(db, role, scene)
    if state is None or tuple(role[axis] for axis in "xyz") == position:
        return
    match, quest, roster, member = state
    if match["channel_role"] == role["id"] and not flag_at(board, quest, scene, position):
        store.update_match(db, match["id"], channel_role=None, channel_at=None)
    if match["flag_owner"] != role["id"] or not active(board, db, role, scene, int(board.server.world.clock())):
        return
    rule, side = quest.activity_match, member["side"]
    point = scene.spawn if rule.spawn_points is None else tuple(rule.spawn_points[side - 1])
    if not scene.reaches_objective(position, MissionArea(point, DELIVERY_RADIUS)):
        return
    score = "score_a" if side == 1 else "score_b"
    value = match[score] + 1
    store.update_match(db, match["id"], flag_side=0, flag_owner=None, **{score: value})
    if value >= rule.target_score and {row["side"] for row in roster.values() if row["contributed"]} == {1, 2}:
        settle(board, db, match, quest, side, roster)


def settle_wolves(board, db, match, quest, roster):
    """End the round when the wolf is eliminated or equal in numbers."""
    population = Counter(member["side"] for member in living(roster).values())
    if not population[1]:
        settle(board, db, match, quest, 0, roster)
    elif population[1] >= population[0]:
        settle(board, db, match, quest, 1, roster)


def meeting(board, db, match, quest, roster, now):
    """Resolve the majority of living voters, then allow an independent meeting."""
    voters = living(roster)
    votes = Counter(row["vote"] for row in voters.values() if row["vote"] in voters)
    if votes:
        target, count = votes.most_common(1)[0]
        if count > len(voters) // 2:
            store.update_member(db, match["id"], target, health=0)
    store.update_match(db, match["id"], meeting_until=None, meeting_role=None, ready_at=now + 3)
    store.reset_votes(db, match["id"])
    settle_wolves(board, db, match, quest, store.members(db, match["id"]))


def handle(board, handler, message, values):
    """Apply one status-checked flag or Werewolf request."""
    now = int(board.server.world.clock())
    with board.server.world.transaction(write=True) as db:
        role = saved_role(board, db, handler)
        state = active(board, db, role, handler.scene, now)
        if state is None:
            return
        match, quest, roster, member = state
        if message == FLAG and values == {1: 1, 2: values.get(2)}:
            flag(board, db, state, role, handler.scene, values[2], now)
        elif quest.activity_match.kind == "werewolf":
            instance, role_id = match["id"], role["id"]
            deadline = match["meeting_until"]
            if message == START_MEETING and not values and deadline is None:
                store.reset_votes(db, instance)
                store.update_match(
                    db, instance, meeting_until=now + quest.activity_match.meeting_seconds, meeting_role=role_id
                )
            elif deadline is not None and now < deadline and member["vote"] is None:
                target = values.get(1)
                if message == ABSTAIN and not values:
                    target = 0
                elif message != VOTE or values.keys() != {1} or target == role_id or target not in living(roster):
                    return
                store.update_member(db, instance, role_id, vote=target, contributed=True)
                roster = store.members(db, instance)
                if all(row["vote"] is not None for row in living(roster).values()):
                    meeting(board, db, match, quest, roster, now)


def strike(board, handler, skill_id, target_id):
    """Apply a verified attack to an opponent's match-local health."""
    if target_id not in handler.visible_scene_players or target_id == handler.role_id:
        return
    server, scene = board.server, handler.scene
    endpoint = server.team_peers().get(target_id)
    if endpoint is None or endpoint[1].room != (scene.class_id, scene.instance):
        return
    peer, _ = endpoint
    now = server.world.clock()
    with server.world.transaction(write=True) as db:
        role = saved_role(board, db, handler)
        state = active(board, db, role, scene, int(now))
        target = saved_role(board, db, peer)
        if (
            state is None
            or target is None
            or (target["scene_class"], target["scene_instance"]) != (scene.class_id, scene.instance)
        ):
            return
        match, quest, roster, member = state
        rule = quest.activity_match
        victim = living(roster).get(target_id)
        skill = server.basic_attack_for(role)
        wolf = rule.kind == "werewolf"
        if (
            victim is None
            or victim["side"] == member["side"]
            or (wolf and member["side"] != 1)
            or skill is None
            or skill.skill_id != skill_id
            or now * 1000 < member["next_hit_ms"]
            or match["meeting_until"] is not None
            or not board.valid_membership(db, rule, victim)
            or not scene.reaches_objective(
                tuple(role[axis] for axis in "xyz"),
                MissionArea(tuple(target[axis] for axis in "xyz"), min(rule.strike_radius, skill.effect.radius)),
            )
        ):
            return
        instance = match["id"]
        damage = victim["health"] if wolf else min(victim["health"], skill.effect.damage)
        if damage <= 0:
            return
        health = victim["health"] - damage
        store.update_member(
            db, instance, role["id"], contributed=True, next_hit_ms=int(now * 1000) + skill.effect.cooldown_ms
        )
        store.update_member(
            db, instance, target_id, health=health, recover_at=int(now) + 5 if not health and not wolf else None
        )
        if match["channel_role"] == target_id:
            store.update_match(db, instance, channel_role=None, channel_at=None)
        if not health and match["flag_owner"] == target_id:
            store.update_match(db, instance, flag_side=0, flag_owner=None)
        if wolf:
            settle_wolves(board, db, match, quest, store.members(db, instance))
    effect = command_type(SHOW_DAMAGE)(f1=target_id, f2=TARGET_DAMAGE_FROM_PLAYER, f3=damage)
    handler.reply(SHOW_DAMAGE, effect)
    peer.reply(SHOW_DAMAGE, effect)


def tick(board, handler):
    """Advance time-dependent phases and publish only committed state changes."""
    now = int(board.server.world.clock())
    with board.server.world.transaction() as db:
        state = board.context(db, saved_role(board, db, handler), handler.scene)
    if state is None:
        return
    match, quest, roster, member = state
    due = match["result"] is None and (
        match["deadline"] <= now
        or (match["meeting_until"] is not None and match["meeting_until"] <= now)
        or any(row["recover_at"] is not None and row["recover_at"] <= now for row in roster.values())
    )
    if due:
        state = advance_clock(board, handler, now)
        if state is None:
            return
        match, quest, roster, member = state
    publish(board, handler, match, quest, roster, member, now)


def advance_clock(board, handler, now):
    """Resolve expiry, the vote deadline and temporary battlefield knockouts."""
    with board.server.world.transaction(write=True) as db:
        role = saved_role(board, db, handler)
        state = board.context(db, role, handler.scene)
        if state is None:
            return None
        match, quest, roster, _ = state
        if match["result"] is None:
            if match["deadline"] <= now:
                a, b = match["score_a"], match["score_b"]
                if quest.activity_match.kind == "werewolf":
                    decided = any(row["contributed"] for row in roster.values())
                    winner = 1 if decided else -1
                else:
                    winner = (1 if a > b else 2 if b > a else 0) if a or b else -1
                settle(board, db, match, quest, winner, roster)
            elif match["meeting_until"] is not None and match["meeting_until"] <= now:
                meeting(board, db, match, quest, roster, now)
            for key, row in roster.items():
                if row["recover_at"] is not None and row["recover_at"] <= now:
                    store.update_member(db, match["id"], key, health=MATCH_HEALTH, recover_at=None)
        return board.context(db, role, handler.scene)


def publish(board, handler, match, quest, roster, member, now):
    """Send each phase, score or outcome once per connection."""
    rule, instance = quest.activity_match, match["id"]
    deadline, result = match["meeting_until"], match["result"]
    state = 0 if match["ready_at"] is None else 1 if now < match["ready_at"] else 2
    snapshot = (
        instance,
        state,
        deadline,
        result,
        match["flag_side"],
        match["score_a"],
        match["score_b"],
        match["channel_role"],
        tuple(living(roster)),
    )
    previous = handler.activity_match_snapshot
    if snapshot == previous:
        return
    handler.activity_match_snapshot = snapshot
    if rule.kind == "werewolf":
        if previous is None or previous[0] != instance:
            handler.reply(WOLF_STATE, command_type(WOLF_STATE)(f1=1))
            handler.reply(WOLF_TYPE, command_type(WOLF_TYPE)(f1=[handler.role_id], f2=[member["side"]]))
        if deadline is not None and (previous is None or deadline != previous[2]):
            handler.reply(
                MEETING_START,
                command_type(MEETING_START)(
                    f1=deadline - rule.meeting_seconds,
                    f2=match["meeting_role"],
                    f3=now,
                ),
            )
        elif deadline is None and previous is not None and previous[2] is not None:
            handler.reply(MEETING_STOP, command_type(MEETING_STOP)())
        peers = board.server.team_peers()
        positions = [
            (role, peer.position)
            for role in living(roster)
            if (entry := peers.get(role)) is not None and (peer := entry[0]).scene.instance == instance
        ]
        handler.reply(
            WOLF_ALIVE,
            command_type(WOLF_ALIVE)(
                f1=[role for role, _ in positions],
                f2=[point[0] for _, point in positions],
                f3=[point[1] for _, point in positions],
                f4=[point[2] for _, point in positions],
            ),
        )
    else:
        is_void = rule.kind == "void_war"
        state_op, score_op = SCORE_CHANNELS[rule.kind]
        handler.reply(
            state_op, command_type(state_op)(f1=state, f2=max(0, match["deadline"] - now), f3=match["deadline"])
        )
        for side, score in ((1, match["score_a"]), (2, match["score_b"])):
            handler.reply(score_op, command_type(score_op)(f1=side, f2=score))
        marker = board.flags[quest.mission_id]
        if is_void:
            handler.reply(
                VOID_FLAG_STATE,
                command_type(VOID_FLAG_STATE)(
                    f1=marker.server_id,
                    f2=match["channel_role"] or 0,
                    f3=match["flag_side"],
                    f4=2 if match["channel_role"] else 1,
                    f5=rule.capture_seconds,
                ),
            )
        else:
            x, y, z = marker.position
            handler.reply(
                FLAG_UPDATE, command_type(FLAG_UPDATE)(f1={"f1": match["flag_owner"] or 0, "f2": x, "f3": y, "f4": z})
            )
    if result is not None and (previous is None or previous[3] is None or previous[0] != instance):
        opcode = RESULT_CHANNELS[rule.kind]
        handler.reply(opcode, command_type(opcode)(f1=result))
        if member["qualified"]:
            handler.reply(MISSION_STATE, mission_target_state(quest.mission_id, missions.COMPLETED))
