"""Run guild assignments on shared, membership-bound encounter rooms."""

from dataclasses import replace

from pwm.db import craft, guild, mentor_results, missions
from pwm.db import guild_commissions as store
from pwm.db import party as parties
from pwm.db.errors import IntegrityError
from pwm.db.roles import owned_role
from pwm.db.visits import return_point
from pwm.game import global_mentor_results
from pwm.game.global_combat import load_shared_spawns
from pwm.game.global_missions import (
    MISSION_PARAM,
    MISSION_STATE,
    MissionArea,
    mission_parameter,
    mission_target_state,
    parse_mission_npc,
)
from pwm.game.global_world_time import world_day

ENTER_BASE = 13059
LEAVE_BASE = 11758


class CommissionBoard:
    """Connect authored opportunities, normal missions and shared combat state."""

    def __init__(self, server, quests):
        """Validate one board and all of the commission's shared rooms.

        Args:
            server: Configured game listener with scene and combat definitions.
            quests: Independent guild commissions issued by this board.

        Raises:
            ValueError: A contact, battle target or safe ground is missing.
        """
        self.server = server
        self.quests = {quest.mission_id: quest for quest in quests}
        bases = {quest.scene_class for quest in quests}
        if len(bases) != 1 or not server.scene_players:
            raise ValueError("Guild commissions require one base and shared scene players")
        self.base = server.scenes[next(iter(bases))]
        origin = server.scenes.get(self.base.exit_to)
        if origin is None or not origin.supports_public_return or not self.base.require_ground_contact:
            raise ValueError("The commission base needs checked ground and a public fallback exit")
        self.rooms = {quest.guild_commission.scene_class for quest in quests}
        if self.base.class_id in self.rooms or self.rooms & server.restricted_recovery_maps:
            raise ValueError("Guild commission rooms must be separate from the base and other instance admissions")
        self.pool = tuple(quest.mission_id for quest in quests if quest.guild_commission.kind != "clear")
        if len({self.quests[key].guild_commission.daily_quota for key in self.pool}) > 1:
            raise ValueError("The guild commission pool needs one daily quota")
        circles = [mission for mission in server.missions.values() if mission.guild_circle is not None]
        if len(circles) > 1:
            raise ValueError("The commission board has one native introduction")
        self.circle = circles[0] if circles else None
        if self.circle is not None and (
            not self.pool
            or not self._has_contact(self.base, self.circle.npc)
            or self.circle.guild_circle.guide_mission_id in server.missions
        ):
            raise ValueError("A guild circle needs the local guide and its issuing board")
        self.contacted = {}
        self.templates = {}
        reserved = set()
        for quest in quests:
            self._validate_encounter(quest, reserved)

    def _validate_encounter(self, quest, reserved):
        """Check exact actor placement, separate entry terrain and copy constraints.

        Args:
            quest: Independent mission defining the current room.
            reserved: Actor IDs already claimed by other commissions.

        Raises:
            ValueError: An entrance, actor or checked position is incompatible.
        """
        rule = quest.guild_commission
        if rule.contribution and self.server.starting_contribution is None:
            raise ValueError(f"Commission {quest.mission_id} requires an available Contribution balance")
        source = self.server.scenes.get(rule.entry_scene)
        scene = self.server.scenes.get(rule.scene_class)
        entrance = parse_mission_npc(rule.entry_npc.model_dump(exclude_none=True), rule.entry_scene)
        targets = set(rule.targets)
        rescue = rule.rescue_actor_id
        for contact in (quest.npc, quest.turn_in_npc):
            if not self._has_contact(self.base, contact):
                raise ValueError(f"Commission {quest.mission_id} lacks its issuing or reporting actor")
        if (
            source is None
            or scene is None
            or not source.require_ground_contact
            or not self._has_contact(source, entrance)
            or not scene.require_ground_contact
            or scene.exit_to != source.class_id
            or scene.personal_copy
            or scene.arrival_only
            or scene.copy_progress
            or scene.extra_lines
            or scene.copy_deadline is not None
            or not scene.accepts_entry_position(tuple(rule.spawn), scene.ground_profile)
        ):
            raise ValueError(f"Commission {quest.mission_id} needs a checked native entrance, room and exit")
        if (targets | ({rescue} if rescue is not None else set())) & reserved:
            raise ValueError(f"Commission {quest.mission_id} uses an actor reserved to another assignment")
        actors = {npc.server_id: npc for npc in scene.npcs}
        roster = self.server.shared_targets.get(scene.class_id, {})
        if (
            targets - actors.keys()
            or targets - roster.keys()
            or any(
                actors[key].force not in (2, 3)
                or roster[key].experience
                or roster[key].shared_respawn_ms <= rule.duration_seconds * 1000
                or not scene.accepts_entry_position(actors[key].position, scene.ground_profile)
                for key in targets
            )
            or rescue is not None
            and (
                rescue not in actors
                or rescue in roster
                or actors[rescue].force != 1
                or not scene.accepts_entry_position(actors[rescue].position, scene.ground_profile)
            )
        ):
            raise ValueError(f"Commission {quest.mission_id} needs an exact shared roster and reachable rescue actor")
        visible = targets if rescue is None else targets | {rescue}
        reserved.update(visible)
        self.contacted[quest.mission_id] = entrance
        self.templates[quest.mission_id] = replace(
            scene, spawn=tuple(rule.spawn), npcs=tuple(npc for npc in scene.npcs if npc.server_id in visible)
        )

    @staticmethod
    def _has_contact(scene, contact):
        """Match a mission contact to a friendly NPC on supported terrain.

        Args:
            scene: Scene expected to host the actor.
            contact: Expected NPC and interaction area.

        Returns:
            Whether the mounted friendly actor can be reached from the contact.
        """
        return (
            contact is not None
            and contact.scene_class == scene.class_id
            and scene.accepts_entry_position(contact.area.position, scene.ground_profile)
            and any(
                actor.data_id == contact.data_id
                and actor.force == 1
                and scene.reaches_objective(actor.position, contact.area)
                for actor in scene.npcs
            )
        )

    def handles(self, scene_class):
        """Identify a scene that is accessible only through this board.

        Args:
            scene_class: Scene class to check.

        Returns:
            Whether the class belongs to the board.
        """
        return scene_class == self.base.class_id or scene_class in self.rooms

    def in_base(self, database, role, scene):
        """Match a base visitor against current guild membership and instance.

        Args:
            database: Transaction reading the live membership.
            role: Saved role, or None if ownership failed.
            scene: Guild base scene used by the action.

        Returns:
            Whether the role is still admitted to the base.
        """
        if role is None:
            return False
        member = guild.membership(database, role["id"])
        return (
            member is not None
            and member["membership_id"] is not None
            and role["scene_class"] == scene.class_id == self.base.class_id
            and role["scene_instance"] == scene.instance == member["id"]
        )

    def mission_change_allowed(self, database, account_id, role, quest, scene, *, commit):
        """Require current membership and a valid contact before changing a commission.

        Args:
            database: Write transaction for mission acceptance or payout.
            account_id: Expected owner of the saved role.
            role: Saved character requesting the change.
            quest: Commission being accepted or reported.
            scene: Acknowledged contact scene.
            commit: Whether the request is a payout.

        Returns:
            Whether the current contact, membership and assignment permit the request.
        """
        contact = quest.turn_in_npc if commit else quest.npc
        if not self.server.saved_mission_contact_reached(database, role, scene, contact):
            return False
        member = guild.membership(database, role["id"])
        if member is None or member["membership_id"] is None:
            return False
        entry = store.assignment(database, role["id"], quest.mission_id)
        if commit:
            return self.same_membership(entry, member) and entry["eligible"]
        stage = missions.mission_stage(database, role["id"], quest.mission_id)
        if entry is not None and not self.same_membership(entry, member) and stage != missions.TURNED_IN:
            self.cancel(database, account_id, role["id"], quest, entry)
        pool = (quest.mission_id,) if quest.guild_commission.kind == "clear" else self.pool
        day = world_day(self.server.world.clock())
        paid = store.paid_count(database, role["id"], pool, day)
        active = missions.access_stages(database, role["id"], pool)
        used = paid + sum(stage != missions.TURNED_IN for stage in active.values())
        return used < quest.guild_commission.daily_quota

    @staticmethod
    def same_membership(entry, member):
        """Compare the enrollment token as well as the guild's public ID.

        Args:
            entry: Saved assignment or None.
            member: Current membership or None.

        Returns:
            Whether both identifiers match the enrollment that accepted the assignment.
        """
        return (
            entry is not None
            and member is not None
            and entry["guild_id"] == member["id"]
            and entry["guild_membership"] == member["membership_id"]
        )

    def assign(self, database, role_id, quest):
        """Bind normal acceptance to the current enrollment in its transaction.

        Args:
            database: Transaction reserving the ordinary mission.
            role_id: Owner of the assignment.
            quest: Just accepted guild commission.
        """
        store.assign(
            database,
            role_id,
            quest.mission_id,
            world_day(self.server.world.clock()),
            guild.membership(database, role_id),
        )

    def record_payout(self, database, role_id, quest):
        """Store the room result when the owner actually receives the payout.

        Args:
            database: Transaction settling the verified ordinary quest.
            role_id: Character receiving the reward.
            quest: Active commission being paid.

        Returns:
            Whether the configured Contribution and result were recorded.
        """
        if amount := quest.guild_commission.contribution:
            balance = craft.contribution_balance(database, role_id, self.server.starting_contribution)
            if balance + amount >= 2**31:
                return False
            craft.save_craft_contribution(database, role_id, balance + amount)
        entry = store.assignment(database, role_id, quest.mission_id)
        global_mentor_results.record(
            self.server, database, role_id, global_mentor_results.GUILD_COMMISSION, entry["room_id"]
        )
        if self.circle is not None and quest.mission_id in self.pool:
            self._update_circle(database, role_id, quest.guild_commission.daily_quota)
        return True

    def _update_circle(self, database, role_id, quota):
        """Close a day's circle only after the full ordinary quota is actually paid.

        Args:
            database: Transaction settling a commission.
            role_id: Owner of the separately credited job.
            quota: Number of distinct ordinary jobs needed on the same day.
        """
        day = world_day(self.server.world.clock())
        member = guild.membership(database, role_id)
        token = member["membership_id"]
        count = mentor_results.daily_guild_jobs(database, role_id, day, token, self.pool)
        if count < quota:
            return
        mentor_results.save_result(database, role_id, "guild_circle", day + 1, day, member)
        entry = store.assignment(database, role_id, self.circle.mission_id)
        if self.same_membership(entry, member) and day >= entry["accepted_day"]:
            self.circle.advance(database, role_id, missions.ACCEPTED, missions.COMPLETED)

    def greet(self, handler, actor_id):
        """Start the one-time circle guide after meeting the guild manager.

        Args:
            handler: Connection submitting the configured local guide interaction.
            actor_id: Actual scene actor named in the interaction.
        """
        quest = self.circle
        if not self.active_connection(handler) or handler.scene.class_id != self.base.class_id:
            return
        if not any(npc.server_id == actor_id and npc.data_id == quest.npc.data_id for npc in handler.scene.npcs):
            return
        server, account, key = self.server, handler.account.id, handler.role_id
        now = server.world.clock()
        day = world_day(now)
        with server.world.transaction(write=True) as database:
            role = owned_role(database, account, key)
            if not server.saved_mission_contact_reached(database, role, handler.scene, quest.npc):
                return
            member = guild.membership(database, key)
            stage = missions.mission_stage(database, key, quest.mission_id)
            if stage == missions.TURNED_IN:
                return
            if stage is not None:
                entry = store.assignment(database, key, quest.mission_id)
                if self.same_membership(entry, member) or not missions.abandon(
                    database, account, key, quest.mission_id
                ):
                    return
            if not quest.accept(database, key, now=now):
                return
            store.assign(database, key, quest.mission_id, day, member)
            finished = mentor_results.guild_circle_result(database, key, day, member["membership_id"]) is not None
            if finished:
                quest.advance(database, key, missions.ACCEPTED, missions.COMPLETED)
        handler.publish_mission_acceptance(quest, include_state=True)
        if finished:
            handler.publish_completed_mission(quest.mission_id)

    def circle_claimable(self, database, role, handler):
        """Confirm the one-time personal report belongs to the current enrollment.

        Args:
            database: Transaction handling the ordinary mission payout.
            role: Authenticated character requesting the reward.
            handler: Active scene context of the explicit report.

        Returns:
            Whether the saved role, guild membership and proof allow reporting.
        """
        if handler is None or not self.active_connection(handler) or not role["hp"]:
            return False
        scene = handler.scene
        if (
            role["scene_class"] != scene.class_id
            or scene.class_id in self.rooms
            or role["scene_instance"] not in (scene.instance, None)
            or not scene.accepts_saved_position(tuple(role[axis] for axis in "xyz"), role["ground_profile"])
        ):
            return False
        entry = store.assignment(database, role["id"], self.circle.mission_id)
        return self.same_membership(entry, guild.membership(database, role["id"]))

    def cancel(self, database, account_id, role_id, quest, entry):
        """Remove an unclaimed attempt while retaining older paid completions.

        Args:
            database: Transaction cancelling the mission.
            account_id: Account expected to own the character.
            role_id: Owner of the unpaid objective.
            quest: Commission being cancelled.
            entry: Original acceptance receipt.

        Raises:
            IntegrityError: The unpaid progress or preceding paid state could not be stored.
        """
        key, mission_id = role_id, quest.mission_id
        if not missions.abandon(database, account_id, key, mission_id):
            raise IntegrityError("Could not remove unpaid guild commission progress")
        store.discard(database, key, mission_id, entry["accepted_day"])
        if store.paid_completions(database, key, (mission_id,)) and not missions.accept(
            database, key, mission_id, missions.TURNED_IN, None
        ):
            raise IntegrityError("Could not restore the previous paid guild commission")

    @staticmethod
    def active_connection(handler):
        """Admit requests only from the current acknowledged role's connection.

        Args:
            handler: Connection requesting a commission action.

        Returns:
            Whether scene confirmation and role ownership are current.
        """
        return (
            handler.role_id is not None
            and handler.scene_acknowledged
            and not handler.role_selection_pending
            and handler.practice_aircraft is None
            and handler.airbus_ride is None
            and handler.server.active_handler(handler.account, handler.role_id) is handler
        )

    def base_entry(self, handler):
        """Transfer a current guild member from a public scene to its own base.

        Args:
            handler: Current native connection requesting guild base entry.
        """
        if not self.active_connection(handler) or not handler.scene.supports_public_return:
            return
        server = self.server
        source = handler.scene
        if source.class_id in server.restricted_recovery_maps:
            return
        with server.world.transaction(write=True) as database:
            role = owned_role(database, handler.account.id, handler.role_id)
            if role is None or not role["hp"] or role["scene_class"] != source.class_id:
                return
            member = guild.membership(database, role["id"])
            if member is None or member["membership_id"] is None:
                return
            if role["scene_instance"] not in (source.instance, None):
                return
            destination = replace(self.base, instance=member["id"])
            store.save_base_origin(database, role, source)
            entered = server.save_copy_position(database, handler.account.id, role, destination)
        handler.enter_scene(entered, destination=destination)

    def abandon(self, database, handler, quest):
        """Cancel an abandonable unpaid commission bound to the selected role.

        Args:
            database: Write transaction owning the cancellation.
            handler: Connection of the selected character.
            quest: Commission requested for cancellation.

        Returns:
            Whether an unpaid and abandonable assignment was removed.
        """
        if not quest.abandonable or not self.active_connection(handler):
            return False
        key = handler.role_id
        entry = store.assignment(database, key, quest.mission_id)
        if entry is None or missions.mission_stage(database, key, quest.mission_id) not in (
            missions.ACCEPTED,
            missions.COMPLETED,
        ):
            return False
        self.cancel(database, handler.account.id, key, quest, entry)
        return True

    def enter(self, handler, quest):
        """Admit an accepted assignment at its separate, terrain-checked entrance.

        Args:
            handler: Connection requesting entry.
            quest: Accepted commission identifying the target room.
        """
        if not self.active_connection(handler):
            return
        server = self.server
        now = server.world.clock()
        rule = quest.guild_commission
        with server.world.transaction(write=True) as database:
            role = owned_role(database, handler.account.id, handler.role_id)
            if not server.saved_mission_contact_reached(
                database, role, handler.scene, self.contacted[quest.mission_id]
            ):
                return
            key = role["id"]
            entry = store.assignment(database, key, quest.mission_id)
            if not self.same_membership(entry, guild.membership(database, key)) or (
                missions.mission_stage(database, key, quest.mission_id) != missions.ACCEPTED
            ):
                return
            party = None if rule.kind == "clear" else parties.party_for(database, key)
            if rule.kind == "rescue" and party is None:
                return
            previous = store.room(database, entry["room_id"]) if entry["room_id"] is not None else None
            if (
                previous is not None
                and self.matches(database, entry, previous, party)
                and (
                    previous["deadline"] > now
                    and (not previous["cleared"] or rule.kind == "rescue" and entry["eligible"])
                )
            ):
                run = previous
            else:
                run = store.open_room(
                    database, quest.mission_id, entry["guild_id"], key, party, now, rule.duration_seconds
                )
                store.join(database, entry, run, party)
            scene = replace(self.templates[quest.mission_id], instance=run["id"])
            entered = server.save_copy_position(database, handler.account.id, role, scene)
        handler.enter_scene(entered, destination=scene, copy_mission_id=quest.mission_id)

    def matches(self, database, assignment, run, party):
        """Verify role assignment and both membership tokens within the admitted room.

        Args:
            database: Transaction reading current guild membership.
            assignment: Saved role receipt.
            run: Room this assignment is meant to occupy.
            party: Current party membership or None.

        Returns:
            Whether the assignment is still eligible to use the room.
        """
        role_id = assignment["character_id"]
        return (
            assignment["mission_id"] == run["mission_id"]
            and assignment["guild_id"] == run["guild_id"]
            and self.same_membership(assignment, guild.membership(database, role_id))
            and (
                run["solo_role"] == role_id
                and assignment["party_membership"] is None
                and (party is None or self.quests[run["mission_id"]].guild_commission.kind == "clear")
                or party is not None
                and party["id"] == run["party_id"]
                and party["membership_id"] == assignment["party_membership"]
            )
        )

    def room_context(self, database, role, scene):
        """Find the exact current run and role admission, including after reconnect.

        Args:
            database: Transaction containing current memberships.
            role: Saved role or None if no owned character was selected.
            scene: Exact scene instance for this action.

        Returns:
            The live room, quest and role receipt, or None when admission is invalid.
        """
        if role is None or role["scene_class"] != scene.class_id or role["scene_instance"] != scene.instance:
            return None
        run = store.room(database, scene.instance)
        quest = self.quests.get(run["mission_id"]) if run is not None else None
        if quest is None or quest.guild_commission.scene_class != scene.class_id:
            return None
        entry = store.assignment(database, role["id"], quest.mission_id)
        if (
            entry is None
            or entry["room_id"] != run["id"]
            or not self.matches(database, entry, run, parties.party_for(database, role["id"]))
        ):
            return None
        return run, quest, entry

    def permit(self, database, role, scene):
        """Permit moves only in the current guild base or admitted copy.

        Args:
            database: Transaction checking the movement.
            role: Saved moving role or None.
            scene: Current scene and instance.

        Returns:
            Whether the move belongs to an authorized guild visit.
        """
        if scene.class_id == self.base.class_id:
            return self.in_base(database, role, scene)
        context = self.room_context(database, role, scene)
        return context is not None and context[0]["deadline"] > self.server.world.clock()

    def attack_context(self, database, role, scene):
        """Verify that a live attack still belongs to the accepted current run.

        Args:
            database: Transaction applying the attack.
            role: Saved attacker.
            scene: Target scene and instance.

        Returns:
            The current unfinished commission context, or None.
        """
        context = self.room_context(database, role, scene)
        if context is None:
            return None
        run, quest, _ = context
        if (
            run["cleared"]
            or run["deadline"] <= self.server.world.clock()
            or missions.mission_stage(database, role["id"], quest.mission_id) != missions.ACCEPTED
        ):
            return None
        return context

    def hit(self, database, scene, context, defeated):
        """Record damage participation and advance eligible owners on final defeat.

        This runs inside the existing attack transaction. The canonical
        shared HP decides victory, so concurrent or duplicate attacks cannot
        complete an objective twice.

        Args:
            database: Write transaction applying the attack.
            scene: Exact occupied room and actor population.
            context: Validated room, quest and person's assignment.
            defeated: Actors defeated by this action.
        """
        run, quest, entry = context
        store.contribute(database, entry)
        if not defeated:
            return
        state = load_shared_spawns(database, scene.class_id, scene.instance)
        if not all(key in state and state[key].hp == 0 for key in quest.guild_commission.targets):
            return
        if not store.clear(database, run["id"]):
            return
        candidates = [candidate["character_id"] for candidate in self.contributors(database, run, scene.class_id)]
        rescue = quest.guild_commission.kind == "rescue"
        if rescue and len(candidates) < 2:
            return
        store.mark_eligible(database, run["id"], candidates)
        for candidate in candidates if not rescue else ():
            if not quest.advance(database, candidate, missions.ACCEPTED, missions.COMPLETED):
                raise IntegrityError("Could not complete the shared guild combat objective")

    def contributors(self, database, run, scene_class):
        """Yield active assignments with contribution and unchanged memberships.

        Args:
            database: Transaction sealing the shared victory.
            run: Room whose valid participants are checked.
            scene_class: Scene the candidates must still occupy.

        Yields:
            The saved assignment for each eligible participant.
        """
        candidates = store.contributors(database, run["id"], scene_class).fetchall()
        for entry in candidates:
            role_id = entry["character_id"]
            if self.matches(database, entry, run, parties.party_for(database, role_id)) and (
                missions.mission_stage(database, role_id, entry["mission_id"]) == missions.ACCEPTED
            ):
                yield entry

    def rescue(self, handler, quest, actor_id):
        """Complete a contributing role's rescue after clearing its exact room.

        Args:
            handler: Acknowledged client reporting the rescue.
            quest: Active rescue assignment.
            actor_id: Wire actor addressed by the interaction.
        """
        rule = quest.guild_commission
        if rule.kind != "rescue" or actor_id != rule.rescue_actor_id or not self.active_connection(handler):
            return
        scene = handler.scene
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, handler.account.id, handler.role_id)
            context = self.room_context(database, role, scene)
            if context is None:
                return
            run, active, entry = context
            actor = next((npc for npc in scene.npcs if npc.server_id == actor_id), None)
            if (
                quest is not active
                or not role["hp"]
                or not run["cleared"]
                or actor is None
                or not entry["eligible"]
                or run["deadline"] <= self.server.world.clock()
                or not scene.reaches_objective(
                    tuple(role[axis] for axis in "xyz"), MissionArea(actor.position, rule.rescue_radius)
                )
                or not quest.advance(database, role["id"], missions.ACCEPTED, missions.COMPLETED)
            ):
                return
        handler.publish_completed_mission(quest.mission_id)

    def publish_progress(self, handler, player):
        """Publish shared counts and the observer's own completion once per scene entry.

        Args:
            handler: Connection publishing its own commission progress.
            player: Scene entry that must remain current for packet publication.
        """
        scene = handler.scene
        with self.server.world.transaction() as database:
            role = owned_role(database, handler.account.id, handler.role_id)
            context = self.room_context(database, role, scene)
            if context is None:
                return
            _, quest, _ = context
            completed = missions.mission_stage(database, role["id"], quest.mission_id) == missions.COMPLETED
        count = int(completed)
        if count != handler.visible_copy_progress:
            handler.visible_copy_progress = count
            handler.write_reply(MISSION_PARAM, mission_parameter(quest.mission_id, count), expected_player=player)
        if completed and quest.guild_commission.kind != "rescue" and not handler.copy_result_sent:
            handler.copy_result_sent = True
            handler.write_reply(
                MISSION_STATE, mission_target_state(quest.mission_id, missions.COMPLETED), expected_player=player
            )

    def leave(self, handler):
        """Return the occupant to the exact entrance or saved public origin.

        Args:
            handler: Acknowledged connection requesting the exit.
        """
        server = self.server
        scene = handler.scene
        with server.world.transaction(write=True) as database:
            role = owned_role(database, handler.account.id, handler.role_id)
            if role is None or role["scene_class"] != scene.class_id or role["scene_instance"] != scene.instance:
                return
            destination, point = self.exit(database, role)
            role = server.save_copy_position(database, handler.account.id, role, destination, position=point)
        handler.enter_scene(role, destination=destination, entry_position=point)
        handler.sync_missions(send_list=True)

    def exit(self, database, role):
        """Choose the checked public return, or this guild's base when still eligible.

        Args:
            database: Transaction resolving the return location.
            role: Character who is still in the guild scene.

        Returns:
            The allowed destination scene and checked position.
        """
        template = self.server.scenes[role["scene_class"]]
        if template.class_id in self.rooms:
            run = store.room(database, role["scene_instance"])
            if run is not None and (contact := self.contacted.get(run["mission_id"])) is not None:
                source = self.server.scenes[contact.scene_class]
                point = contact.area.position
                member = guild.membership(database, role["id"])
                if source.class_id != self.base.class_id:
                    return source, point
                entry = store.assignment(database, role["id"], run["mission_id"])
                if self.same_membership(entry, member) and member["id"] == run["guild_id"]:
                    return replace(source, instance=member["id"]), point
        saved = store.base_origin(database, role["id"])
        if saved is not None:
            source = self.server.scenes.get(saved["origin"])
            if source is not None and source.instance != saved["origin_instance"]:
                source = self.server.public_line_scene(source, saved["origin_instance"])
            point = return_point(saved, source)
            if point is not None:
                return source, point
        source = self.server.scenes[self.base.exit_to]
        return source, source.spawn

    def restore(self, account_id, role):
        """Restore an authorized room after reconnect or persist its safe return.

        Args:
            account_id: Account expected to own the reconnecting role.
            role: Login snapshot of the saved role.

        Returns:
            The restored role and its current scene.
        """
        with self.server.world.transaction(write=True) as database:
            current = owned_role(database, account_id, role["id"])
            if current is None or any(current[k] != role[k] for k in ("scene_class", "scene_instance")):
                raise IntegrityError("Guild commission position changed during reconnection")
            template = self.server.scenes[current["scene_class"]]
            scene = replace(template, instance=current["scene_instance"])
            if scene.class_id == self.base.class_id and self.in_base(database, current, scene):
                return current, scene
            if scene.class_id in self.rooms and (context := self.room_context(database, current, scene)):
                run, quest, _ = context
                if run["deadline"] > self.server.world.clock():
                    return current, replace(self.templates[quest.mission_id], instance=run["id"])
            scene, point = self.exit(database, current)
            return self.server.save_copy_position(database, account_id, current, scene, position=point), scene
