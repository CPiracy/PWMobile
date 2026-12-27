"""Run native sworn expeditions with durable rosters and damage participation."""

from dataclasses import replace

from pwm.db import missions, party, sworn_circles
from pwm.db import sworn_expeditions as store
from pwm.db.errors import IntegrityError
from pwm.db.roles import owned_role
from pwm.game.global_combat import load_shared_spawns
from pwm.game.global_guild_commissions import CommissionBoard
from pwm.game.global_missions import (
    MISSION_PARAM,
    MISSION_STATE,
    mission_parameter,
    mission_target_state,
    parse_mission_npc,
)


class ExpeditionBoard:
    """Bind each configured trial to a checked room and active sworn roster."""

    def __init__(self, server, quests):
        """Verify the public entrance and exact private combat roster up front."""
        if server.brotherhood is None or not server.scene_players:
            raise ValueError("Sworn expeditions require a usable social party and circle formation")
        self.server = server
        self.rooms = {}
        self.contacts = {}
        for quest in quests:
            rule = quest.sworn_expedition
            destination = server.scenes.get(rule.scene_class)
            origin = server.scenes.get(rule.entry_scene)
            contact = parse_mission_npc(rule.entry.model_dump(exclude_none=True), rule.entry_scene, allow_area=True)
            if (
                destination is None
                or origin is None
                or destination.class_id in self.rooms
                or destination.exit_to != origin.class_id
                or not origin.supports_public_return
                or destination.copy_progress
                or destination.personal_copy
                or destination.arrival_only
                or destination.practice_admission is not None
                or destination.class_id in server.copy_event_quests
                or not destination.accepts_entry_position(destination.spawn, destination.ground_profile)
            ):
                raise ValueError(f"Sworn expedition {quest.mission_id} has an unusable or occupied room")
            mounted = next(
                (
                    actor
                    for actor in origin.npcs
                    if actor.data_id == contact.data_id
                    and actor.force == 1
                    and origin.reaches_objective(actor.position, contact.area)
                ),
                None,
            )
            targets = server.shared_targets.get(destination.class_id, {})
            if (
                (contact.data_id is not None and mounted is None)
                or not origin.accepts_entry_position(contact.area.position, origin.ground_profile)
                or set(targets) != set(rule.targets)
                or any(
                    target.experience
                    or target.requires_mission is not None
                    or target.shared_respawn_ms <= rule.duration_seconds * 1000
                    for target in targets.values()
                )
            ):
                raise ValueError(f"Sworn expedition {quest.mission_id} requires its exact actors and targets")
            self.rooms[destination.class_id] = quest
            self.contacts[quest.mission_id] = contact

    def roster(self, database, handler, quest, current_party, circle):
        """Capture living, distinct members at the verified entrance."""
        leader = handler.role_id
        if current_party["leader_id"] != leader or current_party["is_group"]:
            return ()
        peers = self.server.team_peers()
        roster = party.match_roster(database, current_party["id"], leader)
        required = quest.sworn_expedition.members
        if not required <= len(roster) <= 6:
            return ()
        members = []
        for role_id, enrollment, hp, _ in roster:
            if not hp or not enrollment or role_id not in peers:
                return ()
            peer, player = peers[role_id]
            role = owned_role(database, peer.account.id, role_id)
            own_circle = sworn_circles.membership(database, role_id)
            allowed_stage = missions.mission_stage(database, role_id, quest.mission_id)
            if (
                own_circle is None
                or own_circle["id"] != circle["id"]
                or player.room != (handler.scene.class_id, handler.scene.instance)
                or not CommissionBoard.active_connection(peer)
                or allowed_stage not in (missions.ACCEPTED, missions.TURNED_IN)
                or not self.server.saved_mission_contact_reached(
                    database, role, handler.scene, self.contacts[quest.mission_id]
                )
            ):
                return ()
            members.append((role_id, enrollment))
        return tuple(members)

    def enter(self, handler, quest):
        """Admit one eligible member after the matched group became available."""
        if not CommissionBoard.active_connection(handler):
            return
        server = self.server
        role_id = handler.role_id
        rule = quest.sworn_expedition
        with server.world.transaction(write=True) as db:
            role = owned_role(db, handler.account.id, role_id)
            if not server.saved_mission_contact_reached(db, role, handler.scene, self.contacts[quest.mission_id]):
                return
            circle = sworn_circles.membership(db, role_id)
            member = party.party_for(db, role_id)
            stage = missions.mission_stage(db, role_id, quest.mission_id)
            if circle is None or member is None or stage not in (missions.ACCEPTED, missions.TURNED_IN):
                return
            if not quest.prerequisite_met(db, role_id):
                return
            now = int(server.world.clock())
            instance = store.current(db, circle["id"], quest.mission_id, now)
            if instance is None:
                if stage != missions.ACCEPTED or not (roster := self.roster(db, handler, quest, member, circle)):
                    return
                instance = store.begin(
                    db,
                    circle["id"],
                    role_id,
                    member["id"],
                    quest.mission_id,
                    rule.scene_class,
                    roster,
                    now,
                    rule.duration_seconds,
                )
            run = store.expedition(db, instance)
            if not self.matches(db, role_id, run):
                return
            destination = replace(server.scenes[rule.scene_class], instance=instance)
            role = server.save_copy_position(db, handler.account.id, role, destination)
        handler.enter_scene(role, destination=destination, copy_mission_id=quest.mission_id)

    @staticmethod
    def matches(database, role_id, run):
        """Compare stored party membership and sworn circle to prevent substituted helpers."""
        admitted = store.member(database, run["id"], role_id)
        current_party = party.party_for(database, role_id)
        circle = sworn_circles.membership(database, role_id)
        return (
            admitted is not None
            and current_party is not None
            and circle is not None
            and current_party["id"] == run["party_id"]
            and current_party["leader_id"] == run["leader"]
            and current_party["membership_id"] == admitted["enrollment"]
            and circle["id"] == run["circle_id"]
        )

    def context(self, database, role, scene, *, active=False):
        """Require the exact persisted scene, population and current member identity."""
        if (
            role is None
            or role["scene_class"] != scene.class_id
            or role["scene_instance"] != scene.instance
            or (run := store.expedition(database, scene.instance)) is None
            or run["scene_class"] != scene.class_id
            or run["deadline"] <= self.server.world.clock()
            or (quest := self.rooms.get(scene.class_id)) is None
            or run["mission_id"] != quest.mission_id
            or not self.matches(database, role["id"], run)
            or active
            and (not role["hp"] or run["result"] is not None)
        ):
            return None
        return run, quest

    def hit(self, database, scene, role_id, context, defeated):
        """Award one round only to three or more verified combatants on the real finish."""
        run, quest = context
        if not store.contribute(database, run["id"], role_id):
            raise IntegrityError("Could not save an expedition contribution")
        if not defeated:
            return
        health = load_shared_spawns(database, scene.class_id, scene.instance)
        if any(key not in health or health[key].hp for key in quest.sworn_expedition.targets):
            return
        fighters = [key for key, _ in store.contributors(database, run["id"])]
        qualified = [
            key
            for key in fighters
            if self.matches(database, key, run) and store.attending(database, key, run["scene_class"], run["id"])
        ]
        if len(qualified) < quest.sworn_expedition.members:
            qualified = []
        if not store.finish(database, run["id"], qualified):
            raise IntegrityError("Could not settle an expedition")
        for key in qualified:
            if missions.mission_stage(database, key, quest.mission_id) == missions.ACCEPTED and quest.prerequisite_met(
                database, key
            ):
                if missions.credit_defeat(database, key, quest.mission_id, 1, quest.sworn_expedition.rounds) is None:
                    raise IntegrityError("Could not record a qualified expedition")

    def publish_progress(self, handler, player):
        """Show committed round counts before either the report or another run."""
        if handler.copy_result_sent:
            return
        with self.server.world.transaction() as db:
            role = owned_role(db, handler.account.id, handler.role_id)
            context = self.context(db, role, handler.scene)
            if context is None:
                return
            run, quest = context
            member = store.member(db, run["id"], handler.role_id)
            if not member["qualified"]:
                return
            stage = missions.mission_stage(db, handler.role_id, quest.mission_id)
            if stage not in (missions.ACCEPTED, missions.COMPLETED):
                return
            complete = stage == missions.COMPLETED
            progress = (
                quest.sworn_expedition.rounds
                if complete
                else missions.active_objective_count(db, handler.role_id, quest.mission_id)
            )
        handler.copy_result_sent = True
        handler.write_reply(MISSION_PARAM, mission_parameter(quest.mission_id, progress), expected_player=player)
        if complete:
            handler.write_reply(
                MISSION_STATE, mission_target_state(quest.mission_id, missions.COMPLETED), expected_player=player
            )

    def exit(self, database, account_id, role):
        """Save the authorized route's grounded public return."""
        quest = self.rooms[role["scene_class"]]
        contact = self.contacts[quest.mission_id]
        destination = self.server.scenes[contact.scene_class]
        return self.server.save_copy_position(
            database, account_id, role, destination, position=contact.area.position
        ), destination

    def leave(self, handler):
        """Exit the current room without granting a participation result."""
        with self.server.world.transaction(write=True) as db:
            role = owned_role(db, handler.account.id, handler.role_id)
            if role is None or (role["scene_class"], role["scene_instance"]) != (
                handler.scene.class_id,
                handler.scene.instance,
            ):
                return
            role, destination = self.exit(db, handler.account.id, role)
        handler.enter_scene(role, destination=destination, entry_position=tuple(role[axis] for axis in "xyz"))

    def restore(self, account_id, role):
        """Restore the saved instance after reconnect or safely return an invalid admission."""
        with self.server.world.transaction(write=True) as db:
            current = owned_role(db, account_id, role["id"])
            if current is None or any(current[key] != role[key] for key in ("scene_class", "scene_instance")):
                raise IntegrityError("The expedition location changed during reconnect")
            scene = replace(self.server.scenes[current["scene_class"]], instance=current["scene_instance"])
            if self.context(db, current, scene):
                return current, scene
            return self.exit(db, account_id, current)
