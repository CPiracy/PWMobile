"""Model and persist the standalone tutorial campaign."""

import json
import re
import secrets
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from sqlite3 import IntegrityError

from pwm.game import local_guild as guild
from pwm.game import local_shared_instance as shared_instance
from pwm.game import local_skill_bar as skill_bar
from pwm.game import local_trade as trade
from pwm.game.global_inventory import Stack, consume_item_stack
from pwm.game.local_party import members as party_members
from pwm.game.local_party import party_for, rally_location, validate_matchmaking_profiles
from pwm.game.local_rules import RuleError, require

CONTENT = tomllib.loads(Path(__file__).with_name("lab_campaign.toml").read_text(encoding="utf-8"))
REVISION = CONTENT["revision"]
GUIDE_ID = "lab-guide"
INTRO_QUEST_ID = "lab-meet-guide"
ENTRY_SCENE = "lab-entry"
INSTANCES = CONTENT["instances"]
DAILY_REWARD = CONTENT["daily_reward"]
ACTIVENESS = CONTENT["activeness"]
STATION_EXCHANGE = CONTENT["station_exchange"]
MERCHANT_OFFER = CONTENT["merchant_offer"]
ACHIEVEMENT = CONTENT["achievement"]
COMPANION = CONTENT["companion"]
COMPANION_TRAINING = CONTENT["companion_training"]
CRAFT_TRAINING = CONTENT["craft_training"]
COSTUME_DYE = CONTENT.get("costume_dye")
COMPANION_ACTIONS = {"claim_companion", "summon_companion", "dismiss_companion"}
GUILD_STORAGE_ITEM = CONTENT["guild_storage_item"]
GUILD_TRAINING_COST = CONTENT["guild_training_cost"]
BASE_HEALTH = 12
MAX_ENERGY = 6
BRACE_SECONDS = 5
BRACE_ENERGY = 1
BRACE_DAMAGE_REDUCTION = 1
NPC_REACH = 2
PARTY_HEAL_REACH = 2
SECONDS_PER_DAY = 86_400
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
STORY_PROMPT_DIALOGUE = {"npc": "trail-keeper", "node": "route"}
STORY_PROMPT_CHOICE = "take-note"
QUEST_DELIVERY_ITEMS = frozenset(item for quest in CONTENT["quests"].values() for item in quest.get("delivery", ()))


def public_catalog():
    """Return the static catalog with eligible choices left to each role's view.

    Returns:
        Catalog data for public world requests.
    """
    quests = CONTENT["quests"].copy()
    for quest_id, quest in quests.items():
        reward = quest["reward"]
        if "choices" in reward:
            quests[quest_id] = quest | {"reward": {name: value for name, value in reward.items() if name != "choices"}}
    return CONTENT | {"quests": quests}


def event_rewards():
    """Return configured item choices by scheduled quest ID.

    Returns:
        The additional rewards and the singular reward used by legacy requests.
    """
    rewards = CONTENT.get("event_rewards", {})
    if legacy := CONTENT.get("event_reward"):
        return {**rewards, legacy["quest"]: legacy["choices"]}
    return rewards


def learn_practice_pet_skill(database, character_id, target):
    """Spend one authored backpack book to teach the role's tamed practice pet.

    The book mapping is opt-in in the local campaign profile. Updating the
    Global backpack and pet row here keeps both changes in the caller's action
    transaction and uses the same character ID as the TCP pet roster.

    Args:
        database: SQLite connection in the current write transaction.
        character_id: Role that owns the pet and backpack.
        target: Authored book key from the HTTP action.

    Returns:
        The saved pet view and the changed backpack slots.

    Raises:
        RuleError: The book, pet, slot, or item stack is not eligible.
        IntegrityError: The inventory or pet update could not be saved.
    """
    book = CONTENT.get("practice_pet_skill_books", {}).get(target)
    require(
        isinstance(book, dict)
        and book.keys() == {"item_id", "pet_data_id", "skill_id", "slot"}
        and all(type(book.get(field)) is int and 0 < book[field] < 2**31 for field in ("item_id", "pet_data_id"))
        and isinstance(book.get("skill_id"), str)
        and ID_PATTERN.fullmatch(book["skill_id"])
        and isinstance(book.get("slot"), str)
        and ID_PATTERN.fullmatch(book["slot"]),
        "companion_book_not_found",
        404,
    )
    tables = {
        row[0]
        for row in database.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name IN ('global_practice_tames', 'global_bag')"
        )
    }
    require(tables == {"global_practice_tames", "global_bag"}, "practice_pet_not_available")
    pet = practice_pet_skill_view(database, character_id, book["pet_data_id"])
    if pet is None:
        require(practice_pet_skill_view(database, character_id) is not None, "companion_not_owned")
        raise RuleError("companion_book_incompatible")
    require(pet["skill"] is None, "companion_skill_slot_occupied")
    item = database.execute(
        """
        SELECT slot, item_id, guid, bound, quantity FROM global_bag
        WHERE character_id = ? AND item_id = ? ORDER BY slot LIMIT 1
    """,
        (character_id, book["item_id"]),
    ).fetchone()
    require(item is not None, "companion_book_missing")
    bag_slots = consume_item_stack(database, character_id, item[0], Stack(*item[1:]), 1)
    saved = database.execute(
        """
        UPDATE global_practice_tames SET skill_id = ?, skill_slot = ?
        WHERE character_id = ? AND data_id = ? AND skill_id IS NULL AND skill_slot IS NULL
    """,
        (book["skill_id"], book["slot"], character_id, book["pet_data_id"]),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the practice pet skill")
    return pet | {"skill": {"id": book["skill_id"], "slot": book["slot"]}}, bag_slots


def practice_pet_skill_view(database, character_id, data_id=None):
    """Return saved practice pet skills, optionally for one pet data ID.

    Args:
        database: SQLite connection to the shared role state.
        character_id: Role whose tamed pet is requested.
        data_id: Optional pet data ID to select one role-owned pet.

    Returns:
        The requested pet, or the selected pet and otherwise the first owned
        pet for the legacy view. Returns None if no match exists.
    """
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_practice_tames)")}
    if not {"skill_id", "skill_slot"} <= columns:
        return None
    if data_id is not None and (type(data_id) is not int or not 0 < data_id < 2**31):
        return None
    order = "ORDER BY battle_selected DESC, pet_guid" if "pet_guid" in columns else ""
    pet = database.execute(
        f"""
        SELECT data_id, name, skill_id, skill_slot FROM global_practice_tames
        WHERE character_id = ? AND (? IS NULL OR data_id = ?) {order} LIMIT 1
    """,
        (character_id, data_id, data_id),
    ).fetchone()
    if pet is None:
        return None
    skill = {"id": pet["skill_id"], "slot": pet["skill_slot"]} if pet["skill_id"] is not None else None
    return {"data_id": pet["data_id"], "name": pet["name"], "skill": skill}


def distance(left, right):
    return abs(left[0] - right[0]) + abs(left[1] - right[1])


def world_position(position):
    return [position[0], 0, position[1]]


def require_position(scene, position, entry_limit=None):
    x, z = position
    width, length = scene["size"]
    if entry_limit is not None:
        width = min(width, entry_limit + 1)
    require(0 <= x < width and 0 <= z < length and position not in scene["walls"], "blocked_position")


class Campaign:
    def __init__(self, now, data=None, guided=False, *, story_timing=None):
        """Load a saved campaign or initialize a role at the entry point.

        Args:
            now: Current time in Unix seconds.
            data: Saved campaign state, if the role has entered before.
            guided: Whether the role has already met the guide.
            story_timing: Optional author profile for the route-note response.
        """
        self.now = now
        self.guided = guided
        self.story_timing = story_timing
        self.shared_respawns = {}
        self.party_loot = []
        self.party_companions = []
        if data is not None:
            self.data = data
            return
        self.data = {
            "health": BASE_HEALTH,
            "energy": MAX_ENERGY,
            "xp": 0,
            "coins": 5,
            "items": {"tonic": 1},
            "equipment": None,
            "cooldowns": {},
            "quests": {},
            "instance": None,
            "last_instance": None,
        }
        self.arrive(ENTRY_SCENE, [0, 0])

    @property
    def scene(self):
        return CONTENT["scenes"][self.data["scene"]]

    @property
    def flying(self):
        """Return whether the role is flying in its current authored scene."""
        if self.data.get("flying") is not True or not self.data["health"]:
            return False
        deadline = self.data.get("landing_deadline") if self.scene.get("landing_delay_seconds") else None
        return self.scene.get("allow_flight") is True and (deadline is None or self.now < deadline)

    def reconcile_flight(self):
        """Finish a due landing and clear flight that the scene or role cannot sustain.

        Returns:
            Whether the saved state changed.
        """
        flying = self.flying
        if flying and self.scene.get("landing_delay_seconds"):
            return False
        landing = self.data.pop("landing_deadline", None)
        if flying:
            return landing is not None
        return self.data.pop("flying", None) is not None or landing is not None

    @property
    def level(self):
        return 1 + self.data["xp"] // 10

    @property
    def max_health(self):
        return BASE_HEALTH + 2 * (self.level - 1) + self.guild_training_bonus("max_health")

    @property
    def guild_training_rank(self):
        """Return the role's saved training rank or zero for an older save."""
        return self.data.get("guild_training_rank", 0)

    @property
    def guild_training_direction(self):
        """Return the selected direction or the legacy energy direction."""
        directions = CONTENT.get("guild_training_directions", {})
        if not directions or not self.guild_training_rank:
            return None
        selected = self.data.get("guild_training_direction")
        if selected in directions:
            return selected
        return next(name for name, effect in directions.items() if effect == "max_energy")

    def guild_training_bonus(self, attribute):
        """Return the personal rank bonus for the active attribute."""
        directions = CONTENT.get("guild_training_directions", {})
        effect = directions.get(self.guild_training_direction, "max_energy")
        return self.guild_training_rank if effect == attribute else 0

    @property
    def max_energy(self):
        """Return the personal energy capacity after guild training."""
        return MAX_ENERGY + self.guild_training_bonus("max_energy")

    def clamp_resources(self):
        """Keep current health and energy within their caps and report any change."""
        health, energy = self.data["health"], self.data["energy"]
        limits = min(health, self.max_health), min(energy, self.max_energy)
        if limits == (health, energy):
            return False
        self.data["health"], self.data["energy"] = limits
        return True

    @property
    def state_version(self):
        return self.data.get("state_version", 0)

    @property
    def station_credits(self):
        """Return the role's station balance, including zero for older saves."""
        return self.data.get("station_credits", 0)

    def arrive(self, scene, position):
        """Enter a scene at the given position and clear outstanding interactions.

        A charge belongs to its original location, so it ends along with dialogue.
        Keep defeated targets unavailable until their saved deadlines expire.
        Continue a flight only when the destination permits it.

        Args:
            scene: Tutorial scene identifier.
            position: Two-dimensional arrival coordinates.
        """
        if scene != self.data.get("scene"):
            self.reconcile_flight()
            self.data.pop("landing_deadline", None)
        self.data["scene"] = scene
        self.data["position"] = position
        self.reconcile_flight()
        self.reconcile_companion()
        self.data.pop("dialogue", None)
        self.data.pop("pending_cast", None)
        self.data["gathered"] = []
        pending = self.data.get("monster_respawns", {}).get(scene, {})
        self.data["monsters"] = {
            name: 0 if name in pending else monster["health"]
            for name, monster in self.scene.get("monsters", {}).items()
        }
        self.respawn_due_monsters()

    def quest_status(self, quest_id):
        if quest_id == INTRO_QUEST_ID:
            return "complete" if self.guided else None
        return self.data["quests"].get(quest_id, {}).get("status")

    def quest_prerequisites_met(self, quest):
        """Check the same role prerequisites for event visibility and acceptance.

        Args:
            quest: Definition from the authored campaign catalog.

        Returns:
            Whether the role has completed every prerequisite.
        """
        return all(self.quest_status(dependency) == "complete" for dependency in quest["requires"])

    def event_window(self, window):
        """Resolve the open or next occurrence of a recurring UTC window.

        The Unix epoch began on Thursday, which is weekday 3. Use that
        offset to align weekly openings with the configured weekday.

        Args:
            window: Catalog start time, duration and optional weekday
                (Monday is 0, Sunday is 6). An omitted weekday repeats daily.

        Returns:
            The start and exclusive deadline in epoch seconds.
        """
        offset = window["start_utc_second"]
        period = SECONDS_PER_DAY
        if (weekday := window.get("weekday")) is not None:
            offset += (weekday - 3) * SECONDS_PER_DAY
            period *= 7
        start = self.now - (self.now - offset) % period
        duration = window["duration_seconds"]
        if self.now >= start + duration:
            start += period
        return start, start + duration

    def is_current_goal(self, quest, goal):
        """Check whether an ordered quest objective is ready for progress.

        A role has to complete its earlier objectives to reach this phase.
        Check the saved deadline because shared actions can read another role's
        campaign before that role's timers have been refreshed.

        Args:
            quest: Quest identifier from the tutorial catalog.
            goal: Zero-based objective index in the quest.

        Returns:
            Whether the role has the active quest and is ready for the objective.
        """
        state = self.data["quests"].get(quest)
        if state is None or state["status"] != "active":
            return False
        deadline = state.get("deadline")
        if deadline is not None and self.now >= deadline:
            return False
        goals = CONTENT["quests"][quest]["goals"]
        progress = state["progress"]
        return progress[goal] < goals[goal][2] and all(
            done >= earlier[2] for done, earlier in zip(progress[:goal], goals)
        )

    @property
    def region(self):
        """Derive the optional region from the current accepted tile."""
        boundary = self.scene.get("region_boundary")
        if boundary is not None:
            side = "west" if self.data["position"][0] < boundary["x"] else "east"
            return boundary[side]
        return None

    def region_allows_npc(self, name):
        """Check regional visibility for an NPC from the observer's current tile."""
        region = self.scene.get("region_boundary", {}).get("landmarks", {}).get(name)
        return region is None or region == self.region

    def visible_npcs(self):
        """Read the scene NPCs available to the current role.

        Shared conversations and regional landmarks keep their configured visibility.

        Returns:
            The visible NPC identifiers and their positions.
        """
        shared = self.scene.get("shared_talk", {})
        return {
            name: position
            for name, position in self.scene.get("npcs", {}).items()
            if (name not in shared or self.is_current_goal(**shared[name])) and self.region_allows_npc(name)
        }

    def accept(self, target):
        """Accept a personal quest from its configured NPC.

        A scheduled quest can be accepted once in its current UTC window.
        Save the deadline of that attempt so restarts keep the same cutoff.

        Args:
            target: Quest identifier from the tutorial catalog.

        Raises:
            RuleError: The quest is unavailable, out of range, or already taken.
        """
        quest = self.quest_at_npc(target)
        deadline = None
        if window := quest.get("window"):
            started_at, deadline = self.event_window(window)
            require(self.now >= started_at, "quest_window_closed")
            previous = self.data["quests"].get(target)
            require(previous is None or previous["deadline"] <= started_at, "quest_already_taken")
        else:
            require(self.quest_status(target) is None, "quest_already_taken")
        require(self.quest_prerequisites_met(quest), "prerequisite_missing")
        state = {"status": "active", "progress": [0] * len(quest["goals"])}
        if deadline is not None:
            state["deadline"] = deadline
        self.data["quests"][target] = state

    def abandon(self, target):
        """Remove an active quest attempt that the tutorial permits abandoning.

        Args:
            target: Quest identifier from the tutorial catalog.

        Raises:
            RuleError: The quest is unknown, protected or no longer active.
        """
        quest = CONTENT["quests"].get(target)
        require(quest is not None, "quest_not_found", 404)
        require(quest.get("can_abandon") is True, "quest_abandon_unavailable")
        require(self.quest_status(target) == "active", "quest_not_active")
        del self.data["quests"][target]

    def quest_at_npc(self, target):
        quest = CONTENT["quests"].get(target)
        require(quest is not None, "quest_not_found", 404)
        self.reach_npc(quest["npc"])
        return quest

    def record(self, event, target):
        """Record an action toward active quests and the selected role's UTC goals.

        Each configured activity earns at most one point per UTC day.

        Args:
            event: Kind of campaign activity.
            target: Identifier of the object or scene involved.
        """
        goals = ACTIVENESS["goals"]
        if event in goals and goals[event] == target:
            completed = self.data.setdefault("activeness_goals", {})
            day = self.utc_day()
            if completed.get(event, "") < day:
                completed[event] = day
        for quest_id, state in self.data["quests"].items():
            if state["status"] != "active":
                continue
            for index, (goal_event, goal_target, count) in enumerate(CONTENT["quests"][quest_id]["goals"]):
                if (goal_event, goal_target) == (event, target):
                    state["progress"][index] = min(count, state["progress"][index] + 1)

    def quest_turn_in_error(self, target, quest):
        """Report the first unmet objective or delivery rule for a quest.

        Args:
            target: Quest identifier from the tutorial catalog.
            quest: Authored quest definition.

        Returns:
            An error code, or None when the quest can be handed in at its NPC.
        """
        if self.quest_status(target) != "active":
            return "quest_not_active"
        progress = self.data["quests"][target]["progress"]
        if any(done < goal[2] for done, goal in zip(progress, quest["goals"])):
            return "quest_incomplete"
        if any(self.data["items"].get(item, 0) < amount for item, amount in quest.get("delivery", {}).items()):
            return "delivery_items_missing"
        return None

    def turn_in(self, target):
        """Complete a ready quest and grant its authored rewards.

        Args:
            target: Quest identifier, or the quest and selected item identifiers.

        Raises:
            RuleError: The quest is not ready, the reward choice is invalid, or its companion reward is unknown.
        """
        target, choice = target if isinstance(target, tuple) else (target, None)
        quest = self.quest_at_npc(target)
        error = self.quest_turn_in_error(target, quest)
        require(error is None, error)
        reward = quest["reward"]
        choices = reward.get("choices")
        if choices is not None:
            require(choice is not None, "quest_reward_choice_required", 400)
            require(choice in choices, "quest_reward_option_not_found", 404)
        else:
            require(choice is None, "unexpected_quest_reward_choice", 400)
        companion_reward = reward.get("companion")
        if companion_reward is not None:
            require(companion_reward == COMPANION["id"], "companion_reward_not_found", 404)
        for item, amount in quest.get("delivery", {}).items():
            self.change_item(item, -amount)
        state = self.data["quests"][target]
        state["status"] = "complete"
        self.data["xp"] += reward["xp"]
        self.data["coins"] += reward["coins"]
        if credits := reward.get("station_credits"):
            self.data["station_credits"] = self.station_credits + credits
        for item, amount in reward["items"].items():
            self.change_item(item, amount)
        if companion_reward is not None and self.saved_companion_activation is None:
            self.saved_companion_activation = False
        if choice is not None:
            self.change_item(choice, choices[choice])
            state["reward_choice"] = choice

    def reach(self, position, radius, error):
        require(distance(self.data["position"], position) <= radius, error)

    def reach_npc(self, target):
        """Require that the role can reach a visible NPC.

        Args:
            target: NPC identifier in the current scene.

        Raises:
            RuleError: The NPC is hidden, absent, or out of range.
        """
        position = self.visible_npcs().get(target)
        require(position is not None, "npc_not_found", 404)
        self.reach(position, NPC_REACH, "npc_out_of_range")

    def talk(self, target):
        """Record a conversation with a reachable NPC.

        A configured dialogue opens at its initial node.

        Args:
            target: NPC identifier in the current scene.

        Raises:
            RuleError: The role cannot speak to this NPC.
        """
        self.reach_npc(target)
        if target == GUIDE_ID:
            self.guided = True
        self.record("talk", target)
        self.data.pop("dialogue", None)
        if dialogue := self.scene.get("dialogues", {}).get(target):
            self.data["dialogue"] = {"npc": target, "node": dialogue["start"]}

    def dialogue_node(self):
        """Resolve the current dialogue node and its displayed choices.

        An item grant is available only while the role lacks that item.

        Returns:
            The configured node or None, followed by its available choices.
        """
        state = self.data.get("dialogue")
        if state is None:
            return None, {}
        dialogue = self.scene.get("dialogues", {}).get(state["npc"])
        node = dialogue["nodes"].get(state["node"]) if dialogue is not None else None
        if node is None:
            return None, {}
        choices = {choice["id"]: choice for choice in node["choices"] if not self.data["items"].get(choice.get("item"))}
        return node, choices

    def dialogue_view(self, locale):
        """Return the current dialogue text and selectable labels.

        Args:
            locale: Selected HTTP locale, with English used for missing translations.

        Returns:
            The dialogue view, or None when no conversation is open.
        """
        node, choices = self.dialogue_node()
        if node is None:
            return None
        translated = node.get("locales", {}).get(locale, {})
        labels = translated.get("choices", {})
        return self.data["dialogue"] | {
            "text": translated.get("text", node["text"]),
            "choices": [{"id": key, "label": labels.get(key, choice["label"])} for key, choice in choices.items()],
        }

    def dialogue_close(self):
        """Dismiss the open dialogue without applying a choice."""
        self.data.pop("dialogue", None)

    def dialogue_choose(self, target, *, story_response=False):
        """Apply an offered choice in a conversation with a reachable NPC.

        A branch changes the current node. With the optional story profile,
        the route-note choice first opens a timed response. Other terminal
        choices close the dialogue and can grant the configured item.

        Args:
            target: Choice identifier in the current node.
            story_response: Whether the timed response was already validated.

        Raises:
            RuleError: The conversation or choice is unavailable or the prompt is pending.
        """
        node, choices = self.dialogue_node()
        require(node is not None, "dialogue_not_open")
        state = self.data["dialogue"]
        self.reach_npc(state["npc"])
        choice = choices.get(target)
        require(choice is not None, "dialogue_choice_unavailable")
        if (
            self.story_timing is not None
            and state == STORY_PROMPT_DIALOGUE
            and target == STORY_PROMPT_CHOICE
            and not story_response
        ):
            pending = self.data.get("story_prompt")
            require(pending is None or self.now >= pending["deadline"], "story_prompt_already_pending")
            self.data["story_prompt"] = {
                "target": target,
                "attempt_id": secrets.token_hex(16),
                "command": self.story_timing["command"],
                "deadline": self.now + self.story_timing["duration_seconds"],
            }
            if "skip_command" in self.story_timing:
                self.data["story_prompt"]["skip_command"] = self.story_timing["skip_command"]
            return
        if following := choice.get("next"):
            state["node"] = following
            return
        if item := choice.get("item"):
            self.change_item(item, 1)
        self.data.pop("dialogue")

    def story_respond(self, target):
        """Answer the current route-note prompt or use its authored leave choice.

        A saved attempt carries its original command and deadline across restarts.

        Args:
            target: Attempt identifier and literal command from the player's response.

        Raises:
            RuleError: The attempt, command, deadline or dialogue is no longer valid.
        """
        attempt_id, command = target
        pending = self.data.get("story_prompt")
        require(pending is not None, "story_prompt_not_pending")
        require(attempt_id == pending["attempt_id"], "story_prompt_attempt_mismatch")
        require(self.now < pending["deadline"], "story_prompt_expired")
        skip = command == pending.get("skip_command")
        require(command == pending["command"] or skip, "story_prompt_command_invalid")
        require(self.data.get("dialogue") == STORY_PROMPT_DIALOGUE, "story_prompt_dialogue_unavailable")
        self.dialogue_choose("leave" if skip else pending["target"], story_response=True)
        del self.data["story_prompt"]

    def entry_limit(self):
        limit = self.scene["size"][0] - 1
        instance = self.data["instance"]
        if instance and instance["phase"] == "entry":
            return min(limit, INSTANCES[self.data["scene"]].get("entry_limit", limit))
        return limit

    def change_flight(self, action):
        """Use the authored flight mode on the campaign's existing grid.

        Args:
            action: Takeoff, landing, or cancellation of a pending landing.

        Raises:
            RuleError: The current scene or movement mode forbids the action.
        """
        if action == "takeoff":
            require(self.scene.get("allow_flight") is True, "flight_unavailable")
            require(not self.flying, "already_flying")
            self.data["flying"] = True
        elif action == "cancel_landing":
            require("landing_deadline" in self.data, "landing_not_pending")
            self.data.pop("landing_deadline")
        else:
            require(self.flying, "not_flying")
            require("landing_deadline" not in self.data, "landing_pending")
            if delay := self.scene.get("landing_delay_seconds"):
                self.data["landing_deadline"] = self.now + delay
                return
            self.data.pop("flying")

    def move(self, target):
        """Move the role, breaking a charge and ending dialogue beyond NPC range.

        Args:
            target: Three-dimensional position on the scene's ground plane.

        Raises:
            RuleError: The destination is blocked or too far away.
        """
        x, _, z = target
        position = [x, z]
        require_position(self.scene, position, self.entry_limit())
        self.reach(position, 1, "step_too_far")
        if position != self.data["position"]:
            self.data.pop("pending_cast", None)
        self.data["position"] = position
        if dialogue := self.data.get("dialogue"):
            npc = self.visible_npcs().get(dialogue["npc"])
            if npc is None or distance(position, npc) > NPC_REACH:
                self.data.pop("dialogue")

    def portal_phase_open(self, portal):
        """Check the portal against the current instance state."""
        instance = self.data["instance"]
        if portal.get("requires_clear"):
            return bool(instance and "party_id" in instance and instance["status"] == "cleared")
        if "instance_phase" in portal:
            return bool(instance and instance["status"] == "active" and instance["phase"] == portal["instance_phase"])
        return True

    def travel(self, target):
        """Use a portal, closing dialogue and interrupting a displaced charge.

        Same-scene travel updates position without running the usual arrival
        handling, so it cancels a prepared skill when the position changes.

        Args:
            target: Portal identifier in the current scene.

        Raises:
            RuleError: The portal, destination or role state is ineligible.
        """
        portal = self.scene["portals"].get(target)
        require(portal is not None, "portal_not_found", 404)
        self.reach(portal["at"], 1, "portal_out_of_range")
        require("quest" not in portal or self.quest_status(portal["quest"]) in {"active", "complete"}, "portal_locked")
        require(self.portal_phase_open(portal), "portal_locked")
        if portal.get("return_to_entry"):
            require(self.data["instance"] is not None, "not_in_instance")
            self.return_from_instance("abandoned")
            return

        destination = portal["scene"]
        position = portal["arrival"]
        if destination == self.data["scene"]:
            require_position(self.scene, position, self.entry_limit())
            if position != self.data["position"]:
                self.data.pop("pending_cast", None)
            self.data["position"] = position
            self.data.pop("dialogue", None)
            return

        cleared_exit = portal.get("requires_clear")
        require(cleared_exit or self.data["instance"] is None, "use_instance_exit")
        rules = INSTANCES.get(destination)
        limit = rules.get("entry_limit") if rules and "sentinel" in rules else None
        require_position(CONTENT["scenes"][destination], position, limit)
        if cleared_exit:
            self.leave_instance("cleared")
        elif rules:
            self.data["instance"] = {
                "id": secrets.token_hex(8),
                "phase": "entry" if "sentinel" in rules else "warden",
                "status": "active",
                "deadline": self.now + rules["seconds"],
                "return_to": {"scene": self.data["scene"], "position": portal["at"]},
            }
        self.arrive(destination, position)
        self.record("visit", destination)

    def finish_instance(self, status):
        instance = self.data["instance"]
        if instance["status"] == "active":
            instance["status"] = status
            self.data["last_instance"] = {"id": instance["id"], "status": status}

    def leave_instance(self, status):
        """Close the current instance and clear personal drops left inside.

        Args:
            status: Final outcome for an instance that is still active.
        """
        self.finish_instance(status)
        self.data.get("ground_items", {}).pop(self.ground_scope(), None)
        self.data["instance"] = None
        self.data.pop("party_instance_entry_id", None)

    def instance_return_point(self):
        instance = self.data["instance"]
        if "return_to" in instance:
            return instance["return_to"]
        return INSTANCES[self.data["scene"]]["legacy_return"]

    def return_from_instance(self, status):
        point = self.instance_return_point()
        destination, position = point["scene"], point["position"]
        require_position(CONTENT["scenes"][destination], position)
        self.leave_instance(status)
        self.arrive(destination, position)
        self.record("visit", destination)

    def expire(self):
        instance = self.data["instance"]
        if instance and instance["status"] == "active" and self.now >= instance["deadline"]:
            self.return_from_instance("timeout")
            return True
        return False

    def expire_scheduled_quests(self):
        """Close active scheduled quests whose saved deadlines have passed.

        Returns:
            Whether at least one quest changed to expired.
        """
        changed = False
        for state in self.data["quests"].values():
            if state["status"] == "active" and "deadline" in state and self.now >= state["deadline"]:
                state["status"] = "expired"
                changed = True
        return changed

    def change_item(self, item, amount):
        """Change an item count and release costume state on final removal.

        Args:
            item: Identifier of the item being added or removed.
            amount: Signed change in the quantity owned.

        Raises:
            RuleError: The role would receive a duplicate unique costume.
        """
        items = self.data["items"]
        count = items.get(item, 0) + amount
        if amount > 0 and COSTUME_DYE is not None and item == COSTUME_DYE["item"]:
            require(count <= 1, "costume_already_owned")
        if count:
            items[item] = count
        else:
            items.pop(item, None)
            if self.data.get("costume") == item:
                self.data.pop("costume")
            if (colors := self.data.get("costume_colors")) is not None:
                colors.pop(item, None)
                if not colors:
                    self.data.pop("costume_colors")

    def respawn_due_monsters(self):
        """Restore configured targets whose deadlines elapsed in this scene.

        Deadlines for other scenes are kept until that scene is visited again.

        Returns:
            Whether the saved set of pending respawns changed.
        """
        schedules = self.data.get("monster_respawns", {})
        scene_id = self.data["scene"]
        pending = schedules.get(scene_id, {})
        ready = [target for target, deadline in pending.items() if self.now >= deadline]
        monsters = self.scene.get("monsters", {})
        for target in ready:
            if target in monsters:
                self.data["monsters"][target] = monsters[target]["health"]
            del pending[target]
        if ready and not pending:
            del schedules[scene_id]
        return bool(ready)

    def gather(self, target):
        node = self.scene.get("nodes", {}).get(target)
        require(node is not None, "node_not_found", 404)
        self.reach(node["at"], self.gather_reach, "node_out_of_range")
        require(target not in self.data["gathered"], "node_depleted")
        self.data["gathered"].append(target)
        self.change_item(node["item"], 1)
        self.record("gather", target)

    def configured_recipe(self, target):
        """Find a recipe using materials and output from the tutorial catalog.

        Args:
            target: Recipe identifier from the action.

        Returns:
            The recipe definition.

        Raises:
            RuleError: The recipe or a referenced item is unknown.
        """
        recipe = CONTENT.get("recipes", {}).get(target)
        require(recipe is not None, "recipe_not_found", 404)
        items = CONTENT["items"]
        require(recipe["item"] in items and recipe["materials"].keys() <= items.keys(), "recipe_item_not_found", 404)
        return recipe

    def recipe_learn(self, target):
        """Learn one recipe for this role after meeting the tutorial guide.

        Args:
            target: Recipe identifier from the tutorial catalog.

        Raises:
            RuleError: The recipe cannot be learned or the role lacks access or coins.
        """
        cost = self.configured_recipe(target).get("learning_cost")
        require(cost is not None, "recipe_not_teachable", 404)
        require(self.guided, "recipe_learning_locked")
        learned = self.data.get("learned_recipes", [])
        require(target not in learned, "recipe_already_learned")
        require(self.data["coins"] >= cost, "insufficient_coins")
        self.data["coins"] -= cost
        self.data["learned_recipes"] = [*learned, target]

    @property
    def craft_view(self):
        """Report craft experience and the rank reached by the selected character."""
        experience = self.data.get("craft_experience", 0)
        rank = 1 + sum(experience >= threshold for threshold in CRAFT_TRAINING["rank_thresholds"])
        return {"rank": rank, "experience": experience}

    def recipe_make(self, target):
        """Consume the recipe's materials and record its output and practice.

        Rank is derived from completed practice so material use and advancement
        are saved in the same action and cannot get out of step on replay.

        Args:
            target: Recipe identifier from the tutorial catalog.

        Raises:
            RuleError: The recipe is unknown, inaccessible, missing materials, or would exceed the bag limit.
        """
        recipe = self.configured_recipe(target)
        require("learning_cost" not in recipe or target in self.data.get("learned_recipes", ()), "recipe_not_learned")
        craft = self.craft_view
        require(craft["rank"] >= recipe.get("min_rank", 1), "recipe_rank_required")
        materials = recipe["materials"]
        items = self.data["items"]
        require(all(items.get(item, 0) >= amount for item, amount in materials.items()), "recipe_materials_missing")
        if (capacity := CRAFT_TRAINING.get("bag_item_kinds")) is not None:
            spent = {item for item, amount in materials.items() if items[item] == amount}
            remaining = items.keys() - spent
            require(len(remaining | {recipe["item"]}) <= capacity, "recipe_bag_full")
        for item, amount in materials.items():
            self.change_item(item, -amount)
        self.change_item(recipe["item"], recipe["quantity"])
        if points := CRAFT_TRAINING["practice_recipes"].get(target):
            self.data["craft_experience"] = craft["experience"] + points

    def active_monsters(self):
        """List live targets in the current phase of the selected campaign.

        A saved instance from an older catalogue may lack an optional target.

        Returns:
            Visible monster definitions keyed by identifier.
        """
        instance = self.data["instance"]
        phase = instance["phase"] if instance else None
        active_party = instance and "party_id" in instance and instance["status"] == "active"
        return {
            name: monster
            for name, monster in self.scene.get("monsters", {}).items()
            if self.data["monsters"].get(name)
            and monster.get("phase") == phase
            and (active_party or not monster.get("party_only"))
        }

    def available_skill(self, skill):
        """Return the effective parameters for a known skill.

        Old saves and unupgraded skills use the base rank. The lookup
        also applies to skills bound before a rank change.

        Args:
            skill: Tutorial skill identifier.

        Returns:
            The configured skill parameters.

        Raises:
            RuleError: The skill is unknown or has not been learned.
        """
        ability = CONTENT["skills"].get(skill)
        require(ability is not None, "skill_not_found", 404)
        require("learning_cost" not in ability or skill in self.data.get("learned_skills", ()), "skill_not_learned")
        rank = self.data.get("skill_ranks", {}).get(skill, 1)
        if rank > 1:
            return ability | ability["upgrades"][rank - 2]
        return ability

    def skill_learn(self, target):
        """Learn one configured skill after meeting the tutorial guide.

        Args:
            target: Identifier of the skill to learn.

        Raises:
            RuleError: The skill cannot be learned or the character lacks a prerequisite or coins.
        """
        cost = CONTENT["skills"].get(target, {}).get("learning_cost")
        require(cost is not None, "skill_not_teachable", 404)
        require(self.guided, "skill_learning_locked")
        learned = self.data.get("learned_skills", [])
        require(target not in learned, "skill_already_learned")
        require(self.data["coins"] >= cost, "insufficient_coins")
        self.data["coins"] -= cost
        self.data["learned_skills"] = [*learned, target]

    def skill_upgrade(self, target):
        """Advance a known skill by one rank using the configured cost.

        Persist the rank alongside the wallet. Bindings and cooldowns
        still refer to the same skill identifier.

        Args:
            target: Identifier of the learned skill to upgrade.

        Raises:
            RuleError: The skill, next rank or coins are unavailable.
        """
        ability = self.available_skill(target)
        ranks = self.data.get("skill_ranks", {})
        current = ranks.get(target, 1)
        upgrades = ability.get("upgrades", ())
        require(current <= len(upgrades), "skill_upgrade_unavailable")
        cost = upgrades[current - 1]["cost"]
        require(self.data["coins"] >= cost, "insufficient_coins")
        self.data["coins"] -= cost
        self.data["skill_ranks"] = ranks | {target: current + 1}

    def skill_reset(self, target):
        """Forget one purchased skill and remove its bindings and preparation.

        Args:
            target: Identifier of the learned tutorial skill.

        Raises:
            RuleError: Reset is disabled or the role or skill is ineligible.
        """
        policy = CONTENT.get("skill_reset")
        require(policy is not None, "skill_reset_disabled", 404)
        require(self.quest_status(policy["requires"]) == "complete", "skill_reset_locked")
        ability = CONTENT["skills"].get(target)
        require(ability is not None, "skill_not_found", 404)
        require(ability.get("learning_cost") is not None, "skill_not_resettable")
        learned = self.data.get("learned_skills", ())
        require(target in learned, "skill_not_learned")
        self.data["learned_skills"] = [skill for skill in learned if skill != target]
        self.data.get("skill_ranks", {}).pop(target, None)
        if target in (slots := skill_bar.view(self.data)):
            self.data["skill_bar"] = [None if skill == target else skill for skill in slots]
        if self.data.get("pending_cast", {}).get("skill") == target:
            self.data.pop("pending_cast")

    @property
    def pending_cast(self):
        """Return the role's active charge at the current campaign time.

        Returns:
            The prepared skill and its deadlines, or None after expiration or cancellation.
        """
        pending = self.data.get("pending_cast")
        if pending is None:
            return None
        deadline = pending.get("expires_at")
        return pending if deadline is None or self.now < deadline else None

    def use_skill(self, target, skill):
        """Charge or apply an available skill within its configured range.

        A charged skill reserves no energy. A subsequent cast against the same
        target rechecks all requirements before spending energy and doing damage.
        A cast at or after the configured release deadline starts a new charge.

        Args:
            target: Identifier of the monster to attack.
            skill: Identifier of the skill to apply.

        Returns:
            Whether a hit was applied, so shared combat only publishes actual hits.

        Raises:
            RuleError: The skill, target, range, charge, cooldown or energy is ineligible.
        """
        ability = self.available_skill(skill)
        monster = self.active_monsters().get(target)
        require(monster is not None, "monster_not_found", 404)
        self.reach(monster["at"], ability["range"], "target_out_of_range")
        require(self.now >= self.data["cooldowns"].get(skill, 0), "skill_on_cooldown")
        require(self.data["energy"] >= ability["energy"], "insufficient_energy")
        if charge_seconds := ability.get("charge_seconds"):
            pending = self.pending_cast
            if pending is None:
                ready_at = self.now + charge_seconds
                pending = {"skill": skill, "target": target, "ready_at": ready_at}
                if release_window := ability.get("release_window_seconds"):
                    pending["expires_at"] = ready_at + release_window
                self.data["pending_cast"] = pending
                return False
            require((pending["skill"], pending["target"]) == (skill, target), "skill_charge_in_progress")
            require(self.now >= pending["ready_at"], "skill_charge_not_ready")
        self.data.pop("pending_cast", None)
        equipment = CONTENT["items"].get(self.data["equipment"], {})
        health = max(0, self.data["monsters"][target] - ability["damage"] - equipment.get("power", 0))
        self.data["energy"] -= ability["energy"]
        self.data["cooldowns"][skill] = self.now + ability["cooldown"]
        self.data["monsters"][target] = health
        if health:
            self.hit(monster["damage"])
        else:
            self.defeat(target, monster)
        return True

    def skill_interrupt(self):
        """Cancel this role's prepared skill before its hit is applied.

        Raises:
            RuleError: The role does not have a cast to interrupt.
        """
        require(self.pending_cast is not None, "no_pending_skill_charge")
        self.data.pop("pending_cast")

    def defeat(self, target, monster):
        """Award a defeat and advance the instance or schedule a field respawn.

        Place the reward on the creature's cell when the catalogue requires pickup.

        Args:
            target: Identifier of the defeated creature.
            monster: Creature's configured statistics and rewards.
        """
        self.data["xp"] += monster["xp"]
        if "item" in monster:
            if monster.get("item_on_ground"):
                self.place_ground_item(monster["item"], monster["at"])
            else:
                self.change_item(monster["item"], 1)
        self.record("defeat", target)
        instance = self.data["instance"]
        scene = self.data["scene"]
        if instance is None:
            if "respawn_seconds" in monster:
                pending = self.data.setdefault("monster_respawns", {}).setdefault(scene, {})
                pending[target] = self.now + monster["respawn_seconds"]
            return
        rules = INSTANCES[scene]
        if target == rules.get("sentinel"):
            instance["phase"] = "warden"
        elif target == rules["warden"]:
            self.finish_instance("cleared")
            self.record("finish", scene)

    @property
    def brace_deadline(self):
        deadline = self.data.get("brace_until", 0)
        return deadline if deadline > self.now else 0

    def brace(self):
        require(not self.brace_deadline, "brace_already_active")
        require(self.data["energy"] >= BRACE_ENERGY, "insufficient_energy")
        self.data["energy"] -= BRACE_ENERGY
        self.data["brace_until"] = self.now + BRACE_SECONDS

    def hit(self, damage):
        """Apply incoming damage and interrupt a charge if health is lost.

        A fully blocked hit permits the charge to continue.
        Defeat also ends an active flight.

        Args:
            damage: Incoming damage before the role's guard is applied.
        """
        if self.brace_deadline:
            damage = max(0, damage - BRACE_DAMAGE_REDUCTION)
        if damage > 0:
            self.data.pop("pending_cast", None)
        self.data["health"] = max(0, self.data["health"] - damage)
        if self.data["health"] == 0:
            self.reconcile_flight()
            if self.data["instance"]:
                self.finish_instance("defeated")

    def wait(self):
        """Resolve an adjacent attack or recover one point of energy."""
        attacker = next(
            (
                monster
                for monster in self.active_monsters().values()
                if distance(self.data["position"], monster["at"]) <= 1
            ),
            None,
        )
        if attacker:
            self.hit(attacker["damage"])
        else:
            self.data["energy"] = min(self.max_energy, self.data["energy"] + 1)

    def respawn(self):
        """Return a defeated role to the starting scene with full resources."""
        require(not self.data["health"], "character_alive")
        if self.data["instance"]:
            self.leave_instance("defeated")
        self.arrive(ENTRY_SCENE, [0, 0])
        self.data["health"] = self.max_health
        self.data["energy"] = self.max_energy

    def train_at_guild(self, hall_id=None):
        """Buy the next personal training rank with campaign coins.

        The current hall limits new purchases. The character keeps each earned
        rank when changing guilds.

        Args:
            hall_id: Identifier of the current guild, if resolved by the caller.

        Raises:
            RuleError: The hall cannot teach the next rank or coins are insufficient.
        """
        rank = self.guild_training_rank
        cost = GUILD_TRAINING_COST
        if rank:
            second_rank = CONTENT.get("guild_training_rank_two", {})
            require(rank == 1 and hall_id in second_rank.get("hall_ids", ()), "guild_training_cap")
            cost = second_rank.get("cost")
            require(type(cost) is int and cost > 0, "invalid_guild_training_cost")
        require(self.data["coins"] >= cost, "insufficient_coins")
        self.data["coins"] -= cost
        self.data["guild_training_rank"] = rank + 1

    def guild_select_training(self, target):
        """Choose the effect of an earned personal training rank."""
        require(target in CONTENT.get("guild_training_directions", {}), "guild_training_direction_not_found", 404)
        require(self.guild_training_rank > 0, "guild_training_rank_required")
        self.data["guild_training_direction"] = target
        self.clamp_resources()

    def equip(self, target):
        """Wear an owned item in its costume or combat equipment slot.

        Args:
            target: Item identifier from the tutorial catalog.

        Raises:
            RuleError: The role does not own the item or cannot equip it.
        """
        require(self.data["items"].get(target), "item_not_equippable")
        if COSTUME_DYE is not None and target == COSTUME_DYE["item"]:
            self.data["costume"] = target
        else:
            require("power" in CONTENT["items"][target], "item_not_equippable")
            self.data["equipment"] = target

    def unequip_costume(self):
        """Take off the costume and keep its color with the owned item.

        Raises:
            RuleError: The role is not wearing a costume.
        """
        require("costume" in self.data, "costume_not_worn")
        del self.data["costume"]

    def dye_costume(self, target):
        """Consume one configured colorant and save the worn costume's color.

        The action receipt and both changes are saved in the caller's
        transaction. The color follows the role's unique costume by item ID.

        Args:
            target: Tutorial costume identifier and requested color.

        Raises:
            RuleError: The costume, color, or colorant is unavailable.
        """
        item, color = target
        rule = COSTUME_DYE
        require(
            rule is not None
            and item == rule["item"]
            and self.data.get("costume") == item
            and self.data["items"].get(item, 0) > 0,
            "costume_not_worn",
        )
        require(color in rule["colors"], "dye_color_unavailable")
        colorant = rule["consumable"]
        require(self.data["items"].get(colorant), "dye_item_required")
        self.change_item(colorant, -1)
        self.data.setdefault("costume_colors", {})[item] = color

    def use_item(self, target, *, recipient=None):
        """Consume one healing item and restore health up to the recipient's cap.

        The same item rules apply when healing oneself or an eligible teammate.

        Args:
            target: Identifier of the item held by this role.
            recipient: Campaign to heal. Defaults to this role.

        Raises:
            RuleError: The item is unusable or the recipient has full health.
        """
        recipient = self if recipient is None else recipient
        healing = CONTENT["items"].get(target, {}).get("heal")
        require(type(healing) is int and healing > 0 and self.data["items"].get(target, 0) > 0, "item_not_usable")
        require(recipient.data["health"] < recipient.max_health, "health_full")
        recipient.data["health"] = min(recipient.max_health, recipient.data["health"] + healing)
        self.change_item(target, -1)

    def ground_scope(self):
        """Return the saved drop scope for the scene and current instance."""
        scene, instance = self.data["scene"], self.data["instance"]
        return f"{scene}:{instance['id']}" if instance else scene

    def ground_items(self):
        """Return the role's persisted drop records for its current scope."""
        return self.data.get("ground_items", {}).get(self.ground_scope(), {})

    def place_ground_item(self, item, position):
        """Store one personal drop at the given cell in the current scene.

        The campaign version identifies this drop within the role's own state.

        Args:
            item: Item identifier from the tutorial catalogue.
            position: Two-dimensional ground position.
        """
        drops = self.data.setdefault("ground_items", {}).setdefault(self.ground_scope(), {})
        drops[f"drop-{self.state_version}"] = {"item": item, "position": list(position)}

    def drop_item(self, item):
        """Leave one tradeable item at the role's current position.

        Args:
            item: Item identifier from the tutorial catalogue.

        Raises:
            RuleError: The role has no eligible, unequipped copy to leave.
        """
        count = self.data["items"].get(item, 0)
        require(
            CONTENT["items"].get(item, {}).get("sell")
            and item not in QUEST_DELIVERY_ITEMS
            and count > (self.data["equipment"] == item),
            "item_not_droppable",
        )
        self.change_item(item, -1)
        self.place_ground_item(item, self.data["position"])

    def pick_item(self, drop_id):
        """Return one nearby personal drop to the role's inventory.

        Args:
            drop_id: Identifier included in the role's current ground item view.

        Raises:
            RuleError: The drop is unavailable or out of reach.
        """
        drops = self.ground_items()
        drop = drops.get(drop_id)
        require(drop is not None, "ground_item_not_found", 404)
        self.reach(drop["position"], 1, "ground_item_out_of_range")
        self.change_item(drop["item"], 1)
        del drops[drop_id]

    def buy(self, target):
        """Buy an item at its regular price, keeping the costume unique.

        Args:
            target: Item identifier from the tutorial catalog.
        Raises:
            RuleError: The merchant, item or required coins are unavailable,
                or the role already owns the costume.
        """
        self.reach_npc("field-merchant")
        price = CONTENT["items"].get(target, {}).get("buy")
        require(price is not None, "not_for_sale", 404)
        if COSTUME_DYE is not None and target == COSTUME_DYE["item"]:
            require(target not in self.data["items"], "costume_already_owned")
        self.buy_item(target, price)

    def buy_item(self, item, price):
        """Exchange coins for one catalog item in the role's campaign state.

        Args:
            item: Item identifier to add to the bag.
            price: Number of coins to subtract.
        Raises:
            RuleError: The role cannot pay the price.
        """
        require(self.data["coins"] >= price, "insufficient_coins")
        self.data["coins"] -= price
        self.change_item(item, 1)

    def merchant_offer_view(self):
        """Describe the current or next discount window for the selected role.

        Returns:
            The prices, UTC interval and personal quota, or None away from the merchant's scene.
        """
        offer = MERCHANT_OFFER
        if offer["npc"] not in self.visible_npcs():
            return None
        start, end = self.event_window(offer["window"])
        opened = self.now >= start
        purchased = self.data.get("merchant_offer_purchases", {}).get(offer["id"])
        return {
            **{name: offer[name] for name in ("id", "npc", "item", "price")},
            "regular_price": CONTENT["items"][offer["item"]]["buy"],
            "open": opened,
            "starts_at": start,
            "ends_at": end,
            "remaining": int(purchased is None or purchased < start),
        }

    def buy_merchant_offer(self, target):
        """Buy one discounted unit and consume this role's quota for the window.

        Args:
            target: Offer identifier from the tutorial catalog.
        Raises:
            RuleError: The offer is unknown, closed, exhausted, or unaffordable, or the merchant is out of reach.
        """
        require(target == MERCHANT_OFFER["id"], "merchant_offer_not_found", 404)
        self.reach_npc(MERCHANT_OFFER["npc"])
        offer = self.merchant_offer_view()
        require(offer["open"], "merchant_offer_closed")
        require(offer["remaining"] > 0, "merchant_offer_limit_reached")
        self.buy_item(offer["item"], offer["price"])
        self.data.setdefault("merchant_offer_purchases", {})[target] = offer["starts_at"]

    def sell(self, target):
        """Sell the requested quantity of an unequipped catalog item.

        Args:
            target: Catalog item identifier for one unit, or item and quantity.

        Raises:
            RuleError: The merchant is out of reach or the item cannot be sold.
        """
        item, quantity = (target, 1) if isinstance(target, str) else target
        self.reach_npc("field-merchant")
        price = CONTENT["items"].get(item, {}).get("sell")
        require(
            type(price) is int
            and price > 0
            and self.data["items"].get(item, 0) >= quantity
            and not self.is_equipped(item),
            "item_not_sellable",
        )
        self.change_item(item, -quantity)
        self.data["coins"] += price * quantity

    def is_equipped(self, item):
        """Return whether the role is wearing the item in either slot.

        Args:
            item: Item identifier from the tutorial catalog.

        Returns:
            True when the item is equipped or worn as a costume.
        """
        return item in (self.data["equipment"], self.data.get("costume"))

    def exchange_station_credits(self, target):
        """Exchange earned station credits for coins at the configured NPC.

        Args:
            target: Validated number of credits to exchange.

        Raises:
            RuleError: The NPC is out of reach or this role lacks enough credits.
        """
        self.reach_npc(STATION_EXCHANGE["npc"])
        balance = self.station_credits
        require(balance >= target, "insufficient_station_credits")
        self.data["station_credits"] = balance - target
        self.data["coins"] += target * STATION_EXCHANGE["coins_per_credit"] - STATION_EXCHANGE["fee"]

    def utc_day(self):
        """Return the UTC calendar date for this campaign as an ISO date string."""
        return datetime.fromtimestamp(self.now, UTC).date().isoformat()

    def daily_reward_status(self):
        """Report eligibility for the current UTC day.

        Returns:
            The UTC date, most recent claim date and availability for this role.
        """
        day = self.utc_day()
        claimed_on = self.data.get("daily_reward_on")
        return {
            "day": day,
            "claimed_on": claimed_on,
            "available": (self.guided and self.data["health"] > 0 and (claimed_on is None or claimed_on < day)),
        }

    def claim_daily_reward(self, target):
        """Add the configured daily supplies and mark their UTC claim date.

        Args:
            target: Daily supply identifier from the tutorial catalogue.

        Raises:
            RuleError: The reward is unknown, locked or already claimed.
        """
        require(target == DAILY_REWARD["id"], "daily_reward_not_found", 404)
        require(self.guided, "daily_reward_locked")
        status = self.daily_reward_status()
        require(status["available"], "daily_reward_already_claimed")
        self.change_item(DAILY_REWARD["item"], DAILY_REWARD["quantity"])
        self.data["daily_reward_on"] = status["day"]

    def activeness_status(self):
        """Report the selected role's UTC activity and separate tier eligibility.

        Returns:
            The UTC date, points from today's goals and claim status by reward ID.
        """
        day = self.utc_day()
        completed = self.data.get("activeness_goals", {})
        points = sum(completed.get(goal) == day for goal in ACTIVENESS["goals"])
        claims = self.data.get("activeness_claims", {})
        rewards = {}
        for reward_id, reward in ACTIVENESS["rewards"].items():
            required_points = reward["required_points"]
            claimed_on = claims.get(reward_id)
            rewards[reward_id] = {
                "required_points": required_points,
                "claimed_on": claimed_on,
                "available": (
                    self.data["health"] > 0 and points >= required_points and (claimed_on is None or claimed_on < day)
                ),
            }
        return {"day": day, "points": points, "rewards": rewards}

    def claim_activeness_reward(self, target):
        """Grant the selected day's tier without consuming points or other tiers.

        Args:
            target: Reward identifier from the tutorial activity catalog.
        Raises:
            RuleError: The reward is unknown, locked or already claimed.
        """
        reward = ACTIVENESS["rewards"].get(target)
        require(reward is not None, "activeness_reward_not_found", 404)
        status = self.activeness_status()
        tier = status["rewards"][target]
        claimed_on = tier["claimed_on"]
        require(claimed_on is None or claimed_on < status["day"], "activeness_reward_already_claimed")
        require(tier["available"], "activeness_reward_locked")
        self.change_item(reward["item"], reward["quantity"])
        self.data.setdefault("activeness_claims", {})[target] = status["day"]

    def event_reward_attempt(self, event_id):
        """Return the completed attempt within its saved reward window.

        Args:
            event_id: Scheduled quest identifier from the tutorial catalog.

        Returns:
            The eligible saved quest attempt, or None.
        """
        attempt = self.data["quests"].get(event_id)
        if attempt and attempt["status"] == "complete" and self.now < attempt.get("deadline", self.now):
            return attempt
        return None

    def claim_event_reward(self, target):
        """Grant one selected item for a completed scheduled quest attempt.

        Args:
            target: Legacy item identifier or tuple of event and item identifiers.

        Raises:
            RuleError: The event or choice is unknown, or the attempt cannot claim it.
        """
        rewards = event_rewards()
        if isinstance(target, str):
            legacy = CONTENT.get("event_reward")
            require(legacy is not None or len(rewards) <= 1, "event_reward_event_required", 400)
            event_id = legacy["quest"] if legacy is not None else next(iter(rewards), None)
            choice = target
        else:
            event_id, choice = target
        choices = rewards.get(event_id)
        require(choices is not None, "event_reward_not_found", 404)
        require(choice in choices, "event_reward_option_not_found", 404)
        attempt = self.event_reward_attempt(event_id)
        require(attempt is not None, "event_reward_unavailable")
        require("reward_choice" not in attempt, "event_reward_already_claimed")
        self.change_item(choice, choices[choice])
        attempt["reward_choice"] = choice

    def achievement_view(self):
        """Report progress toward the configured tutorial achievement.

        Returns:
            The achievement ID, completed and required quest counts, and claim state.
        """
        quests = ACHIEVEMENT["quests"]
        return {
            "id": ACHIEVEMENT["id"],
            "completed": sum(self.quest_status(quest) == "complete" for quest in quests),
            "required": len(quests),
            "claimed": self.data.get("claimed_achievement") == ACHIEVEMENT["id"],
        }

    def claim_achievement(self, target):
        """Grant the tutorial achievement reward and mark it as claimed.

        Args:
            target: Achievement identifier from the tutorial catalogue.

        Raises:
            RuleError: The achievement is unknown, incomplete or already claimed.
        """
        require(target == ACHIEVEMENT["id"], "achievement_not_found", 404)
        state = self.achievement_view()
        require(state["completed"] == state["required"], "achievement_locked")
        require(not state["claimed"], "achievement_already_claimed")
        self.change_item(ACHIEVEMENT["item"], ACHIEVEMENT["quantity"])
        self.data["claimed_achievement"] = target

    @property
    def companion_summon_allowed(self):
        """Use the authored restriction, with older scenes allowing companions."""
        return self.scene.get("allow_companion", True)

    @property
    def saved_companion_activation(self):
        """Return the configured companion's saved activation.

        Older untyped activations belong to the original Field Scout profile.

        Returns:
            True if summoned, False if dismissed, or None if unowned.
        """
        companion_type = COMPANION["id"]
        legacy = self.data.get("companion_active") if companion_type == "field-scout" else None
        return self.data.get("companion_activations", {}).get(companion_type, legacy)

    @saved_companion_activation.setter
    def saved_companion_activation(self, active):
        """Save the configured companion's activation.

        Args:
            active: Whether the owned companion is summoned.
        """
        self.data.setdefault("companion_activations", {})[COMPANION["id"]] = active

    @property
    def companion_active(self):
        """Expose an active companion only where it is allowed."""
        return self.saved_companion_activation is True and self.companion_summon_allowed

    def reconcile_companion(self):
        """Dismiss a saved activation when the scene disallows companions.

        The role keeps the owned companion and its progress. Clearing activation
        prevents a legacy save from restoring the effect on departure.

        Returns:
            Whether the saved activation changed.
        """
        if self.saved_companion_activation is True and not self.companion_summon_allowed:
            self.saved_companion_activation = False
            return True
        return False

    @property
    def companion_rank(self):
        """Return the saved rank of the current companion type.

        The old untyped rank belongs to the original Field Scout profile.

        Returns:
            The companion's earned rank, one if untrained, or None if unowned.
        """
        if self.saved_companion_activation is None:
            return None
        companion_type = COMPANION["id"]
        legacy_rank = self.data.get("companion_rank", 1) if companion_type == "field-scout" else 1
        return self.data.get("companion_ranks", {}).get(companion_type, legacy_rank)

    @property
    def gather_reach(self):
        """Return gathering reach with the active companion's earned bonuses."""
        if not self.companion_active:
            return 1
        training = (self.companion_rank - 1) * COMPANION_TRAINING["gather_reach_bonus_per_rank"]
        learned = self.current_companion_skill
        bonus = learned["gather_reach_bonus"] if learned is not None else 0
        return 1 + training + bonus

    @property
    def current_companion_skill(self):
        """Return the learned skill for the configured companion type and slot.

        Older single-skill saves remain readable. Untyped records establish
        their type through an unambiguous skill ID in the catalog.

        Returns:
            The saved skill for the current companion profile, or None.
        """
        slot = CONTENT.get("companion_skill_slot")
        profile_skills = self.data.get("companion_skills", {}).get(COMPANION["id"], {})
        if slot in profile_skills:
            return profile_skills[slot]
        learned = self.data.get("companion_skill")
        if learned is None or learned["slot"] != slot:
            return None
        if "companion_type" in learned:
            return learned if learned["companion_type"] == COMPANION["id"] else None
        types = {
            book["companion_type"]
            for item in CONTENT["items"].values()
            if (book := item.get("companion_skill")) is not None and book["id"] == learned["id"]
        }
        return learned if types == {COMPANION["id"]} else None

    def train_companion(self, target):
        """Spend the configured material to raise the active companion type's rank.

        Args:
            target: Companion identifier from the tutorial catalog.

        Raises:
            RuleError: The companion, active state, rank or material is ineligible.
        """
        require(target == COMPANION["id"], "companion_not_found", 404)
        rank = self.companion_rank
        require(rank is not None, "companion_not_owned")
        require(self.companion_active, "companion_not_active")
        require(rank < COMPANION_TRAINING["max_rank"], "companion_rank_cap")
        material, quantity = COMPANION_TRAINING["material"], COMPANION_TRAINING["quantity"]
        require(self.data["items"].get(material, 0) >= quantity, "companion_material_missing")
        self.change_item(material, -quantity)
        self.data.setdefault("companion_ranks", {})[target] = rank + 1

    def learn_companion_skill(self, target):
        """Spend one compatible book to fill the current companion profile's slot.

        Skills from other profiles stay saved and do not occupy this slot.

        Args:
            target: Item identifier for the book in the tutorial catalog.

        Raises:
            RuleError: The book, companion, skill slot or inventory is ineligible.
        """
        book = CONTENT["items"].get(target, {}).get("companion_skill")
        slot = CONTENT.get("companion_skill_slot")
        require(book is not None and slot is not None, "companion_book_not_found", 404)
        require(self.companion_rank is not None, "companion_not_owned")
        require(book["companion_type"] == COMPANION["id"], "companion_book_incompatible")
        require(self.current_companion_skill is None, "companion_skill_slot_occupied")
        require(self.data["items"].get(target, 0) > 0, "companion_book_missing")
        self.change_item(target, -1)
        profile_skills = self.data.setdefault("companion_skills", {}).setdefault(COMPANION["id"], {})
        profile_skills[slot] = {"id": book["id"], "slot": slot, "gather_reach_bonus": book["gather_reach_bonus"]}

    def companion_view(self):
        """Report companion ownership and availability for the selected character.

        The missing state identifies a role that has yet to claim the
        companion, including roles saved before the option was introduced.

        Returns:
            The configured companion and its claimable, owned, and active states.
        """
        active = self.saved_companion_activation
        return COMPANION | {
            "claimable": (
                active is None and self.data["health"] > 0 and self.quest_status(COMPANION["requires"]) == "complete"
            ),
            "owned": active is not None,
            "active": self.companion_active,
        }

    def change_companion(self, action, target):
        """Claim, summon, or dismiss the configured companion.

        Args:
            action: A validated companion action.
            target: Companion identifier from the tutorial catalog.

        Raises:
            RuleError: The companion is unknown, locked, or lacks the required ownership state.
        """
        require(target == COMPANION["id"], "companion_not_found", 404)
        active = self.saved_companion_activation
        if action == "claim_companion":
            require(self.quest_status(COMPANION["requires"]) == "complete", "companion_locked")
            require(active is None, "companion_already_claimed")
        else:
            require(active is not None, "companion_not_owned")
        if action == "summon_companion":
            require(self.companion_summon_allowed, "companion_scene_unavailable")
        self.saved_companion_activation = action == "summon_companion"

    @property
    def plot_unlocked(self):
        """Report whether the role can use its personal plot.

        Reuse the saved plot as the unlock marker so older layouts and guest
        invitations remain valid when a profile enables an explicit claim.
        """
        return "requires" not in CONTENT.get("plot", {}) or "plot" in self.data

    def plot_claim(self):
        """Grant an empty personal plot after the configured quest is complete.

        The campaign persists the layout with the action receipt, so retries
        do not reopen or reset an existing plot.

        Raises:
            RuleError: The role already owns a plot or has not completed the quest.
        """
        require("plot" not in self.data, "plot_already_claimed")
        require(self.quest_status(CONTENT["plot"]["requires"]) == "complete", "prerequisite_missing")
        self.data["plot"] = {}

    def plot_view(self, owner_id, viewer_id):
        """Return the plot layout for the owner or an allowed role.

        A saved role without plot data starts with an empty layout.

        Args:
            owner_id: Character who owns the plot.
            viewer_id: Selected character requesting the view.

        Returns:
            The plot owner, dimensions, and placed objects.

        Raises:
            RuleError: The viewer has no access to the plot.
        """
        self.require_plot_access(owner_id, viewer_id)
        objects = self.data.get("plot", {}).get("objects", [])
        return {
            "owner_id": owner_id,
            "size": CONTENT["plot"]["size"],
            "objects": [{key: value for key, value in item.items() if key != "guid"} for item in objects],
        }

    def require_plot_access(self, owner_id, viewer_id):
        """Check the current owner or guest's permission to read the plot.

        Args:
            owner_id: Character who owns the plot.
            viewer_id: Selected character requesting access.

        Raises:
            RuleError: The plot is locked or the selected role lacks a grant.
        """
        plot = self.data.get("plot", {})
        require(owner_id == viewer_id or viewer_id in plot.get("guests", ()), "plot_not_found", 404)
        require(self.plot_unlocked, "plot_locked")

    def plot_objects(self):
        """Assign missing identities from the layout's persistent counter.

        Legacy layouts store objects in insertion order. Assign their missing
        identities before removal can change that order.

        Returns:
            The mutable objects installed on the plot.
        """
        plot = self.data.get("plot", {})
        objects = plot.get("objects", [])
        for item in objects:
            if "guid" not in item:
                item["guid"] = plot["last_object_guid"] = plot.get("last_object_guid", 0) + 1
        return objects

    @staticmethod
    def require_plot_cell(cell):
        """Check a parsed cell against the tutorial plot's dimensions.

        Args:
            cell: Two-dimensional plot coordinate.

        Raises:
            RuleError: The cell lies outside the plot.
        """
        x, z = cell
        width, depth = CONTENT["plot"]["size"]
        require(0 <= x < width and 0 <= z < depth, "plot_cell_out_of_bounds")

    def build_plot_object(self, target, *, upgrade):
        """Place or upgrade an object at the configured coin cost.

        Check the cell, current level and balance before changing the layout.

        Args:
            target: Object kind and its two-dimensional cell.
            upgrade: Whether an existing object must be upgraded.

        Raises:
            RuleError: The cell, object, upgrade level, or balance is ineligible.
        """
        kind, cell = target
        self.require_plot_cell(cell)
        profile = CONTENT["plot"]
        rules = profile["objects"].get(kind)
        require(rules is not None, "plot_object_not_found", 404)
        objects = self.data.get("plot", {}).get("objects", [])
        current = next((item for item in objects if item["cell"] == cell), None)
        if upgrade:
            require(current is not None, "plot_cell_empty")
            require(current["kind"] == kind, "plot_object_changed")
            level = current["level"]
        else:
            require(current is None, "plot_cell_occupied")
            level = 0
        require(level < len(rules["costs"]), "plot_level_max")
        cost = rules["costs"][level]
        require(self.data["coins"] >= cost, "insufficient_coins")
        self.data["coins"] -= cost
        if current is None:
            self.data.setdefault("plot", {})["objects"] = [*objects, {"kind": kind, "cell": cell, "level": 1}]
            self.plot_objects()
        else:
            current["level"] += 1

    def place_plot_furniture(self, furniture_id, cell, owned):
        """Install an available decoration using the existing plot identity counter.

        Args:
            furniture_id: Authored furniture identifier for the home profile.
            cell: Free cell on the owner's existing plot grid.
            owned: Total quantity of this furniture before counting placements.

        Returns:
            Whether one more instance could be placed.

        Raises:
            RuleError: The cell lies outside the plot or is occupied.
        """
        plot = self.data.setdefault("plot", {})
        objects = plot.setdefault("objects", [])
        if sum(item.get("furniture_id") == furniture_id for item in objects) >= owned:
            return False
        self.require_plot_cell(cell)
        require(not any(item["cell"] == cell for item in objects), "plot_cell_occupied")
        objects.append({"kind": "furniture", "furniture_id": furniture_id, "cell": cell, "level": 1})
        self.plot_objects()
        return True

    def plot_move(self, target):
        """Move an existing object to an empty cell on the owner's plot.

        Update its position in place to preserve the saved level, kind, and
        any other object state in the same campaign transaction.

        Args:
            target: Source and destination cells in receipt order.

        Raises:
            RuleError: A cell is outside the plot, empty at the source, or
                occupied at the destination.
        """
        source, destination = target
        self.require_plot_cell(source)
        self.require_plot_cell(destination)
        objects = self.data.get("plot", {}).get("objects", [])
        current = next((item for item in objects if item["cell"] == source), None)
        require(current is not None, "plot_cell_empty")
        require(not any(item["cell"] == destination for item in objects), "plot_cell_occupied")
        current["cell"] = destination

    def plot_remove(self, target):
        """Remove the matching building from the owner's plot.

        Args:
            target: Expected object kind and its current cell.

        Raises:
            RuleError: The cell lies outside the plot or holds a different object.
        """
        kind, cell = target
        self.require_plot_cell(cell)
        objects = self.plot_objects()
        current = next((item for item in objects if item["cell"] == cell), None)
        require(current is not None, "plot_cell_empty")
        require(current["kind"] == kind, "plot_object_changed")
        objects.remove(current)

    def plot_guest(self, target):
        """Set a selected character's permission to read this plot.

        Retire the version recorded for a revoked grant. A subsequent grant
        starts from the guest's then-current campaign version.

        Args:
            target: Existing guest character ID and whether to allow access.
        """
        role_id, allowed = target
        plot = self.data.setdefault("plot", {})
        guests = set(plot.get("guests", ()))
        if allowed:
            guests.add(role_id)
        else:
            guests.discard(role_id)
            plot.get("guest_state_at_grant", {}).pop(str(role_id), None)
        plot["guests"] = sorted(guests)

    def plot_enter(self, owner_id):
        """Record the plot this role has opened for inspection.

        Args:
            owner_id: Plot owner whose guest permission has been checked.
        """
        self.data["plot_visit_owner"] = owner_id

    def plot_leave(self):
        """End the role's active plot visit.

        Raises:
            RuleError: The role has no active plot visit.
        """
        require(self.data.pop("plot_visit_owner", None) is not None, "plot_not_entered", 404)

    def trial_progress_status(self):
        """Report the configured trial's readiness for this role."""
        if self.data.get("trial_progress_claimed"):
            return "complete"
        quest = CONTENT["trial_progress"]["requires"]
        return "available" if self.quest_status(quest) == "complete" else "locked"

    def claim_trial_progress(self):
        """Award and mark the single configured trial step in the receipt transaction."""
        status = self.trial_progress_status()
        require(status != "complete", "trial_progress_already_claimed")
        require(status == "available", "prerequisite_missing")
        reward = CONTENT["trial_progress"]["reward"]
        self.change_item(reward["item"], reward["quantity"])
        self.data["trial_progress_claimed"] = True

    def apply(self, action, target, skill, *, training_hall_id=None):
        """Apply an action to this character's campaign.

        Character actions require a living role, apart from respawn.

        Args:
            action: Validated action name.
            target: Action-specific argument.
            skill: Skill identifier for a combat request.
            training_hall_id: Current guild identifier for a training purchase.

        Returns:
            The target identifier when an actual combat hit needs publication.

        Raises:
            RuleError: The character or target does not meet the action rules.
        """
        if action == "respawn":
            self.respawn()
            return
        require(self.data["health"] > 0, "character_defeated")
        if action == "use_skill":
            return target if self.use_skill(target, skill) else None
        if action == "skill_use":
            slot, monster = target
            return monster if self.use_skill(monster, skill_bar.bound_skill(self.data, slot)) else None
        if action == "skill_interrupt":
            self.skill_interrupt()
        elif action in skill_bar.EDIT_ACTIONS:
            if action == "skill_assign":
                self.available_skill(target[1])
            skill_bar.edit(self.data, CONTENT["skills"], action, target)
        elif action == "wait":
            self.wait()
        elif action == "brace":
            self.brace()
        elif action in ("takeoff", "land", "cancel_landing"):
            self.change_flight(action)
        elif action == "dialogue_close":
            self.dialogue_close()
        elif action == "plot_leave":
            self.plot_leave()
        elif action == "plot_claim":
            self.plot_claim()
        elif action == "claim_trial_progress":
            self.claim_trial_progress()
        elif action == "unequip_costume":
            self.unequip_costume()
        elif action in PLOT_BUILD_ACTIONS:
            self.build_plot_object(target, upgrade=action == "plot_upgrade")
        elif action in COMPANION_ACTIONS:
            self.change_companion(action, target)
        elif action == "guild_train":
            self.train_at_guild(training_hall_id)
        else:
            getattr(self, action)(target)

    def instance_view(self):
        instance = self.data["instance"]
        if instance is None:
            return None
        point = self.instance_return_point()
        return {
            **instance,
            "return_to": {"scene": point["scene"], "position": world_position(point["position"])},
            "remaining": max(0, instance["deadline"] - self.now),
        }

    def events_view(self):
        """List scheduled events visible to this role with their UTC windows.

        Unlock through the same prerequisites used when accepting a
        quest. During a closed window, show the next occurrence so the
        client can display the upcoming start time. A completed attempt
        shows its reward offer until the same deadline.

        Returns:
            Visible events with their windows and any reward offer.
        """
        events = []
        rewards = event_rewards()
        for event_id, quest in CONTENT["quests"].items():
            window = quest.get("window")
            if window is None or not self.quest_prerequisites_met(quest):
                continue
            start, end = self.event_window(window)
            is_open = self.now >= start
            event = {"id": event_id, "open": is_open, "starts_at": start, "ends_at": end}
            if event_id in rewards and (attempt := self.event_reward_attempt(event_id)) is not None:
                event["reward"] = {"choices": rewards[event_id], "chosen": attempt.get("reward_choice")}
            events.append(event)
        return events

    def view(self, *, locale="EN"):
        """Return the campaign state visible to this role.

        The same view is used for state queries and saved action replies.
        Scheduled quests include their remaining time in seconds. Include
        visible party drops and personal drops in the current scene and instance.
        Include the role's costume and saved colors when present.
        Active shared objectives use the same visible NPCs as the talk action.
        An open route-note conversation can show its saved response window.

        Args:
            locale: Locale used for the current dialogue.

        Returns:
            The role's state, scene objects, and current instance.
        """
        scene = self.scene
        visible_npcs = self.visible_npcs()
        quests = {}
        for quest, state in self.data["quests"].items():
            quests[quest] = state
            if "deadline" in state:
                remaining = max(0, state["deadline"] - self.now) if state["status"] == "active" else 0
                quests[quest] = state | {"remaining": remaining}
            definition = CONTENT["quests"].get(quest, {})
            choices = definition.get("reward", {}).get("choices")
            if (
                choices
                and self.data["health"] > 0
                and (position := visible_npcs.get(definition["npc"])) is not None
                and distance(self.data["position"], position) <= NPC_REACH
                and self.quest_turn_in_error(quest, definition) is None
            ):
                quests[quest] = quests[quest] | {"reward_choices": choices}
        show_dialogue = self.region_allows_npc(self.data.get("dialogue", {}).get("npc"))
        dialogue = self.dialogue_view(locale) if show_dialogue else None
        story_prompt = self.data.get("story_prompt")
        brace_deadline = self.brace_deadline
        plot_owner = self.data.get("plot_visit_owner")
        instance = self.data["instance"]
        shared_objectives = []
        if instance and "party_id" in instance and instance["status"] == "active" and self.data["health"]:
            shared_objectives = [
                {
                    "quest": objective["quest"],
                    "action": "talk",
                    "target": name,
                    "position": world_position(visible_npcs[name]),
                }
                for name, objective in scene.get("shared_talk", {}).items()
                if name in visible_npcs
            ]
        companion_progress = {"rank": self.companion_rank, "gather_reach": self.gather_reach}
        if (learned := self.current_companion_skill) is not None:
            companion_progress["skill"] = {key: learned[key] for key in ("id", "slot")}
        ground_items = [
            {"id": drop_id, "item": drop["item"], "position": world_position(drop["position"])}
            for drop_id, drop in self.ground_items().items()
        ]
        return {
            **{
                name: self.data[name]
                for name in (
                    "scene",
                    "health",
                    "energy",
                    "coins",
                    "xp",
                    "items",
                    "equipment",
                    "last_instance",
                )
            },
            **{name: self.data[name] for name in ("costume", "costume_colors") if name in self.data},
            "station_credits": self.station_credits,
            "craft": self.craft_view,
            "quests": quests,
            **({"learned_skills": self.data["learned_skills"]} if "learned_skills" in self.data else {}),
            **({"skill_ranks": self.data["skill_ranks"]} if "skill_ranks" in self.data else {}),
            **({"dialogue": dialogue} if dialogue is not None else {}),
            **(
                {"story_prompt": story_prompt}
                if show_dialogue
                and self.story_timing is not None
                and story_prompt is not None
                and self.now < story_prompt["deadline"]
                and self.data.get("dialogue") == STORY_PROMPT_DIALOGUE
                and self.data["health"] > 0
                else {}
            ),
            **({"pending_cast": pending} if (pending := self.pending_cast) is not None else {}),
            **({"plot_visit": {"owner_id": plot_owner}} if plot_owner is not None else {}),
            **({"plot_unlocked": self.plot_unlocked} if "requires" in CONTENT.get("plot", {}) else {}),
            **({"trial_progress": self.trial_progress_status()} if "trial_progress" in CONTENT else {}),
            "state_version": self.state_version,
            "companion": self.companion_view(),
            "companion_progress": companion_progress,
            "position": world_position(self.data["position"]),
            **({"region": region} if (region := self.region) is not None else {}),
            "movement_mode": "flight" if self.flying else "ground",
            **({"landing_deadline": self.data["landing_deadline"]} if "landing_deadline" in self.data else {}),
            "level": self.level,
            "max_health": self.max_health,
            "max_energy": self.max_energy,
            "guild_training_rank": self.guild_training_rank,
            **(
                {"guild_training_direction": direction}
                if (direction := self.guild_training_direction) is not None
                else {}
            ),
            "temporary_effects": [
                {
                    "id": "brace",
                    "expires_at": brace_deadline,
                    "remaining": brace_deadline - self.now,
                    "damage_reduction": BRACE_DAMAGE_REDUCTION,
                }
            ]
            if brace_deadline
            else [],
            "bounds": {"size": scene["size"], "entry_limit_x": self.entry_limit(), "walls": scene["walls"]},
            "npcs": [{"id": name, "position": world_position(at)} for name, at in visible_npcs.items()],
            **({"shared_objectives": shared_objectives} if shared_objectives else {}),
            "monsters": [
                {"id": name, "position": world_position(monster["at"]), "health": self.data["monsters"][name]}
                for name, monster in self.active_monsters().items()
            ],
            **({"party_loot": self.party_loot} if self.party_loot else {}),
            **({"ground_items": ground_items} if ground_items else {}),
            "nodes": [
                {"id": name, "position": world_position(node["at"]), "available": name not in self.data["gathered"]}
                for name, node in scene.get("nodes", {}).items()
            ],
            "portals": [
                {
                    "id": name,
                    "position": world_position(portal["at"]),
                    **(
                        {"phase_open": self.portal_phase_open(portal)}
                        if "instance_phase" in portal or "requires_clear" in portal
                        else {}
                    ),
                }
                for name, portal in scene["portals"].items()
            ],
            "instance": self.instance_view(),
            "skill_bar": skill_bar.view(self.data),
            "achievement": self.achievement_view(),
            **({"learned_recipes": self.data["learned_recipes"]} if "learned_recipes" in self.data else {}),
        }


TARGET_ACTIONS = {
    "move",
    "talk",
    "dialogue_choose",
    "accept",
    "abandon",
    "turn_in",
    "travel",
    "party_travel",
    "gather",
    "use_skill",
    "skill_upgrade",
    "skill_reset",
    "recipe_learn",
    "recipe_make",
    "exchange_station_credits",
    "buy_merchant_offer",
    "skill_learn",
    "equip",
    "use_item",
    "buy",
    "sell",
    "claim_daily_reward",
    "claim_event_reward",
    "claim_achievement",
    "claim_activeness_reward",
    *COMPANION_ACTIONS,
    *guild.STORAGE_ACTIONS,
    "train_companion",
    "learn_companion_skill",
    "guild_select_training",
    "pick_party_loot",
    "drop_item",
    "pick_item",
}
NO_TARGET_ACTIONS = {
    "wait",
    "respawn",
    "brace",
    "plot_leave",
    "plot_claim",
    "skill_interrupt",
    "dialogue_close",
    "unequip_costume",
    "takeoff",
    "land",
    "cancel_landing",
    "claim_trial_progress",
}
FOLLOW_ACTIONS = {"follow_start", "follow_step", "follow_stop"}
PLOT_BUILD_ACTIONS = {"plot_place", "plot_upgrade"}
PLOT_EDIT_ACTIONS = PLOT_BUILD_ACTIONS | {"plot_guest", "plot_move", "plot_remove"}
PLOT_ACTIONS = PLOT_EDIT_ACTIONS | {"plot_enter"}


def parse_plot_target(action, target):
    """Validate a plot action's arguments and return them in receipt order.

    Named input fields can arrive in either order. The returned arguments
    identify the same action when clients retry with reordered fields.

    Args:
        action: Validated plot action name.
        target: Plot owner ID for entry or a JSON object with named arguments.

    Returns:
        Owner ID, object kind and cell, guest and access, or source and destination.

    Raises:
        RuleError: An action argument is missing or invalid.
    """
    if action == "plot_enter":
        require(type(target) is int and 0 < target < 2**63, "invalid_target", 400)
        return target
    require(isinstance(target, dict), "invalid_target", 400)
    if action in PLOT_BUILD_ACTIONS or action == "plot_remove":
        kind, cell = target.get("kind"), target.get("cell")
        require(
            target.keys() == {"kind", "cell"}
            and isinstance(kind, str)
            and ID_PATTERN.fullmatch(kind)
            and isinstance(cell, list)
            and len(cell) == 2
            and all(type(value) is int for value in cell),
            "invalid_target",
            400,
        )
        return kind, cell
    if action == "plot_move":
        source, destination = target.get("from"), target.get("to")
        require(
            target.keys() == {"from", "to"}
            and all(
                isinstance(cell, list) and len(cell) == 2 and all(type(value) is int for value in cell)
                for cell in (source, destination)
            ),
            "invalid_target",
            400,
        )
        return source, destination
    role_id, allowed = target.get("role_id"), target.get("allowed")
    require(
        target.keys() == {"role_id", "allowed"}
        and type(role_id) is int
        and 0 < role_id < 2**63
        and type(allowed) is bool,
        "invalid_target",
        400,
    )
    return role_id, allowed


def parse_command(body, *, party_follow=False):
    """Validate the request and normalize its action arguments.

    Args:
        body: JSON object describing a campaign action.
        party_follow: Whether the server enabled explicit party following.

    Returns:
        Request identifier, action, target, optional skill, and expected version.

    Raises:
        RuleError: The request fails input validation.
    """
    action, target, skill = body.get("action"), body.get("target"), body.get("skill")
    key = body.get("request_id")
    expected_version = body.get("state_version")
    require(isinstance(key, str) and ID_PATTERN.fullmatch(key), "invalid_request_id", 400)
    if "state_version" in body:
        require(type(expected_version) is int and 0 <= expected_version < 2**63, "invalid_state_version", 400)
    supported_actions = (
        TARGET_ACTIONS
        | NO_TARGET_ACTIONS
        | PLOT_ACTIONS
        | skill_bar.ACTIONS
        | trade.ACTIONS
        | {"guild_train", "dye_costume", "story_respond", "heal_party_member"}
    )
    if party_follow:
        supported_actions.update(FOLLOW_ACTIONS)
    require(isinstance(action, str) and action in supported_actions, "unknown_action", 400)
    if action in PLOT_ACTIONS:
        target = parse_plot_target(action, target)
    elif action in skill_bar.ACTIONS:
        target = skill_bar.parse_target(action, target)
    elif action in trade.ACTIONS:
        target = trade.parse_target(action, target, CONTENT["items"])
    elif action == "move":
        require(
            isinstance(target, list)
            and len(target) == 3
            and all(type(value) is int for value in target)
            and target[1] == 0,
            "invalid_position",
            400,
        )
    elif action == "follow_start":
        require(type(target) is int and 0 < target < 2**63, "invalid_target", 400)
    elif action == "heal_party_member":
        require(
            isinstance(target, dict)
            and target.keys() == {"role_id", "item"}
            and type(target["role_id"]) is int
            and 0 < target["role_id"] < 2**63
            and isinstance(target["item"], str)
            and ID_PATTERN.fullmatch(target["item"]),
            "invalid_target",
            400,
        )
        target = target["role_id"], target["item"]
    elif action == "exchange_station_credits":
        require(
            type(target) is int and 1 <= target <= STATION_EXCHANGE["max_credits"], "invalid_station_credit_amount", 400
        )
    elif action == "dye_costume":
        require(
            isinstance(target, dict)
            and target.keys() == {"item", "color"}
            and all(isinstance(value, str) and ID_PATTERN.fullmatch(value) for value in target.values()),
            "invalid_target",
            400,
        )
        target = target["item"], target["color"]
    elif action == "story_respond":
        require(
            isinstance(target, dict)
            and target.keys() == {"attempt_id", "command"}
            and all(isinstance(value, str) and ID_PATTERN.fullmatch(value) for value in target.values()),
            "invalid_target",
            400,
        )
        target = target["attempt_id"], target["command"]
    elif action == "claim_event_reward" and isinstance(target, dict):
        require(
            target.keys() == {"event", "choice"}
            and all(isinstance(value, str) and ID_PATTERN.fullmatch(value) for value in target.values()),
            "invalid_target",
            400,
        )
        target = (target["event"], target["choice"])
    elif action == "turn_in" and isinstance(target, dict):
        require(
            target.keys() == {"quest", "reward"}
            and all(isinstance(value, str) and ID_PATTERN.fullmatch(value) for value in target.values()),
            "invalid_target",
            400,
        )
        target = (target["quest"], target["reward"])
    elif action == "sell" and isinstance(target, dict):
        item, quantity = target.get("item"), target.get("quantity")
        require(
            target.keys() == {"item", "quantity"}
            and isinstance(item, str)
            and ID_PATTERN.fullmatch(item)
            and type(quantity) is int
            and quantity > 0,
            "invalid_target",
            400,
        )
        target = item if quantity == 1 else (item, quantity)
    elif action in TARGET_ACTIONS:
        require(isinstance(target, str) and ID_PATTERN.fullmatch(target), "invalid_target", 400)
    else:
        require(target is None, "unexpected_target", 400)
    if action == "use_skill":
        require(isinstance(skill, str) and ID_PATTERN.fullmatch(skill), "invalid_skill", 400)
    else:
        require(skill is None, "unexpected_skill", 400)
    return key, action, target, skill, expected_version


def initialize(database):
    """Validate authored campaign rules before creating campaign storage.

    Args:
        database: Connection used to initialize the campaign schema.

    Raises:
        ValueError: A movement, training, crafting, skill, or reward rule is invalid.
    """
    validate_matchmaking_profiles(CONTENT["scenes"])
    if "chat_emotes" in CONTENT:
        emotes = CONTENT["chat_emotes"]
        if (
            not isinstance(emotes, list)
            or not all(isinstance(emote, str) and ID_PATTERN.fullmatch(emote) for emote in emotes)
            or len(set(emotes)) != len(emotes)
        ):
            raise ValueError("Scene chat emotes require distinct authored identifiers")
    if "trial_progress" in CONTENT:
        trial = CONTENT["trial_progress"]
        if not isinstance(trial, dict) or trial.keys() != {"requires", "reward"}:
            raise ValueError("Trial progress requires one authored quest and reward")
        quest, reward = trial["requires"], trial["reward"]
        if (
            not isinstance(quest, str)
            or (quest != INTRO_QUEST_ID and quest not in CONTENT["quests"])
            or not isinstance(reward, dict)
            or reward.keys() != {"item", "quantity"}
            or not isinstance(reward["item"], str)
            or reward["item"] not in CONTENT["items"]
            or type(reward["quantity"]) is not int
            or reward["quantity"] < 1
        ):
            raise ValueError("Trial progress requires one authored quest and positive catalog reward")
        if COSTUME_DYE is not None and reward["item"] == COSTUME_DYE["item"] and reward["quantity"] != 1:
            raise ValueError("Trial progress requires quantity 1 for a unique costume")
    if "guild_training_directions" in CONTENT:
        directions = CONTENT["guild_training_directions"]
        if (
            not isinstance(directions, dict)
            or len(directions) != 2
            or any(not isinstance(name, str) or not ID_PATTERN.fullmatch(name) for name in directions)
            or list(directions.values()).count("max_energy") != 1
            or list(directions.values()).count("max_health") != 1
        ):
            raise ValueError("Guild training requires one max_energy direction and one max_health direction")
    if "bag_item_kinds" in CRAFT_TRAINING:
        capacity = CRAFT_TRAINING["bag_item_kinds"]
        if type(capacity) is not int or capacity <= 0:
            raise ValueError("Craft training bag_item_kinds must be a positive integer")
    for scene, profile in CONTENT["scenes"].items():
        if "allow_companion" in profile and type(profile["allow_companion"]) is not bool:
            raise ValueError(f"Scene {scene}: allow_companion must be a boolean")
        if "allow_flight" in profile and type(profile["allow_flight"]) is not bool:
            raise ValueError(f"Scene {scene}: allow_flight must be a boolean")
        if "region_boundary" in profile:
            boundary = profile["region_boundary"]
            if (
                not isinstance(boundary, dict)
                or not {"x", "west", "east"} <= boundary.keys() <= {"x", "west", "east", "landmarks"}
                or type(boundary["x"]) is not int
                or not 0 < boundary["x"] < profile["size"][0]
                or not all(
                    isinstance(boundary[side], str) and ID_PATTERN.fullmatch(boundary[side])
                    for side in ("west", "east")
                )
                or boundary["west"] == boundary["east"]
            ):
                raise ValueError(f"Scene {scene}: region_boundary requires two distinct regions within the grid")
            landmarks = boundary.get("landmarks", {})
            if not isinstance(landmarks, dict) or any(
                name not in profile.get("npcs", {}) or region not in (boundary["west"], boundary["east"])
                for name, region in landmarks.items()
            ):
                raise ValueError(f"Scene {scene}: landmarks require known NPCs and regions")
        if "landing_delay_seconds" in profile:
            delay = profile["landing_delay_seconds"]
            if profile.get("allow_flight") is not True or type(delay) is not int or not 1 <= delay <= 30:
                raise ValueError(f"Scene {scene}: landing_delay_seconds must be 1–30 in a flight scene")
        phases = ("entry", "warden") if "sentinel" in INSTANCES.get(scene, {}) else ("warden",)
        for portal in profile.get("portals", {}).values():
            if "instance_phase" in portal and (scene not in INSTANCES or portal["instance_phase"] not in phases):
                raise ValueError(f"Scene {scene}: portal instance_phase requires a supported instance phase")
            if "requires_clear" in portal:
                destination = portal.get("scene")
                arrival = portal.get("arrival")
                if (
                    portal["requires_clear"] is not True
                    or scene not in INSTANCES
                    or "instance_phase" in portal
                    or portal.get("return_to_entry")
                    or not isinstance(destination, str)
                    or destination not in CONTENT["scenes"]
                    or (destination != scene and destination in INSTANCES)
                    or not isinstance(arrival, list)
                    or len(arrival) != 2
                    or any(type(cell) is not int for cell in arrival)
                ):
                    raise ValueError(f"Scene {scene}: requires_clear needs an instance and a valid portal route")
                try:
                    require_position(CONTENT["scenes"][destination], arrival)
                except RuleError as error:
                    raise ValueError(f"Scene {scene}: requires_clear portal arrival is blocked") from error
    reset = CONTENT.get("skill_reset")
    if reset is not None and (
        not isinstance(reset, dict)
        or reset.keys() != {"requires"}
        or not isinstance(reset["requires"], str)
        or (reset["requires"] != INTRO_QUEST_ID and reset["requires"] not in CONTENT["quests"])
    ):
        raise ValueError("Skill reset requires an authored quest")
    plot = CONTENT.get("plot", {})
    if "allow_remove" in plot and type(plot["allow_remove"]) is not bool:
        raise ValueError("Personal plot allow_remove must be a boolean")
    if "requires" in plot:
        quest_id = plot["requires"]
        if not isinstance(quest_id, str) or (quest_id != INTRO_QUEST_ID and quest_id not in CONTENT["quests"]):
            raise ValueError("Personal plot claim requires an authored quest")
    for skill, profile in CONTENT["skills"].items():
        for rank in (profile, *profile.get("upgrades", ())):
            if "release_window_seconds" in rank:
                window = rank["release_window_seconds"]
                if type(window) is not int or window <= 0:
                    raise ValueError(f"Skill {skill}: release_window_seconds must be a positive integer")
    additional_rewards = CONTENT.get("event_rewards", {})
    if not isinstance(additional_rewards, dict):
        raise ValueError("Additional event rewards require a mapping by scheduled quest ID")
    legacy_reward = CONTENT.get("event_reward")
    if legacy_reward is not None and (
        not isinstance(legacy_reward, dict)
        or legacy_reward.keys() != {"quest", "choices"}
        or not isinstance(legacy_reward["quest"], str)
        or legacy_reward["quest"] in additional_rewards
    ):
        raise ValueError("The singular event reward requires a distinct scheduled quest ID and choices")
    for event_id, choices in event_rewards().items():
        if (
            "window" not in CONTENT["quests"].get(event_id, {})
            or not isinstance(choices, dict)
            or not choices
            or any(
                item not in CONTENT["items"] or type(count) is not int or count < 1 for item, count in choices.items()
            )
        ):
            raise ValueError(f"Event {event_id}: rewards require a scheduled quest and positive catalog quantities")
    for quest_id, quest in CONTENT["quests"].items():
        companion_reward = quest["reward"].get("companion")
        if companion_reward is not None and companion_reward != COMPANION["id"]:
            raise ValueError(f"Quest {quest_id}: companion reward must match the configured companion")
        if "choices" in quest["reward"]:
            choices = quest["reward"]["choices"]
            if (
                "window" in quest
                or not isinstance(choices, dict)
                or not choices
                or any(
                    item not in CONTENT["items"] or type(count) is not int or count < 1
                    for item, count in choices.items()
                )
            ):
                raise ValueError(f"Quest {quest_id}: choices require configured items and positive quantities")
    database.executescript("""
        CREATE TABLE IF NOT EXISTS campaign_state (
            character_id INTEGER PRIMARY KEY REFERENCES characters (id),
            state TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS campaign_public_parcel_claims (
            parcel_id TEXT PRIMARY KEY NOT NULL,
            account_id TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS campaign_requests (
            character_id INTEGER NOT NULL REFERENCES characters (id),
            request_id TEXT NOT NULL,
            command TEXT NOT NULL,
            response TEXT NOT NULL,
            PRIMARY KEY (character_id, request_id)
        );
    """)


def load(database, character_id, now, *, story_timing=None):
    """Restore one role's campaign with the active author profile.

    Args:
        database: SQLite connection for looking up saved state.
        character_id: Role whose campaign is being restored.
        now: Current time in Unix seconds.
        story_timing: Optional author profile for the route-note response.

    Returns:
        The restored campaign or a new campaign when no state exists.
    """
    row = database.execute("SELECT state FROM campaign_state WHERE character_id = ?", (character_id,)).fetchone()
    guided = database.execute("SELECT 1 FROM met_guide WHERE character_id = ?", (character_id,)).fetchone()
    return Campaign(now, json.loads(row["state"]) if row else None, bool(guided), story_timing=story_timing)


def save(database, character_id, campaign):
    """Persist the campaign state together with its new version.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Role that owns the state.
        campaign: Campaign whose current state is being saved.

    Raises:
        IntegrityError: The state row was not written.
    """
    campaign.data["state_version"] = campaign.state_version + 1
    saved = database.execute(
        """
        INSERT INTO campaign_state (character_id, state) VALUES (?, ?)
        ON CONFLICT (character_id) DO UPDATE SET state = excluded.state
    """,
        (character_id, json.dumps(campaign.data)),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save campaign state")
    if campaign.guided:
        database.execute("INSERT OR IGNORE INTO met_guide (character_id) VALUES (?)", (character_id,))


def clear_party_follow(database, role_ids, removed_role_id):
    """Clear follow selections owned by or directed at a removed party member.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_ids: Members of the party before the removal.
        removed_role_id: Character whose membership is being removed.

    Raises:
        IntegrityError: A changed follow selection could not be saved.
    """
    role_ids = tuple(role_ids)
    placeholders = ", ".join("?" for _ in role_ids)
    rows = database.execute(
        f"SELECT character_id, state FROM campaign_state WHERE character_id IN ({placeholders})",
        role_ids,
    ).fetchall()
    for row in rows:
        state = json.loads(row["state"])
        selection = state.get("party_follow")
        if "party_follow" not in state or (
            row["character_id"] != removed_role_id
            and (not isinstance(selection, dict) or selection.get("target_id") != removed_role_id)
        ):
            continue
        state.pop("party_follow")
        saved = database.execute(
            "UPDATE campaign_state SET state = ? WHERE character_id = ?", (json.dumps(state), row["character_id"])
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not clear the removed party member's follow selection")


def refresh(database, character_id, now, *, story_timing=None):
    """Load a campaign and reconcile its saved state.

    Check quest deadlines before applying shared instance events, then load
    the drops visible from the resulting state.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Character whose campaign is being restored.
        now: Current time in Unix seconds.
        story_timing: Optional author profile for the route-note response.

    Returns:
        The campaign state after reconciling saved timers, movement mode and resource caps.
    """
    game = load(database, character_id, now, story_timing=story_timing)
    changed = game.expire_scheduled_quests()
    changed = game.reconcile_flight() or changed
    changed = game.reconcile_companion() or changed
    changed = game.clamp_resources() or changed
    changed = shared_instance.synchronize(database, character_id, game) or changed
    changed = game.respawn_due_monsters() or changed
    if game.expire() or changed:
        save(database, character_id, game)
    game.party_loot = shared_instance.loot_view(database, game)
    return game


def party_companions(database, character_id, game):
    """List summoned companions in the viewer's refreshed shared instance.

    Args:
        database: Connection in the transaction used to refresh the viewer.
        character_id: Selected character viewing its group.
        game: Refreshed campaign for the viewer.

    Returns:
        Public companion identities before filtering out offline roles.
    """
    instance = game.data["instance"]
    if (
        not instance
        or "party_id" not in instance
        or instance["status"] != "active"
        or game.now >= instance["deadline"]
        or not game.data["health"]
    ):
        return []
    visible = []
    for member in party_members(database, instance["party_id"]):
        owner_id = member["id"]
        if owner_id == character_id:
            continue
        peer = load(database, owner_id, game.now)
        location = peer.data["instance"]
        if (
            peer.companion_active
            and peer.data["health"] > 0
            and peer.data["scene"] == game.data["scene"]
            and location
            and location["status"] == "active"
            and location["id"] == instance["id"]
            and location.get("party_id") == instance["party_id"]
        ):
            visible.append({"owner_id": owner_id, "companion_id": COMPANION["id"], "active": True})
    return visible


def share_talk(database, character_id, game, target):
    """Credit a configured talk objective to eligible nearby party members.

    Save the other roles in the same transaction as the speaker. Only their
    own current objective can advance, so no event is replayed on reentry.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Character who completed the conversation.
        game: Campaign state of the speaker.
        target: NPC identifier for the completed conversation.
    """
    objective = game.scene.get("shared_talk", {}).get(target)
    instance = game.data["instance"]
    if objective is None or instance is None or "party_id" not in instance or instance["status"] != "active":
        return
    position = game.scene["npcs"][target]
    for member in party_members(database, instance["party_id"]):
        peer_id = member["id"]
        if peer_id == character_id:
            continue
        peer = load(database, peer_id, game.now)
        peer_instance = peer.data["instance"]
        if (
            peer_instance is None
            or peer_instance["id"] != instance["id"]
            or peer_instance["status"] != "active"
            or not peer.data["health"]
            or distance(peer.data["position"], position) > NPC_REACH
            or not peer.is_current_goal(**objective)
        ):
            continue
        peer.data["quests"][objective["quest"]]["progress"][objective["goal"]] += 1
        save(database, peer_id, peer)


def require_trade_assets(game, amounts):
    """Check all offered quantities against the role's current unspent assets."""
    items, coins = amounts
    for item, count in items.items():
        inventory = game.data["items"].get(item, 0)
        require(inventory - game.is_equipped(item) >= count, "trade_item_unavailable")
    require(game.data["coins"] >= coins, "trade_coins_unavailable")


def change_trade_assets(game, amounts, direction):
    """Debit or credit one side's quantities in the caller's write transaction."""
    items, coins = amounts
    for item, count in items.items():
        game.change_item(item, direction * count)
    game.data["coins"] += direction * coins


def apply_trade(database, character_id, game, action, target):
    """Commit an offer decision and both asset changes in the caller's transaction.

    Args:
        database: SQLite connection holding the campaign write lock.
        character_id: Role making the decision.
        game: Acting role's campaign, saved by the caller.
        action: Validated trade action name.
        target: Offer terms or identifier of a stored offer.
    Returns:
        The offer with its resulting status.
    Raises:
        RuleError: The offer is unavailable or either role lacks the promised asset.
    """
    if action == "trade_offer":
        require_trade_assets(game, trade.asset_amounts(target[1]))
        return trade.open_offer(database, character_id, target, game.now)

    cancel = action == "trade_cancel"
    offer = trade.pending_offer(database, character_id, target, game.now, cancel=cancel)
    if cancel:
        return trade.close_offer(database, offer, "cancelled")

    sender_id = offer["sender_id"]
    sender = load(database, sender_id, game.now)
    give, receive = (trade.asset_amounts(offer[side]) for side in ("give", "receive"))
    require_trade_assets(sender, give)
    require_trade_assets(game, receive)
    change_trade_assets(sender, give, -1)
    change_trade_assets(game, receive, -1)
    change_trade_assets(sender, receive, 1)
    change_trade_assets(game, give, 1)
    save(database, sender_id, sender)
    return trade.close_offer(database, offer, "accepted")


def transfer_guild_supply(database, campaign, stock, *, deposit):
    """Move one configured supply between the guild and the selected role.

    Args:
        database: SQLite connection in the caller's write transaction.
        campaign: Current role's campaign, saved by the caller.
        stock: Authorized guild storage snapshot before the action.
        deposit: Whether to add a unit to the guild's supply.

    Returns:
        The stock snapshot with the new quantity.

    Raises:
        RuleError: The source does not contain a unit to move.
        IntegrityError: The storage write was skipped.
    """
    item = stock["item"]
    bag_quantity = campaign.data["items"].get(item, 0)
    if deposit:
        require(bag_quantity > 0, "guild_supply_unavailable")
    else:
        require(stock["quantity"] > 0, "guild_storage_empty")
    change = 1 if deposit else -1
    quantity = stock["quantity"] + change
    campaign.change_item(item, -change)
    guild.save_storage(database, stock["guild_id"], quantity)
    return stock | {"quantity": quantity}


def update_follow(database, character_id, game, action, target, online_roles):
    """Update an explicit follow selection or move one legal ground tile.

    Bind a selection to both memberships so rejoining cannot reactivate it.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Selected character sending the action.
        game: Current campaign for that character.
        action: Validated follow action.
        target: Target character ID when starting.
        online_roles: Selected roles with active HTTP sessions.

    Returns:
        The selected character ID, or None when following stops.

    Raises:
        RuleError: The target, location, or requested step is unavailable.
    """
    if action == "follow_stop":
        game.data.pop("party_follow", None)
        return None

    selection = game.data.get("party_follow")
    if action == "follow_step":
        require(selection is not None, "follow_not_started")
        target = selection["target_id"]

    require(target != character_id and target in online_roles, "follow_target_unavailable")
    membership = party_for(database, character_id)
    peer_membership = party_for(database, target)
    require(
        membership is not None and peer_membership is not None and membership["id"] == peer_membership["id"],
        "follow_target_unavailable",
    )
    current = {
        "target_id": target,
        "membership_id": membership["membership_id"],
        "target_membership_id": peer_membership["membership_id"],
    }
    require(action == "follow_start" or selection == current, "follow_target_unavailable")

    peer = load(database, target, game.now)
    require(
        game.data["scene"] == peer.data["scene"]
        and game.data["scene"] not in INSTANCES
        and all(
            role.data["instance"] is None
            and role.data.get("plot_visit_owner") is None
            and role.data["health"] > 0
            and not role.flying
            for role in (game, peer)
        ),
        "follow_location_unavailable",
    )

    if action == "follow_start":
        game.data["party_follow"] = current
    else:
        x, z = game.data["position"]
        peer_x, peer_z = peer.data["position"]
        if x != peer_x:
            game.apply("move", [x + (1 if peer_x > x else -1), 0, z], None)
        elif z != peer_z:
            game.apply("move", [x, 0, z + (1 if peer_z > z else -1)], None)
    return target


def heal_party_member(database, character_id, game, target):
    """Heal one admitted teammate in the same active shared instance.

    Save the teammate in the caller's transaction so the item, health, and
    action receipt are committed together.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Selected character who owns the healing item.
        game: Campaign state of the selected character.
        target: Teammate ID and healing item identifier.

    Raises:
        RuleError: The teammate, distance, or item does not meet the action rules.
        IntegrityError: The teammate's resulting state could not be saved.
    """
    target_id, item = target
    unavailable = "party_heal_target_unavailable"
    member, teammate = party_for(database, character_id), party_for(database, target_id)
    require(
        target_id != character_id and member is not None and teammate is not None and member["id"] == teammate["id"],
        unavailable,
    )
    peer = load(database, target_id, game.now)
    scope = rally_location(database, game)
    require(
        scope is not None
        and scope[1] is not None
        and scope == rally_location(database, peer)
        and all(
            role.data["instance"].get("party_id") == member["id"]
            and role.data["health"] > 0
            and role.data.get("plot_visit_owner") is None
            for role in (game, peer)
        ),
        unavailable,
    )
    require(distance(game.data["position"], peer.data["position"]) <= PARTY_HEAL_REACH, "party_heal_out_of_range")
    game.use_item(item, recipient=peer)
    save(database, target_id, peer)


def process(database, character_id, now, body, *, story_timing=None, locale="EN", online_roles=None):
    """Apply a campaign action or return its recorded response.

    Recheck current permission before returning a plot entry receipt, and
    accept the receipt only if it was recorded during that permission grant.
    The guest's saved version at the grant orders both events under the same
    write lock, even when they occur in the same clock tick.
    Replay a party admission only while the character still occupies that
    instance after reconciling its membership and deadline.
    A replay keeps the dialogue text recorded on the original action.
    A completed plot claim can be replayed after its optional rule is disabled.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Character sending the action.
        now: Current time used for campaign deadlines.
        body: Action fields, including the request identifier.
        story_timing: Optional author profile for the route-note response.
        locale: Locale used for new dialogue responses.
        online_roles: HTTP presence lookup when explicit party following is enabled.

    Returns:
        The action response and any changed Global backpack slots.

    Raises:
        RuleError: The request is invalid or conflicts with the character's state.
        IntegrityError: The resulting state or action receipt was not saved.
    """
    key, action, target, skill, expected_version = parse_command(body, party_follow=online_roles is not None)
    command = [action, target, skill]
    stock = None
    if action in guild.STORAGE_ACTIONS:
        require(target == GUILD_STORAGE_ITEM, "guild_storage_item_not_found", 404)
        stock = guild.storage_view(database, character_id, GUILD_STORAGE_ITEM)
        require(action == "guild_deposit" or stock["can_withdraw"], "guild_leader_required", 403)
        command.append(stock["guild_id"])
    if expected_version is not None:
        command.append(expected_version)
    command = json.dumps(command)
    if action == "plot_enter":
        owner = load(database, target, now)
        owner.plot_view(target, character_id)
    receipt = database.execute(
        """
        SELECT command, response FROM campaign_requests WHERE character_id = ? AND request_id = ?
    """,
        (character_id, key),
    ).fetchone()
    if receipt is not None:
        require(receipt["command"] == command, "request_id_reused")
        response = json.loads(receipt["response"])
        if action == "plot_enter":
            granted_at = owner.data.get("plot", {}).get("guest_state_at_grant", {}).get(str(character_id))
            require(
                granted_at is None or response["campaign"].get("state_version", 0) > granted_at, "stale_plot_access"
            )
    elif action == "plot_claim":
        require("requires" in CONTENT.get("plot", {}), "unknown_action", 400)
    elif action == "plot_remove":
        require(CONTENT.get("plot", {}).get("allow_remove") is True, "unknown_action", 400)
    elif action == "claim_trial_progress":
        require("trial_progress" in CONTENT, "unknown_action", 400)
    elif action == "story_respond":
        require(story_timing is not None, "unknown_action", 400)

    campaign = load(database, character_id, now, story_timing=story_timing)
    changed = campaign.expire_scheduled_quests()
    changed = campaign.reconcile_flight() or changed
    changed = campaign.reconcile_companion() or changed
    changed = shared_instance.synchronize(database, character_id, campaign) or changed
    changed = campaign.respawn_due_monsters() or changed
    expired = campaign.expire()
    if receipt is not None:
        if action == "party_travel" and response["event"] == "party_travel":
            current = campaign.data["instance"]
            require(
                current is not None and current["id"] == response["campaign"]["instance"]["id"],
                "stale_party_instance_entry",
            )
        if changed or expired:
            save(database, character_id, campaign)
        return response, {}
    trade_result = None
    practice_pet = None
    bag_slots = {}
    if expired and action not in {"trade_cancel", "follow_stop"}:
        event = "instance_timeout"
    else:
        training_hall_id = None
        current_version = campaign.state_version + int(changed)
        require(expected_version is None or expected_version == current_version, "stale_world_state")
        if action in PLOT_EDIT_ACTIONS:
            require(campaign.plot_unlocked, "plot_locked")
        if action == "plot_guest":
            guest_id, allowed = target
            require(guest_id != character_id, "plot_guest_is_owner")
            require(
                database.execute("SELECT 1 FROM characters WHERE id = ?", (guest_id,)).fetchone() is not None,
                "character_not_found",
                404,
            )
            plot = campaign.data.setdefault("plot", {})
            if allowed and guest_id not in plot.get("guests", ()):
                guest = load(database, guest_id, now)
                plot.setdefault("guest_state_at_grant", {})[str(guest_id)] = guest.state_version
        elif action == "guild_train":
            current_guild = guild.membership(database, character_id)
            require(current_guild is not None, "guild_membership_required", 403)
            training_hall_id = current_guild["id"]
        if action == "party_travel":
            shared_instance.enter(database, character_id, campaign, target)
        elif action == "pick_party_loot":
            shared_instance.pick_loot(database, campaign, target)
        elif action == "heal_party_member":
            heal_party_member(database, character_id, campaign, target)
        elif (
            action == "learn_companion_skill"
            and isinstance(target, str)
            and target in CONTENT.get("practice_pet_skill_books", {})
        ):
            practice_pet, bag_slots = learn_practice_pet_skill(database, character_id, target)
        elif action in trade.ACTIONS:
            trade_result = apply_trade(database, character_id, campaign, action, target)
        elif action in FOLLOW_ACTIONS:
            follow_target = update_follow(database, character_id, campaign, action, target, online_roles())
        elif stock is not None:
            stock = transfer_guild_supply(database, campaign, stock, deposit=action == "guild_deposit")
        else:
            monster = campaign.apply(action, target, skill, training_hall_id=training_hall_id)
            if monster is not None:
                shared_instance.publish_combat(database, campaign, monster)
            elif action == "talk":
                share_talk(database, character_id, campaign, target)
            elif action == "plot_guest" and not target[1]:
                guest_id = target[0]
                guest = load(database, guest_id, now)
                if guest.data.get("plot_visit_owner") == character_id:
                    guest.plot_leave()
                    save(database, guest_id, guest)
        event = action
    save(database, character_id, campaign)
    campaign.party_loot = shared_instance.loot_view(database, campaign)
    response = {"event": event, "campaign": campaign.view(locale=locale)}
    if practice_pet is not None:
        response["practice_pet"] = practice_pet
    if event in FOLLOW_ACTIONS:
        response["follow_target"] = follow_target
    if event == "claim_daily_reward":
        response["daily_reward"] = campaign.daily_reward_status()
    if trade_result is not None:
        response["trade"] = trade_result
    if stock is not None and event == action:
        response["guild_storage"] = stock
    recorded = database.execute(
        """
        INSERT INTO campaign_requests (character_id, request_id, command, response) VALUES (?, ?, ?, ?)
    """,
        (character_id, key, command, json.dumps(response)),
    )
    if recorded.rowcount != 1:
        raise IntegrityError("Could not save campaign action receipt")
    return response, bag_slots


def _owns_public_parcel(database, account_id, parcel_id):
    """Return whether the parcel is assigned to the authenticated player.

    Args:
        database: Connection to the campaign state database.
        account_id: Stable identity of the authenticated player.
        parcel_id: Configured public parcel identifier.

    Returns:
        True when the player's claim exists.
    """
    return (
        database.execute(
            """
        SELECT 1 FROM campaign_public_parcel_claims WHERE parcel_id = ? AND account_id = ?
    """,
            (parcel_id, account_id),
        ).fetchone()
        is not None
    )


def claim_public_parcel(database, account_id, parcel_id):
    """Assign a configured parcel to the first player who claims it.

    A player can hold one public parcel across all characters. The database
    constraints enforce that limit and exclusive ownership in the same write.
    A repeat claim by the owner succeeds without changing the assignment.

    Args:
        database: Connection holding the campaign write transaction.
        account_id: Stable identity of the authenticated player.
        parcel_id: Requested public parcel identifier.

    Returns:
        The claimed parcel identifier in the response object.

    Raises:
        RuleError: The parcel is unavailable or the player already has a claim.
    """
    require(parcel_id in CONTENT.get("public_parcels", ()), "public_parcel_not_found", 404)
    database.execute(
        """
        INSERT INTO campaign_public_parcel_claims (parcel_id, account_id) VALUES (?, ?)
        ON CONFLICT DO NOTHING
    """,
        (parcel_id, account_id),
    )
    require(_owns_public_parcel(database, account_id, parcel_id), "public_parcel_unavailable")
    return {"parcel_id": parcel_id}


def enter_public_parcel(database, account_id, parcel_id):
    """Return a configured public parcel only to its current owner.

    Args:
        database: Connection to the campaign state database.
        account_id: Stable identity of the authenticated player.
        parcel_id: Requested public parcel identifier.

    Returns:
        The parcel identifier in the response object.

    Raises:
        RuleError: The parcel is unavailable to this player.
    """
    require(
        parcel_id in CONTENT.get("public_parcels", ()) and _owns_public_parcel(database, account_id, parcel_id),
        "public_parcel_not_found",
        404,
    )
    return {"parcel_id": parcel_id}
