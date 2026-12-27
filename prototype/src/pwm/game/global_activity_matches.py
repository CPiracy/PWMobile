"""Match local players and restore their guarded activity rooms."""

from dataclasses import replace
from itertools import combinations
from random import SystemRandom
from threading import RLock

from pwm.db import activity_matches as store
from pwm.db import guild, missions
from pwm.db.roles import owned_role
from pwm.game import global_activity_play as play
from pwm.game.global_guild_commissions import CommissionBoard
from pwm.protocol.catalog import command_type, single_values

SIGNUP_LIST, SIGNUP, ENTER, CANCEL, LEAVE = 11311, 11400, 12446, 11270, 10905
SIGNUP_INFO, MATCH_INFO, CANCEL_INFO = 12243, 11228, 11940
VOID_LOBBY, VOID_SIGNUP, VOID_ENTER, VOID_CANCEL = 10517, 12488, 12707, 10687
VOID_SIGNED, VOID_READY, VOID_TICKET, VOID_CANCELED = 10281, 11195, 12776, 11990
WOLF_OPEN, WOLF_SIGNUP, WOLF_CANCEL = 11558, 12121, 12671
WOLF_OPENED, WOLF_READY, WOLF_TICKET = 12544, 10585, 11552
REQUESTS = (
    frozenset(
        {
            SIGNUP_LIST,
            SIGNUP,
            ENTER,
            CANCEL,
            LEAVE,
            VOID_LOBBY,
            VOID_SIGNUP,
            VOID_ENTER,
            VOID_CANCEL,
            WOLF_OPEN,
            WOLF_SIGNUP,
            WOLF_CANCEL,
        }
    )
    | play.REQUESTS
)
SIGNUP_ID = 1
READY_SECONDS = 45
QUEUE_SECONDS = 90
WELCOME_SECONDS = 2
HEALTH = 100


def allies(db, role_id):
    """Return the guild and the representative of its active coalition."""
    own = guild.membership(db, role_id)
    if own is None:
        return None
    current = own["id"]
    coalition = {current}
    frontier = [current]
    for member in frontier:
        for relation in guild.relations(db, member):
            if relation["kind"] != "pact" or relation["status"] != "active":
                continue
            other = relation["second_guild_id"] if relation["first_guild_id"] == member else relation["first_guild_id"]
            if other not in coalition:
                coalition.add(other)
                frontier.append(other)
    return (current, min(coalition)) if len(coalition) > 1 else None


def lineup(kind, players, size):
    """Choose one full roster, keeping allied guilds on the same side."""
    if len(players) < size:
        return ()
    if kind == "werewolf":
        chosen = players[:size]
        wolf = SystemRandom().choice(chosen)[0]
        return tuple((role, int(role == wolf), pact) for role, pact in chosen)
    if kind == "heavenfall_war":
        return tuple((role, 1 + index % 2, pact) for index, (role, pact) in enumerate(players[:size]))
    by_pact = {}
    for role, pact in players:
        by_pact.setdefault(pact[1], []).append((role, pact))
    for group_a, group_b in combinations(by_pact.values(), 2):
        half = size // 2
        if len(group_a) >= half and len(group_b) >= half:
            return tuple(
                (role, side, pact) for side, group in ((1, group_a), (2, group_b)) for role, pact in group[:half]
            )
    return ()


class ActivityBoard:
    """Own enabled activity routes and their connection-bound signup queues."""

    def __init__(self, server, quests):
        """Check scene ownership, contact validity and mounted objectives."""
        self.server = server
        self.kinds, self.rooms, self.flags = {}, set(), {}
        self.lock = RLock()
        self.queue = {}
        self.ready_wolves = {}
        for quest in quests:
            rule = quest.activity_match
            room = server.scenes.get(rule.scene_class)
            source = server.scenes.get(quest.npc.scene_class)
            lobby = server.scenes.get(rule.lobby_scene)
            if (
                not server.scene_players
                or rule.kind in self.kinds
                or room is None
                or source is None
                or not source.supports_public_return
                or not source.accepts_entry_position(quest.npc.area.position, source.ground_profile)
                or room.exit_to != source.class_id
                or room.personal_copy
                or room.arrival_only
                or room.copy_progress
                or room.requires_solo_admission
                or not room.accepts_entry_position(room.spawn, room.ground_profile)
                or any(
                    not room.accepts_entry_position(tuple(point), room.ground_profile)
                    for point in rule.spawn_points or ()
                )
                or room.class_id in server.copy_event_quests
                or rule.lobby_scene
                and (lobby is None or lobby.exit_to != source.class_id or lobby.class_id == room.class_id)
            ):
                raise ValueError(f"Activity {quest.mission_id} needs an available room and public return")
            if rule.flag_actor is not None:
                marker = next((npc for npc in room.npcs if npc.server_id == rule.flag_actor and npc.force == 1), None)
                if marker is None or not room.accepts_entry_position(marker.position, room.ground_profile):
                    raise ValueError(f"Activity {quest.mission_id} needs its grounded flag actor")
                self.flags[quest.mission_id] = marker
            self.kinds[rule.kind] = quest
            self.rooms.add(room.class_id)
            self.queue[quest.mission_id] = {}

    @staticmethod
    def can_accept(db, role_id, quest):
        """Check the verified equivalent of each client instruction."""
        rule = quest.activity_match
        if rule.briefing is not None:
            return store.briefing_seen(db, role_id, rule.briefing)
        if rule.kind == "void_war":
            return allies(db, role_id) is not None
        return True

    def at_contact(self, db, handler, role, quest):
        """Require the mounted mentor or the dedicated Void War lounge."""
        if role is None or not role["hp"] or role["scene_class"] != handler.scene.class_id:
            return False
        return (
            handler.scene.class_id == quest.activity_match.lobby_scene
            and role["scene_instance"] in (None, handler.scene.instance)
            or self.server.saved_mission_contact_reached(db, role, handler.scene, quest.npc)
        )

    def eligibility(self, db, handler, quest):
        """Check a live signed character and return its optional alliance assignment."""
        if not CommissionBoard.active_connection(handler):
            return None
        role_id = handler.role_id
        role = owned_role(db, handler.account.id, role_id)
        stage = missions.mission_stage(db, role_id, quest.mission_id)
        if (
            not self.at_contact(db, handler, role, quest)
            or stage not in (missions.ACCEPTED, missions.TURNED_IN)
            or not self.can_accept(db, role_id, quest)
            or not quest.prerequisite_met(db, role_id)
        ):
            return None
        return allies(db, role_id) if quest.activity_match.kind == "void_war" else ()

    def signup(self, handler, quest):
        """Make a bounded ready roster out of distinct authenticated accounts."""
        rule, server = quest.activity_match, self.server
        role_id, key = handler.role_id, quest.mission_id
        now = int(server.world.clock())
        tickets = []
        with self.lock:
            queue = self.queue[key]
            with server.world.transaction(write=True) as db:
                if self.eligibility(db, handler, quest) is None:
                    return
                waiting = store.pending(db, role_id, key, now)
                if waiting:
                    tickets = [(handler, waiting, store.members(db, waiting["id"])[role_id])]
                else:
                    if role_id not in queue or queue[role_id][0] is not handler:
                        queue[role_id] = (handler, now + QUEUE_SECONDS)
                    eligible = {}
                    accounts = set()
                    for player, (peer, deadline) in tuple(queue.items()):
                        pact = self.eligibility(db, peer, quest) if deadline > now else None
                        if pact is None:
                            queue.pop(player)
                        elif peer.account.id not in accounts:
                            accounts.add(peer.account.id)
                            eligible[player] = pact
                    selected = lineup(rule.kind, list(eligible.items()), rule.players)
                    if selected:
                        roster = [
                            dict(
                                role_id=player,
                                side=side,
                                guild_id=pact[0] if pact else None,
                                coalition_id=pact[1] if pact else None,
                                health=HEALTH,
                            )
                            for player, side, pact in selected
                        ]
                        instance = store.begin(db, key, rule.scene_class, roster, now + READY_SECONDS)
                        assignment = store.match(db, instance)
                        tickets = [(queue.pop(member["role_id"])[0], assignment, member) for member in roster]
            if not tickets:
                if rule.kind == "void_war":
                    handler.reply(VOID_SIGNED, command_type(VOID_SIGNED)(f1=0))
                elif rule.kind == "werewolf":
                    handler.reply(WOLF_READY, command_type(WOLF_READY)(f1=len(queue), f2=rule.players))
            elif rule.kind == "werewolf":
                self.ready_wolves = {key: deadline for key, deadline in self.ready_wolves.items() if deadline > now}
                self.ready_wolves.update((member["role_id"], match["deadline"]) for _, match, member in tickets)
        for peer, match, member in tickets:
            self.publish_ticket(peer, quest, match, member)

    @staticmethod
    def publish_ticket(handler, quest, match, member):
        """Send the mode-specific ticket without letting a client pick the assigned side."""
        rule = quest.activity_match
        if rule.kind == "heavenfall_war":
            handler.reply(
                MATCH_INFO,
                command_type(MATCH_INFO)(
                    f1=rule.scene_class,
                    f2=match["id"],
                    f3=match["id"],
                    f4=member["side"],
                    f5=SIGNUP_ID,
                    f6=1,
                    f7=rule.players // 2,
                    f8=rule.players // 2,
                    f9=match["deadline"],
                ),
            )
        elif rule.kind == "void_war":
            handler.reply(VOID_READY, command_type(VOID_READY)(f1=READY_SECONDS))
            handler.reply(
                VOID_TICKET,
                command_type(VOID_TICKET)(f1=rule.scene_class, f2=match["id"], f3=member["side"], f4=0),
            )
        else:
            handler.reply(WOLF_TICKET, command_type(WOLF_TICKET)())

    def cancel(self, handler, quest):
        """Remove a waiting player or revoke their unused ready ticket."""
        role_id, key = handler.role_id, quest.mission_id
        with self.lock, self.server.world.transaction(write=True) as db:
            self.queue[key].pop(role_id, None)
            if quest.activity_match.kind == "werewolf":
                self.ready_wolves.pop(role_id, None)
            match = store.pending(db, role_id, key, int(self.server.world.clock()))
            if match:
                member = store.members(db, match["id"])[role_id]
                if not member["entered"]:
                    store.update_member(db, match["id"], role_id, withdrew=True)
                    store.update_match(db, match["id"], result=-1)
        if quest.activity_match.kind == "heavenfall_war":
            handler.reply(CANCEL_INFO, command_type(CANCEL_INFO)(f1=SIGNUP_ID, f2=True, f3=0))
        elif quest.activity_match.kind == "void_war":
            handler.reply(VOID_CANCELED, command_type(VOID_CANCELED)(f1=0))

    def admit(self, handler, quest, values=None):
        """Use the server-assigned ticket and commit the exact room destination."""
        server, rule = self.server, quest.activity_match
        role_id, key = handler.role_id, quest.mission_id
        now = int(server.world.clock())
        with server.world.transaction(write=True) as db:
            if self.eligibility(db, handler, quest) is None:
                return
            match = store.pending(db, role_id, key, now)
            if match is None:
                return
            roster = store.members(db, match["id"])
            member = roster[role_id]
            if member["assigned"] or not self.valid_membership(db, rule, member):
                return
            ticket = {1: SIGNUP_ID, 2: rule.scene_class, 3: match["id"], 4: match["id"], 5: member["side"]}
            if values is not None and values != ticket:
                return
            destination = replace(server.scenes[rule.scene_class], instance=match["id"])
            role = owned_role(db, handler.account.id, role_id)
            point = destination.spawn
            if rule.spawn_points is not None:
                seat = list(roster).index(role_id) if rule.kind == "werewolf" else member["side"] - 1
                point = tuple(rule.spawn_points[seat])
            role = server.save_copy_position(db, handler.account.id, role, destination, position=point)
            store.update_member(db, match["id"], role_id, assigned=True)
        handler.enter_scene(role, destination=destination, entry_position=point)
        return True

    @staticmethod
    def valid_membership(db, rule, member):
        """Prevent swapped or dissolved Void War alliances from using an old ticket."""
        return rule.kind != "void_war" or allies(db, member["role_id"]) == (member["guild_id"], member["coalition_id"])

    def acknowledge(self, handler):
        """Start the clock only after every assigned participant acknowledges the room."""
        now = int(self.server.world.clock())
        with self.server.world.transaction(write=True) as db:
            role = owned_role(db, handler.account.id, handler.role_id)
            state = self.context(db, role, handler.scene)
            if state is None:
                return
            match, quest, roster, member = state
            if match["result"] is not None or match["deadline"] <= now or member["entered"]:
                return
            store.update_member(db, match["id"], role["id"], entered=True)
            if all(row["entered"] and not row["withdrew"] for key, row in roster.items() if key != role["id"]):
                store.update_match(
                    db,
                    match["id"],
                    ready_at=now + WELCOME_SECONDS,
                    deadline=now + WELCOME_SECONDS + quest.activity_match.duration_seconds,
                )

    def context(self, db, role, scene):
        """Locate the exact saved instance and its original participant."""
        if role is None or (role["scene_class"], role["scene_instance"]) != (scene.class_id, scene.instance):
            return None
        match = store.match(db, scene.instance)
        quest = (
            self.server.missions.get(match["mission_id"]) if match and match["scene_class"] == scene.class_id else None
        )
        if quest is None or quest.activity_match is None:
            return None
        roster = store.members(db, match["id"])
        member = roster.get(role["id"])
        if member is None or not member["assigned"] or member["withdrew"]:
            return None
        return match, quest, roster, member

    def exit(self, db, account, role, quest=None):
        """Save the reviewed public return or recover an invalid room assignment."""
        destination = self.server.scenes[
            quest.npc.scene_class if quest else self.server.scenes[role["scene_class"]].exit_to
        ]
        role = self.server.save_copy_position(
            db, account, role, destination, position=quest.npc.area.position if quest else None
        )
        return role, destination

    def leave(self, handler):
        """Withdraw a participant and return without creating a completion."""
        account, role_id = handler.account.id, handler.role_id
        with self.server.world.transaction(write=True) as db:
            role = owned_role(db, account, role_id)
            context = self.context(db, role, handler.scene)
            if context is None:
                return
            match, quest, _, _ = context
            if match["result"] is None:
                store.update_member(db, match["id"], role_id, withdrew=True)
                if match["channel_role"] == role_id:
                    store.update_match(db, match["id"], channel_role=None, channel_at=None)
                if match["flag_owner"] == role_id:
                    store.update_match(db, match["id"], flag_side=0, flag_owner=None)
            role, destination = self.exit(db, account, role, quest)
        handler.enter_scene(role, destination=destination, entry_position=tuple(role[axis] for axis in "xyz"))

    def restore(self, account, role):
        """Restore the valid match instance after reconnect or recover to its contact."""
        with self.server.world.transaction(write=True) as db:
            current = owned_role(db, account, role["id"])
            if current is None or (current["scene_class"], current["scene_instance"]) != (
                role["scene_class"],
                role["scene_instance"],
            ):
                return role, self.server.scenes[role["scene_class"]]
            scene = replace(self.server.scenes[role["scene_class"]], instance=role["scene_instance"])
            state = self.context(db, current, scene)
            if state is not None:
                match, quest, _, member = state
                if self.valid_membership(db, quest.activity_match, member) and (
                    match["result"] is not None or match["deadline"] > self.server.world.clock()
                ):
                    return current, scene
            return self.exit(db, account, current)

    def lobby(self, handler, quest):
        """Open the native Void War lounge only to a currently allied participant."""
        with self.server.world.transaction(write=True) as db:
            if self.eligibility(db, handler, quest) is None:
                return
            role = owned_role(db, handler.account.id, handler.role_id)
            destination = self.server.scenes[quest.activity_match.lobby_scene]
            if handler.scene.class_id == destination.class_id:
                return
            role = self.server.save_copy_position(db, handler.account.id, role, destination)
        handler.enter_scene(role, destination=destination)

    def briefing(self, handler, quest):
        """Record the real instruction-menu request at its checked contact."""
        role_id = handler.role_id
        with self.server.world.transaction(write=True) as db:
            role = owned_role(db, handler.account.id, role_id)
            if not self.at_contact(db, handler, role, quest) or not quest.prerequisite_met(db, role_id):
                return
            store.brief(db, role_id, quest.activity_match.briefing)
        reply = command_type(SIGNUP_INFO)(f1=[SIGNUP_ID], f2=0, f4=[SIGNUP_ID], f5=1)
        handler.reply(SIGNUP_INFO, reply)

    def tick(self, handler):
        """Admit a ready casual player or publish the current room outcome."""
        if not CommissionBoard.active_connection(handler):
            return
        if handler.scene.class_id in self.rooms:
            play.tick(self, handler)
        elif (quest := self.kinds.get("werewolf")) is not None and handler.scene.class_id == quest.npc.scene_class:
            with self.lock:
                deadline = self.ready_wolves.get(handler.role_id, 0)
            if deadline and (deadline <= self.server.world.clock() or self.admit(handler, quest)):
                with self.lock:
                    self.ready_wolves.pop(handler.role_id, None)

    def handle(self, handler, message, payload, decoded):
        """Dispatch a native command to the one reviewed activity it represents."""
        if not CommissionBoard.active_connection(handler):
            return
        values = single_values(message, payload, decoded=decoded)
        if values is None:
            return
        if handler.scene.class_id in self.rooms:
            if message == LEAVE or message in (VOID_CANCEL, WOLF_CANCEL) and not values:
                self.leave(handler)
            elif message in play.REQUESTS:
                play.handle(self, handler, message, values)
            return
        if message in (SIGNUP_LIST, SIGNUP, ENTER, CANCEL):
            quest = self.kinds.get("heavenfall_war")
        elif message in (VOID_LOBBY, VOID_SIGNUP, VOID_ENTER, VOID_CANCEL):
            quest = self.kinds.get("void_war")
        else:
            quest = self.kinds.get("werewolf")
        if quest is None:
            return
        if message == SIGNUP_LIST and not values:
            self.briefing(handler, quest)
        elif message == SIGNUP and values == {1: SIGNUP_ID} or message in (VOID_SIGNUP, WOLF_SIGNUP) and not values:
            self.signup(handler, quest)
        elif message == ENTER or message == VOID_ENTER and not values:
            self.admit(handler, quest, values if message == ENTER else None)
        elif message == CANCEL and values == {1: SIGNUP_ID} or message in (VOID_CANCEL, WOLF_CANCEL) and not values:
            self.cancel(handler, quest)
        elif message == VOID_LOBBY and not values:
            self.lobby(handler, quest)
        elif message == WOLF_OPEN and values.keys() <= {1, 2, 3}:
            handler.reply(WOLF_OPENED, command_type(WOLF_OPENED)())
