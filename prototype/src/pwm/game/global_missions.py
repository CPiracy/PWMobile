"""Authored mission profiles for the local Global game server."""

from collections import Counter
from dataclasses import dataclass, field, replace
from math import dist
from time import time

from pwm.config.mission_access import MissionAccess
from pwm.config.mission_trade_cycle import TradePrerequisite
from pwm.config.profile_fields import ItemAmount, Window
from pwm.config.quests import (
    ActivityMatch,
    CaptureGroup,
    CharacterObjective,
    ChoiceBranches,
    CommissionEncounter,
    DefeatGroup,
    DefeatGroups,
    DungeonQuota,
    DungeonThresholds,
    Fireworks,
    GuildCircle,
    HomeObjective,
    ItemOperationTarget,
    LifeSkillRank,
    MentorResult,
    SwornExpedition,
)
from pwm.db import airbus as airbus_store
from pwm.db import mission_periods
from pwm.db import missions as mission_store
from pwm.db import refinement as refinement_store
from pwm.db.errors import IntegrityError
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.db.missions import MISSION_SCHEMA as MISSION_SCHEMA
from pwm.db.missions import current_copy_event as current_copy_event
from pwm.db.missions import initialize_missions as initialize_missions
from pwm.db.missions import mission_stage as mission_stage
from pwm.db.missions import mission_timers as mission_timers
from pwm.db.roles import mission_access_role
from pwm.game.global_craft import FISHING, HERB_GATHERING
from pwm.game.global_equipment import EQUIPMENT_PACK
from pwm.game.global_inventory import BACKPACK, load_bag, positive_item_integer
from pwm.game.global_item_combine import CombineRecipe, parse_combine_recipe
from pwm.game.global_mission_trials import Encounter
from pwm.game.global_shop import MAX_BALANCE
from pwm.game.global_world_time import next_world_reset, world_day
from pwm.game.navigation import wire_height
from pwm.game.trail_trials import Trail, parse_trail
from pwm.protocol.catalog import command_type
from pwm.protocol.messages import message_type, varint_request

Mission = message_type("Mission")
MissionSyncList = message_type("MissionSyncList")
MissionTargetState = message_type("MissionTargetState")
MissionParam = message_type("MissionParam")

MISSION_ACCEPT = 11257
MISSION_ACCEPT_RESULT = 10482
MISSION_STATE = 11827
MISSION_STATE_REQUEST = 12040
COMMON_COMMAND = 11576
CHOICE_BUTTONS = {18: 0, 19: 1}
SINGLE_INTERACT = 12498
MISSION_SPECIAL_OPERATE = 11385
MISSION_COMMIT = 12895
MISSION_OPERATE_NPC = 10254
MISSION_COMMIT_RESULT = 12550
MISSION_ABANDON = 12918
MISSION_ABANDON_RESULT = 11347
MISSION_LIST = 11306
MISSION_PARAM = 11525
MISSION_REQUESTS = {
    MISSION_ACCEPT: message_type("AcceptMission"),
    MISSION_COMMIT: message_type("CommitMission"),
    MISSION_ABANDON: message_type("MissionAbandon"),
    MISSION_SPECIAL_OPERATE: message_type("MissionSpecialOperate"),
}
COPY_SCENE_EVENTS = {
    "story": (11566, 12974),
    "cutscene": (11841, 11370),
    "trigger": (11637, None),
}
COPY_SCENE_EVENT_REQUESTS = frozenset(request for request, _ in COPY_SCENE_EVENTS.values())
WAIT_ENTER_COPY_SCENE = 3
DONE_FLAG_WORDS = 256
MAX_MISSION_ID = 32 * DONE_FLAG_WORDS - 1
MIN_ABANDONABLE_MISSION_ID = 10
MAX_EXPERIENCE = 2**63 - 1


@dataclass(frozen=True)
class MissionArea:
    position: tuple[float, float, float]
    radius: float

    def contains(self, point, *, inclusive=True):
        distance = dist(self.position, point)
        return distance <= self.radius if inclusive else distance < self.radius

    def same_column(self, point):
        """Compare horizontal coordinates at the precision of the transmitted actor.

        Args:
            point: Candidate actor position in world units.

        Returns:
            Whether both horizontal coordinates encode identically. The caller
            must still check the actor identity, vertical distance and terrain.
        """
        return all(wire_height(point[axis]) == wire_height(self.position[axis]) for axis in (0, 2))

    def blocks_move(self, start, end):
        """Check whether a step enters or crosses the closed passage.

        A role already inside the blocked area can walk out when the passage closes.

        Args:
            start: Current world position.
            end: Proposed world position.

        Returns:
            Whether the step should be rejected.
        """
        if self.contains(end):
            return True
        if self.contains(start):
            return False
        step = tuple(destination - origin for origin, destination in zip(start, end))
        length_squared = sum(delta**2 for delta in step)
        if not length_squared:
            return False
        projection = sum((center - origin) * delta for center, origin, delta in zip(self.position, start, step))
        fraction = max(0, min(1, projection / length_squared))
        closest = tuple(origin + fraction * delta for origin, delta in zip(start, step))
        return self.contains(closest)


def parse_area(position, radius):
    if (
        not isinstance(position, list)
        or len(position) != 3
        or not all(type(value) in (int, float) and -1e7 <= value <= 1e7 for value in position)
    ):
        raise ValueError("Invalid mission position")
    if type(radius) not in (int, float) or not 0 < radius <= 1e7:
        raise ValueError("Invalid mission radius")
    return MissionArea(tuple(position), radius)


def mission_is_turned_in(database, role_id, mission_id):
    return mission_stage(database, role_id, mission_id) == TURNED_IN


def requested_mission_id(payload, message=MISSION_ACCEPT):
    """Read one positive mission ID without dropping extra fields or duplicate IDs."""
    request = varint_request(MISSION_REQUESTS[message], payload)
    if request is not None and positive_item_integer(request.mission_id):
        return request.mission_id
    return None


def interaction_mission_id(payload):
    request = varint_request(MissionTargetState, payload)
    if (
        request is not None
        and 1 <= request.mission_id <= MAX_MISSION_ID
        and request.HasField("target_index")
        and request.target_index == 0
        and request.state == COMPLETED
    ):
        return request.mission_id
    return None


def area_interaction(payload, *, target_count=3):
    """Decode an explicit start or completion of one client-area target.

    Args:
        payload: Original mission state request.
        target_count: Number of positional targets or allowed answer indexes.

    Returns:
        Client mission ID, explicit target index and state, or None for malformed requests.
    """
    request = varint_request(MissionTargetState, payload)
    if (
        request is not None
        and 1 <= request.mission_id <= MAX_MISSION_ID
        and request.HasField("target_index")
        and 0 <= request.target_index < target_count
        and request.state in (ACCEPTED, COMPLETED)
    ):
        return request.mission_id, request.target_index, request.state
    return None


def pickup_interaction(payload):
    """Read an explicit local pickup start or completion for one target.

    Args:
        payload: Original mission state request.

    Returns:
        Pickup mission ID, target index and state, or None for malformed data.
    """
    request = varint_request(MissionTargetState, payload)
    if (
        request is not None
        and 1 <= request.mission_id <= MAX_MISSION_ID
        and request.HasField("target_index")
        and 0 <= request.target_index < 3
        and request.state in (ACCEPTED, COMPLETED)
    ):
        return request.mission_id, request.target_index, request.state
    return None


def choice_interaction(payload):
    """Decode a local explicit two-way branch selection from a target state request."""
    request = pickup_interaction(payload)
    if request is not None and request[1] in (0, 1) and request[2] == COMPLETED:
        return request[0], request[1]
    return None


def mission_entry(mission_id, state, loot_count=0):
    """Encode an active mission with one tracked objective.

    Args:
        mission_id: Mission shown in the character's log.
        state: Current state of the tracked objective.
        loot_count: Current number of confirmed objective items.

    Returns:
        A native mission list entry.
    """
    entry = Mission(mission_id=mission_id, target_count=1)
    entry.targets.add(state=state, parameters=[loot_count, 0, 0, 0, 0])
    for _ in range(2):
        entry.targets.add(state=0, parameters=[0] * 5)
    return entry


def mission_target_state(mission_id, state, *, target_index=0):
    """Encode the state of a single mission target."""
    return MissionTargetState(mission_id=mission_id, target_index=target_index, state=state).SerializeToString()


def mission_parameter(mission_id, value, *, target_index=0):
    """Encode a target's progress or remaining seconds."""
    return MissionParam(
        mission_id=mission_id, target_index=target_index, parameter_index=0, value=value
    ).SerializeToString()


@dataclass(frozen=True)
class MissionNpc:
    data_id: int | None
    scene_class: int
    area: MissionArea


def parse_mission_npc(config, scene_class, *, allow_area=False):
    optional = {"scene_class", "data_id"} if allow_area else {"scene_class"}
    required = {"position", "radius"} if allow_area else {"data_id", "position", "radius"}
    if not isinstance(config, dict) or config.keys() - optional != required:
        raise ValueError("A mission NPC requires data_id, position and radius")
    npc_scene = config.get("scene_class", scene_class)
    data_id = config.get("data_id")
    if ("data_id" in config and not positive_item_integer(data_id)) or not positive_item_integer(npc_scene):
        raise ValueError("Invalid mission NPC data ID or scene class")
    return MissionNpc(data_id, npc_scene, parse_area(config["position"], config["radius"]))


@dataclass(frozen=True)
class PickupObject:
    """One local mission object and its timed contact."""

    object_id: int
    area: MissionArea
    seconds: float
    local_action_id: int | None = None
    actor_data_id: int | None = None


@dataclass(frozen=True)
class PickupTarget:
    """Number of distinct objects required for one target index."""

    count: int
    objects: tuple[PickupObject, ...]


@dataclass(frozen=True)
class PickupAttempt:
    """A session-bound timed interaction with one mounted pickup object."""

    role_id: int
    pickup_mission_id: int
    target_index: int
    scene_instance: int
    object_id: int
    position: tuple[float, float, float]
    started_at: float


@dataclass(frozen=True)
class PickupPrerequisite:
    """A local collection step required before the visible server mission proceeds."""

    pickup_mission_id: int
    scene_class: int
    targets: tuple[PickupTarget, ...]
    grant_item: ItemAmount | None = field(default=None, hash=False)
    consume_item: ItemAmount | None = field(default=None, hash=False)
    accept_on_completion: bool = False
    confirm_after_contact: bool = False

    def definition(self, target_index, obj):
        """Return the identity of the collection that a receipt must attest to.

        Args:
            target_index: Required objective index.
            obj: Authored object and interaction area.

        Returns:
            Stable identity for this target and current object definition.
        """
        identity = (
            self.scene_class,
            target_index,
            tuple(map(float, obj.area.position)),
            float(obj.area.radius),
            float(obj.seconds),
        )
        if obj.local_action_id is not None:
            identity += (obj.local_action_id,)
        if self.confirm_after_contact:
            identity += ("contact-confirmation",)
        if self.grant_item is not None:
            identity += ("grant", self.grant_item.item_id, self.grant_item.quantity)
        if self.consume_item is not None:
            identity += ("consume", self.consume_item.item_id, self.consume_item.quantity, self.accept_on_completion)
        if obj.actor_data_id is not None:
            identity += ("capture", obj.actor_data_id)
        return repr(identity)

    def collected(self, database, role_id):
        """Find distinct object receipts matching the currently configured step.

        Args:
            database: Transaction containing current mission progress.
            role_id: Character whose pickup evidence is checked.

        Returns:
            Object IDs already collected from their current definitions.
        """
        receipts = mission_store.pickup_receipts(database, role_id, self.pickup_mission_id)
        return {
            obj.object_id
            for index, target in enumerate(self.targets)
            for obj in target.objects
            if receipts.get(obj.object_id) == self.definition(index, obj)
        }

    def met(self, database, role_id):
        """Check whether the required distinct count is met for every target.

        Args:
            database: Transaction containing completed pickup receipts.
            role_id: Character attempting the owning mission.

        Returns:
            Whether the entire local pickup step is satisfied.
        """
        collected = self.collected(database, role_id)
        return all(sum(obj.object_id in collected for obj in target.objects) >= target.count for target in self.targets)


def parse_pickup_prerequisite(config):
    """Validate a local collection step with one to three distinct-object targets.

    Args:
        config: Authored pickup mission, scene and target definitions.

    Returns:
        Ordered collection targets with checked object identities and interaction areas.

    Raises:
        ValueError: A step, target, contact or timed object definition is invalid.
    """
    if not isinstance(config, dict) or config.keys() - {
        "grant_item",
        "consume_item",
        "accept_on_completion",
        "confirm_after_contact",
    } != {
        "pickup_mission_id",
        "scene_class",
        "targets",
    }:
        raise ValueError("A pickup prerequisite requires a mission, scene and targets")
    mission_id, scene_class, targets = config["pickup_mission_id"], config["scene_class"], config["targets"]
    if (
        type(mission_id) is not int
        or not 1 <= mission_id <= MAX_MISSION_ID
        or not positive_item_integer(scene_class)
        or not isinstance(targets, list)
        or not 1 <= len(targets) <= 3
    ):
        raise ValueError("Invalid pickup mission, scene or target count")
    result, known_objects = [], set()
    for target in targets:
        if not isinstance(target, dict) or target.keys() != {"count", "objects"}:
            raise ValueError("A pickup target requires count and objects")
        count, entries = target["count"], target["objects"]
        if not isinstance(entries, list) or type(count) is not int or not 1 <= count <= len(entries):
            raise ValueError("A pickup target requires enough distinct objects")
        objects = []
        for entry in entries:
            if not isinstance(entry, dict) or entry.keys() - {"local_action_id"} != {
                "object_id",
                "position",
                "radius",
                "seconds",
            }:
                raise ValueError("A pickup object requires identity, area and time")
            object_id, seconds = entry["object_id"], entry["seconds"]
            action_id = entry.get("local_action_id")
            if (
                not positive_item_integer(object_id)
                or object_id in known_objects
                or type(seconds) not in (int, float)
                or not 0 < seconds < 2**31
                or ("local_action_id" in entry and (type(action_id) is not int or action_id != 20 or seconds != 2))
            ):
                raise ValueError("Invalid or repeated pickup object")
            known_objects.add(object_id)
            area = parse_area(entry["position"], entry["radius"])
            objects.append(PickupObject(object_id, area, seconds, action_id))
        result.append(PickupTarget(count, tuple(objects)))
    mutations = {key: ItemAmount.model_validate(config[key]) for key in ("grant_item", "consume_item") if key in config}
    if len(mutations) > 1:
        raise ValueError("A pickup step can grant or consume one item type on completion")
    accept = config.get("accept_on_completion", False)
    if type(accept) is not bool or accept and "consume_item" not in mutations:
        raise ValueError("Automatic pickup follow-up requires consuming an item")
    contact = config.get("confirm_after_contact", False)
    if type(contact) is not bool or contact and any(len(target.objects) != 1 for target in result):
        raise ValueError("Completion-only pickup requires one unambiguous object in each target")
    return PickupPrerequisite(
        mission_id, scene_class, tuple(result), accept_on_completion=accept, confirm_after_contact=contact, **mutations
    )


def actor_capture_step(config, mission_id, scene_class):
    """Build the timed pickup receipts for each exact configured actor."""
    capture = CaptureGroup.model_validate(config)
    objects = tuple(
        PickupObject(
            actor.server_id,
            parse_area(list(actor.position), capture.radius),
            capture.seconds,
            actor_data_id=actor.data_id,
        )
        for actor in capture.actors
    )
    return PickupPrerequisite(mission_id, scene_class, (PickupTarget(capture.count, objects),))


@dataclass(frozen=True)
class AreaTarget(MissionArea):
    """One client area and its required stationary interaction time."""

    seconds: float = 0


@dataclass(frozen=True)
class AreaAttempt:
    """A session-bound timed action in one indexed area."""

    role_id: int
    area_mission_id: int
    target_index: int
    scene_instance: int
    position: tuple[float, float, float]
    definition: str
    started_at: float


@dataclass(frozen=True)
class AreaPrerequisite:
    """Require separate actions inside nonoverlapping zones of a client quest."""

    area_mission_id: int
    scene_class: int
    areas: tuple[AreaTarget, ...]
    ordered: bool = False

    def definition(self, parent_id, owner_id):
        """Identify the current parent, owner, scene and complete ordered area set.

        Include every positive duration while preserving existing zero-time receipts.

        Args:
            parent_id: Required turned-in server mission.
            owner_id: Server mission gated by the client step.

        Returns:
            Stable identity for every receipt in the current definition.
        """
        points = tuple(
            (tuple(map(float, area.position)), float(area.radius)) + ((float(area.seconds),) if area.seconds else ())
            for area in self.areas
        )
        identity = (parent_id, owner_id, self.scene_class, points)
        return repr((*identity, "ordered") if self.ordered else identity)


def parse_area_prerequisite(config):
    """Validate one to three distinct client-area targets and their optional durations.

    Args:
        config: Authored client step, public scene and ordered areas.

    Returns:
        Checked area prerequisite with the original target indices.

    Raises:
        ValueError: A local step or target is malformed or ambiguous.
    """
    if not isinstance(config, dict) or config.keys() - {"ordered"} != {"area_mission_id", "scene_class", "areas"}:
        raise ValueError("An area prerequisite requires a mission, scene and areas")
    mission_id, scene_class, areas = config["area_mission_id"], config["scene_class"], config["areas"]
    ordered = config.get("ordered", False)
    if (
        type(ordered) is not bool
        or type(mission_id) is not int
        or not 1 <= mission_id <= MAX_MISSION_ID
        or not positive_item_integer(scene_class)
        or not isinstance(areas, list)
        or not 1 <= len(areas) <= 3
    ):
        raise ValueError("Invalid area prerequisite mission, scene or target count")
    return AreaPrerequisite(mission_id, scene_class, parse_area_targets(areas), ordered)


def parse_area_targets(areas):
    """Parse distinct grounded targets and optional durations in their authored order."""
    result = []
    for entry in areas:
        if not isinstance(entry, dict) or entry.keys() - {"seconds"} != {"position", "radius"}:
            raise ValueError("An area requires a position and radius")
        seconds = entry.get("seconds", 0)
        if type(seconds) not in (int, float) or not 0 <= seconds < 2**31:
            raise ValueError("Invalid area duration")
        area = parse_area(entry["position"], entry["radius"])
        if any(dist(area.position, prior.position) <= area.radius + prior.radius for prior in result):
            raise ValueError("Area prerequisite targets must not overlap")
        result.append(AreaTarget(area.position, area.radius, seconds))
    return tuple(result)


@dataclass(frozen=True)
class MissionLoot:
    npc_data_id: int
    count: int
    per_defeat: int
    personal_targets: bool = False
    auto_report: bool = False
    additional_npc_data_ids: tuple[int, ...] = ()
    airborne: bool = False

    @property
    def target_kinds(self):
        """Return the NPC kinds that contribute to this defeat objective."""
        return (self.npc_data_id, *self.additional_npc_data_ids)


@dataclass(frozen=True)
class MissionCopyEvent:
    request: tuple[int, bytes]
    start: tuple[int, bytes] | None
    npc_ids: tuple[int, ...]
    closed_passage: MissionArea | None = None
    interaction: MissionArea | None = None
    recipe: CombineRecipe | None = None
    consume_item: ItemAmount | None = field(default=None, hash=False)
    wardrobe: tuple[tuple[int, int], ...] = ()

    @property
    def seconds(self):
        """Return the stationary action interval for a timed copy interaction."""
        return self.interaction.seconds if isinstance(self.interaction, AreaTarget) else 0


@dataclass(frozen=True)
class MissionCopyMount:
    mount_id: int
    fashion_id: int
    impact_id: int
    buff_id: int
    notice_event: int
    fashion_lifetime_seconds: int
    position: tuple[float, float, float]
    facing: float


@dataclass(frozen=True)
class MissionCopyScene:
    scene_class: int
    min_level: int
    profession: int | None
    excluded_missions: tuple[int, ...]
    defeat_targets: tuple[int, ...] = ()
    events: tuple[MissionCopyEvent, ...] = ()
    return_position: tuple[float, float, float] | None = None
    transient_mount: MissionCopyMount | None = None
    announce_first_event_on_assignment: bool = False
    block_while_counter_buff_active: bool = False
    victory_exit_seconds: int | None = None
    time_limit_seconds: int | None = None
    encounter: Encounter | None = None
    enter_on_accept: bool = True
    enroll_on_solo_admission: bool = False
    entry_area: MissionArea | None = None
    professions: tuple[int, ...] = ()
    target_groups: tuple[tuple[int, ...], ...] = ()
    auto_report_events: bool = False

    @property
    def production(self):
        """Return the recipe of the one-event personal crafting copy, when configured."""
        return self.events[0].recipe if len(self.events) == 1 and not self.defeat_targets else None

    @property
    def allowed_professions(self):
        """Return the single or grouped profession restriction."""
        return self.professions or (self.profession,)

    def admits(self, database, role):
        """Check eligibility for this mission instance.

        Args:
            database: Connection holding the character's mission stages.
            role: Character with an ID, level and profession.

        Returns:
            True if the level and profession qualify and no excluded mission has started.
        """
        return (
            role["level"] >= self.min_level
            and role["profession"] in self.allowed_professions
            and not any(
                mission_stage(database, role["id"], mission_id) is not None for mission_id in self.excluded_missions
            )
        )

    def visible_npc_ids(self, phase):
        """Return the actors in the saved event or the following battle."""
        if phase < len(self.events):
            return self.events[phase].npc_ids
        return self.defeat_targets if phase == len(self.events) else ()


@dataclass(frozen=True)
class MissionClientAccept:
    logic_id: int
    min_level: int
    profession: int | None
    professions: tuple[int, ...] = ()
    target_groups: tuple[tuple[int, ...], ...] = ()

    @property
    def allowed_professions(self):
        """Return the single or grouped profession restriction."""
        return self.professions or (self.profession,)

    def admits(self, role):
        """Check eligibility for a client-initiated mission.

        Args:
            role: Character whose level and profession determine admission.

        Returns:
            True if both admission conditions hold.
        """
        return role["level"] >= self.min_level and role["profession"] in self.allowed_professions


@dataclass(frozen=True)
class MissionMountRide:
    """A training mount earned from the predecessor and used in this scene."""

    item_id: int
    mount_id: int


@dataclass(frozen=True)
class MissionRefinementPrerequisite:
    """Require a successful later improvement of the exact issued weapon."""

    client_mission_id: int
    grant_mission_id: int
    level: int

    def met(self, database, role_id, lesson_id):
        """Check awarded item identity, saved proof, and its current owned rank.

        Args:
            database: Character transaction.
            role_id: Item owner.
            lesson_id: Prior server refinement lesson.

        Returns:
            Whether the non-paying client objective was earned and remains valid.
        """
        proof = mission_store.refinement_proof(database, role_id, self.grant_mission_id, lesson_id)
        if proof is None or proof[1] < self.level:
            return False
        item = refinement_store.owned_item(database, role_id, proof[0], BACKPACK, EQUIPMENT_PACK)
        return item is not None and tuple(item)[3:5] == (1, 1) and (item[5] or 0) >= self.level


@dataclass(frozen=True)
class MissionRefineGear:
    """Eligible equipment alternatives and the required new refinement rank."""

    item_ids: tuple[int, ...]
    level: int
    grant_mission_id: int | None = None
    require_inputs: bool = False
    equipped_slots: tuple[int, ...] = ()


@dataclass(frozen=True)
class MovementCheckpoint:
    """One verified landing or airborne arrival in a private movement route."""

    mode: str
    landing: MissionArea
    departure: MissionArea | None = None


def parse_movement_checkpoint(config):
    """Read an indexed course target with a ground departure only for jumps.

    Args:
        config: Authored mode, position, radius and optional ground departure.

    Returns:
        The validated target and departure geometry.

    Raises:
        ValueError: A movement mode or area is incompatible.
    """
    if not isinstance(config, dict):
        raise ValueError("A movement checkpoint requires an area and mode")
    mode = config.get("mode")
    required = {"mode", "position", "radius"}
    if mode not in ("jump", "fly") or config.keys() != (required | {"departure"} if mode == "jump" else required):
        raise ValueError("A movement checkpoint requires an airborne target or a jump with a departure area")
    landing = parse_area(config["position"], config["radius"])
    if mode == "fly":
        return MovementCheckpoint(mode, landing)
    departure = config["departure"]
    if not isinstance(departure, dict) or departure.keys() != {"position", "radius"}:
        raise ValueError("A jump requires a departure position and radius")
    departure = parse_area(departure["position"], departure["radius"])
    if dist(departure.position, landing.position) <= departure.radius + landing.radius:
        raise ValueError("A jump departure must be outside its landing area")
    return MovementCheckpoint(mode, landing, departure)


@dataclass(frozen=True)
class LegacyAdmission:
    """Previous admission and optional recipient for already accepted reports."""

    prerequisite_id: int
    turn_in_npc: MissionNpc | None = None


@dataclass(frozen=True)
class MissionProfile:
    scene_class: int
    mission_id: int
    npc: MissionNpc | None
    turn_in_npc: MissionNpc | None
    action: MissionArea | None
    experience: int
    prerequisite_id: int | None
    items: tuple[tuple[int, int], ...] = ()
    entry_items: tuple[tuple[int, int], ...] = ()
    entry_cost: tuple[tuple[int, int], ...] = ()
    requires_interaction: bool = False
    gestures: tuple[int, ...] = ()
    interaction_seconds: float | None = None
    quiz_answer: int | None = None
    world_chat: bool = False
    silver: int = 0
    skill_soul: int = 0
    loot: MissionLoot | None = None
    defeat_groups: tuple[DefeatGroup, ...] = ()
    dungeon_thresholds: tuple[DungeonQuota, ...] = ()
    copy_scene: MissionCopyScene | None = None
    complete_on_accept: bool = False
    auto_accept_next: int | None = None
    start_professions: tuple[int, ...] = ()
    countdown_seconds: int | None = None
    timer_item: int | None = None
    title_id: int | None = None
    client_accept: MissionClientAccept | None = None
    can_abandon: bool = False
    repeat_daily: bool = False
    paired_mission_id: int | None = None
    offer_window: Window | None = None
    unlock_function: int | None = None
    unlock_function_min_level: int = 1
    turn_in_on_interaction: bool = False
    enter_scene_on_turn_in: int | None = None
    arrival_dialogue: bool = False
    interaction_contact_timer: bool = False
    prerequisite_any_of: tuple[int, ...] = ()
    legacy_predecessor_id: int | None = None
    excluded_missions: tuple[int, ...] = ()
    allow_npc_talk: bool = False
    move_recipient: bool = False
    speak: bool = False
    arrival_scene: int | None = None
    mount_ride: MissionMountRide | None = None
    visit_before_speech: MissionArea | None = None
    turn_in_on_move: bool = False
    accept_in_arrival: bool = False
    arrival_route: int | None = None
    exclusive_arrival: int | None = None
    revisit_arrival: bool = False
    turn_in_on_public_move: bool = False
    turn_in_on_survey: bool = False
    airborne_survey: bool = False
    auto_report_capture: bool = False
    reach_level: int | None = None
    ready_for_ascension: int | None = None
    reach_cultivation: int | None = None
    cultivation_trial_id: int | None = None
    pay_silver: int | None = None
    item_operation: ItemOperationTarget | None = None
    home_objective: HomeObjective | None = None
    character_objective: CharacterObjective | None = None
    turn_in_on_defeat: bool = False
    arrival_report: bool = False
    transfer_profession: int | None = None
    public_transfer: bool = False
    pickup_prerequisite: PickupPrerequisite | None = None
    pickup_chain: tuple[PickupPrerequisite, ...] = ()
    legacy_admission: LegacyAdmission | None = None
    area_prerequisite: AreaPrerequisite | None = None
    choice: tuple[int, int] | None = None
    choice_prerequisite: int | None = None
    choice_alternative: bool = False
    merge_choices: bool = False
    choice_deltas: tuple[tuple[int, ...], tuple[int, ...]] = ((), ())
    choice_notices: tuple[int, int] = (0, 0)
    refine_gear: MissionRefineGear | None = None
    increase_rating: int | None = None
    refinement_prerequisite: MissionRefinementPrerequisite | None = None
    profession_items: dict[str, int] = field(default_factory=dict, hash=False)
    read_message: bool = False
    recover_reading_after_turn_in: bool = False
    deliver_on_arrival: bool = False
    observe_sequence: tuple[AreaTarget, ...] = ()
    personal_level_report: bool = False
    access: MissionAccess | None = None
    public_walk_scene: int | None = None
    arrival_entry: MissionArea | None = None
    arrival_return_area: MissionArea | None = None
    turn_in_on_return: bool = False
    temporary_report: bool = False
    report_at_temporary_contact: int | None = None
    wait_for_world_reset: bool = False
    trade_prerequisite: TradePrerequisite | None = None
    airbus_prerequisite: int | None = None
    guild_commission: CommissionEncounter | None = None
    sworn_expedition: SwornExpedition | None = None
    activity_match: ActivityMatch | None = None
    movement_checkpoint: MovementCheckpoint | None = None
    guild_circle: GuildCircle | None = None
    life_skill_rank: LifeSkillRank | None = None
    mentor_result: MentorResult | None = None
    fireworks: Fireworks | None = None
    trail: Trail | None = None
    area_in_arrival: bool = False
    auto_report_stations: bool = False

    @property
    def area_after_entry(self):
        """Check whether a trial's client area opens only after its own copy entry."""
        return self.area_in_arrival and self.arrival_scene is not None

    @property
    def arrival_station_activity(self):
        """Identify a private sequence whose native request names the mission itself."""
        return (
            self.area_after_entry
            and self.area_prerequisite is not None
            and self.area_prerequisite.area_mission_id == self.mission_id
        )

    @property
    def manual_arrival_report(self):
        """Whether the private objective leaves a separate public hand-in."""
        return (self.arrival_station_activity and not self.auto_report_stations) or (
            self.trail is not None and self.trail.manual_report
        )

    @property
    def trail_scene(self):
        """Return the scene that owns this movement trial, if any."""
        return (self.arrival_scene or self.public_walk_scene or self.scene_class) if self.trail is not None else None

    @property
    def arrival_contact(self):
        """Return the configured source area for admission to a private arrival.

        Returns:
            Explicit entrance area or the acceptance contact for an NPC route.
        """
        return self.arrival_entry if self.npc is None else self.npc.area

    @property
    def transfers_on_accept(self):
        """Return whether accepting at the source saves an inter-map delivery."""
        return self.transfer_profession is not None or self.public_transfer

    @property
    def arrival_continuation(self):
        """Return whether this objective resumes in its private arrival scene."""
        return self.arrival_scene is None and (
            self.arrival_route is not None or self.turn_in_on_move or self.turn_in_on_defeat or self.arrival_report
        )

    @property
    def arrival_report_on_accept(self):
        """Allow the configured private contact to take an acceptance-only report."""
        return (
            self.complete_on_accept
            and self.arrival_route is not None
            and self.turn_in_npc is not None
            and self.turn_in_npc.scene_class == self.scene_class
        )

    @property
    def reports_after_arrival(self):
        """Keep a private objective pending until the local or public recipient accepts its report."""
        return (
            self.arrival_report_on_accept or self.arrival_report or (self.private_hunt and not self.turn_in_on_defeat)
        )

    @property
    def private_walk_scene(self):
        """Return the private scene where checked walking pays this objective."""
        return (self.arrival_scene or self.scene_class) if self.turn_in_on_move else None

    @property
    def remote_arrival_report(self):
        """Identify a private movement objective delivered at a public recipient."""
        return self.arrival_report and self.turn_in_npc is not None and self.turn_in_npc.scene_class != self.scene_class

    @property
    def prerequisites(self):
        """Return the missions that can independently satisfy the prerequisite."""
        return (self.prerequisite_id,) if self.prerequisite_id is not None else self.prerequisite_any_of

    @property
    def choice_parents(self):
        """Return the menus authorized to select this mission."""
        if self.merge_choices:
            return self.prerequisite_any_of
        return (self.choice_prerequisite,) if self.choice_prerequisite is not None else ()

    @property
    def copy_source_scene_class(self):
        """Return the copy's source scene from its entrance NPC or mission scene."""
        return self.npc.scene_class if self.npc is not None else self.scene_class

    @property
    def private_hunt(self):
        """Return whether the mission owns combat targets in a private arrival scene."""
        return self.turn_in_on_defeat or (self.arrival_route is not None and self.loot is not None)

    @property
    def personal_defeat(self):
        """Return whether the mission alone owns its open battle targets."""
        return bool(self.defeat_groups or (self.loot and self.loot.personal_targets))

    @property
    def defeat_scene(self):
        """Return the scene that owns the personal defeat roster."""
        if self.copy_scene is not None:
            return self.copy_scene.scene_class
        return self.arrival_scene or self.scene_class

    @property
    def defeat_group_sizes(self):
        """Return the ordered quotas of a personal field or copy battle."""
        if self.copy_scene is not None:
            return tuple(map(len, self.copy_scene.target_groups))
        return tuple(group.count for group in (self.defeat_groups or self.dungeon_thresholds))

    def entry(self, state, loot_count=0, *, scene_class=None, group_counts=None):
        """Encode a mission's stage for the character's current scene.

        Args:
            state: Persisted mission stage.
            loot_count: Current objective count.
            group_counts: Confirmed kills in each configured group.
            scene_class: Current map to determine whether entry is still required.

        Returns:
            Native mission list entry with the appropriate objective state.
        """
        destination = self.copy_scene.scene_class if self.copy_scene is not None else self.arrival_scene
        if self.guild_commission is not None:
            destination = self.guild_commission.scene_class
        if self.arrival_continuation or (self.movement_checkpoint is not None and self.npc is None):
            destination = self.scene_class
        if (
            destination is not None
            and (
                state == ACCEPTED
                or state == COMPLETED
                and (self.arrival_dialogue or self.reports_after_arrival and not self.remote_arrival_report)
            )
            and destination != scene_class
        ):
            state = WAIT_ENTER_COPY_SCENE
        sizes = self.defeat_group_sizes
        if not sizes:
            return mission_entry(self.mission_id, state, loot_count)
        counts = group_counts if group_counts is not None else (0,) * len(sizes)
        entry = Mission(mission_id=self.mission_id, target_count=len(sizes))
        for quota, count in zip(sizes, counts, strict=True):
            target_state = COMPLETED if count == quota else state
            entry.targets.add(state=target_state, parameters=[count, 0, 0, 0, 0])
        for _ in range(3 - len(counts)):
            entry.targets.add(state=0, parameters=[0] * 5)
        return entry

    @property
    def speech_visit_key(self):
        """Return the identity of the current waypoint for persisted visit evidence."""
        area = self.visit_before_speech
        if area is None:
            return None
        return repr((self.scene_class, area.position, area.radius))

    def exclusions_clear(self, database, role_id):
        """Check whether the role has any active or completed excluded missions.

        Args:
            database: Connection holding the current mission state.
            role_id: Character whose quest eligibility is being checked.

        Returns:
            Whether every excluded mission is absent from the role's history.
        """
        return not any(mission_stage(database, role_id, key) is not None for key in self.excluded_missions)

    def choice_successors_clear(self, database, role_id):
        """Check that neither answer already has a mission record for this role.

        Args:
            database: Transaction containing the character's mission history.
            role_id: Character accepting or answering the choice.

        Returns:
            Whether the configured successors are absent from the role's history.
        """
        return all(mission_stage(database, role_id, key) is None for key in (self.choice or ()))

    def uses_legacy_admission(self, database, role_id):
        """Select the old route only for an assignment already present in the save.

        Args:
            database: Transaction containing current mission stages.
            role_id: Character whose report is being delivered.

        Returns:
            Whether the started mission came through its replaced predecessor.
        """
        legacy = self.legacy_admission
        return (
            legacy is not None
            and mission_stage(database, role_id, self.mission_id) is not None
            and mission_is_turned_in(database, role_id, legacy.prerequisite_id)
            and not any(mission_is_turned_in(database, role_id, key) for key in self.prerequisites)
        )

    def report_contact(self, database, role_id):
        """Return the report recipient for this character's saved route.

        Args:
            database: Transaction containing current mission stages.
            role_id: Character delivering this report.

        Returns:
            The active recipient for that route.
        """
        if self.uses_legacy_admission(database, role_id):
            return self.legacy_admission.turn_in_npc or self.turn_in_npc
        return self.turn_in_npc

    def arrival_branch_available(self, database, role_id):
        """Check that the alternative departure has not recorded its room."""
        return (
            self.exclusive_arrival is None
            or mission_store.mission_arrival(database, role_id, self.exclusive_arrival) != self.arrival_scene
        )

    def prerequisite_met(self, database, role_id, *, reentering_arrival=False):
        """Check the positive prerequisites and mission exclusions.

        A paid trade terminal can come from the prior ordinary profile or
        from the recurring family's journal after a profile switch.
        A previously recorded report can retain its original prerequisite.
        A successor already started before its choice was configured keeps
        that admission while there is no recorded choice for its parent.
        A choice alternative also retains its ordinary predecessor and contact
        until the player starts the declaring choice. An explicitly migrated
        report can finish using the previous requirements in its saved route.

        Args:
            database: Connection holding the current mission state.
            role_id: Character whose quest eligibility is being checked.
            reentering_arrival: An admitted report is rebuilding an absent receipt from its paid entrance.

        Returns:
            Whether a required precursor is turned in and all exclusions are clear.
        """
        prerequisites = self.prerequisites
        if not self.arrival_branch_available(database, role_id):
            return False
        if (
            self.arrival_route is not None
            and not reentering_arrival
            and mission_store.mission_arrival(database, role_id, self.arrival_route) != self.scene_class
        ):
            return False
        if (trade := self.trade_prerequisite) is not None and not (
            mission_is_turned_in(database, role_id, trade.mission_id)
            or mission_periods.has_paid_step(database, role_id, trade.family_id, trade.mission_id)
        ):
            return False
        if self.airbus_prerequisite is not None and not airbus_store.arrived(
            database, role_id, self.airbus_prerequisite, self.scene_class
        ):
            return False
        if self.refinement_prerequisite is not None and not self.refinement_prerequisite.met(
            database, role_id, prerequisites[0]
        ):
            return False
        if self.access is not None:
            role = mission_access_role(database, role_id)
            stages = (
                mission_store.access_stages(database, role_id, self.access.mission_ids)
                if self.access.mission_ids
                else {}
            )
            if self.access.reasons(role, stages):
                return False
        if not self.exclusions_clear(database, role_id):
            return False
        if self.merge_choices:
            parents = [key for key in self.prerequisites if mission_is_turned_in(database, role_id, key)]
            if not parents:
                return mission_stage(database, role_id, self.mission_id) in (ACCEPTED, COMPLETED)
            return (
                len(parents) == 1 and mission_store.selected_successor(database, role_id, parents[0]) == self.mission_id
            )
        if self.choice_prerequisite is not None:
            selected = mission_store.selected_successor(database, role_id, self.choice_prerequisite)
            if self.choice_alternative:
                if selected is not None:
                    return selected == self.mission_id
                if mission_stage(database, role_id, self.choice_prerequisite) is not None:
                    return False
            elif selected is None and mission_stage(database, role_id, self.mission_id) is not None:
                return True
            elif selected != self.mission_id:
                return False
        if self.legacy_predecessor_id is not None and mission_stage(database, role_id, self.mission_id) in (
            ACCEPTED,
            COMPLETED,
        ):
            if mission_stage(database, role_id, self.prerequisite_id) is None:
                return mission_is_turned_in(database, role_id, self.legacy_predecessor_id)
        return (
            not prerequisites
            or any(mission_is_turned_in(database, role_id, key) for key in prerequisites)
            or self.uses_legacy_admission(database, role_id)
        )

    @property
    def owns_pickup_step(self):
        """Identify a timed objective performed after its owning quest is accepted."""
        return self.pickup_prerequisite is not None and self.pickup_prerequisite.pickup_mission_id == self.mission_id

    @property
    def captures_actors(self):
        """Identify an owned timed step that uses world actors as its objectives."""
        return self.owns_pickup_step and self.pickup_prerequisite.targets[0].objects[0].actor_data_id is not None

    @property
    def pickup_steps(self):
        """Return the single local step or an ordered chain of client actions."""
        return self.pickup_chain + ((self.pickup_prerequisite,) if self.pickup_prerequisite is not None else ())

    def pickup_met(self, database, role_id, *, include_objective=True):
        """Check the optional collection step before accepting or completing this mission.

        Args:
            database: Transaction containing completed pickup receipts.
            role_id: Character whose collection evidence is checked.
            include_objective: Include an owned action that can only happen after acceptance.

        Returns:
            Whether every configured pickup target is satisfied or none is required.
        """
        steps = (step for step in self.pickup_steps if include_objective or step.pickup_mission_id != self.mission_id)
        return all(step.met(database, role_id) for step in steps) or self.uses_legacy_admission(database, role_id)

    def area_definition(self):
        """Return the complete current identity of this mission's area prerequisite."""
        return self.area_prerequisite.definition(self.prerequisites[0], self.mission_id)

    def area_met(self, database, role_id):
        """Check every distinct client-area receipt before acceptance or turn-in.

        Args:
            database: Transaction containing saved area evidence.
            role_id: Character attempting the owning mission.

        Returns:
            Whether the configured local step has all current confirmations.
        """
        prerequisite = self.area_prerequisite
        if prerequisite is None:
            return True
        recorded = mission_store.area_receipts(database, role_id, prerequisite.area_mission_id)
        definition = self.area_definition()
        return all(recorded.get(index) == definition for index in range(len(prerequisite.areas)))

    def accept(
        self,
        database,
        role_id,
        *,
        now=None,
        automatic_parent=None,
        confirmed_item_entry=False,
        require_record=False,
        scene_delivery=False,
        rating=None,
    ):
        """Start an eligible mission and record its optional countdown.

        Args:
            database: Transaction owned by the calling operation.
            role_id: ID of the affected character.
            now: Start time in seconds, defaulting to the current time.
            automatic_parent: Turned-in mission opening an automatic follow-up or an opted-in reading recovery.
            confirmed_item_entry: The explicit NPC entry is issuing its items in this transaction.
            require_record: Roll back the enclosing action if eligible progress could not be stored.
            scene_delivery: The server has acknowledged the recipient on the configured public map.
            rating: Authoritative battle rating at explicit acceptance.

        Returns:
            True if a new mission record was created.

        Raises:
            IntegrityError: A required new mission record was not stored.
        """
        rating_target = None
        if self.increase_rating is not None:
            if type(rating) is not int or rating < 0 or rating + self.increase_rating >= 2**31:
                return False
            rating_target = rating + self.increase_rating
        if self.offer_window is not None:
            now = time() if now is None else now
            if not self.offer_window.starts_at <= now < self.offer_window.ends_at:
                return False
        if (
            self.entry_items or self.item_operation is not None and self.item_operation.has_entry
        ) and not confirmed_item_entry:
            return False
        if (self.arrival_entry is not None or self.temporary_report) and automatic_parent not in self.prerequisites:
            return False
        if scene_delivery != self.deliver_on_arrival:
            return False
        if self.personal_level_report and automatic_parent not in self.prerequisites:
            return False
        if (self.life_skill_rank is not None or self.read_message and not scene_delivery) and self.prerequisites != (
            automatic_parent,
        ):
            return False
        if (
            not self.choice_successors_clear(database, role_id)
            or not self.prerequisite_met(database, role_id)
            or (not self.area_after_entry and not self.area_met(database, role_id))
        ):
            return False
        if self.repeat_daily:
            day = world_day(time() if now is None else now)
            if not mission_store.start_daily_attempt(
                database, role_id, self.mission_id, day, reopen_abandoned=self.paired_mission_id is not None
            ):
                return False
        stage = COMPLETED if self.complete_on_accept else ACCEPTED
        deadline = None
        if self.timed_objective and self.timer_item is None:
            accepted_at = time() if now is None else now
            deadline = (
                next_world_reset(accepted_at) if self.wait_for_world_reset else accepted_at + self.countdown_seconds
            )
        accepted = mission_store.accept(
            database, role_id, self.mission_id, stage, deadline, rating_target=rating_target
        )
        if not accepted and (
            self.repeat_daily or require_record and mission_stage(database, role_id, self.mission_id) is None
        ):
            raise IntegrityError(f"Could not record acceptance for mission {self.mission_id}")
        return accepted

    @property
    def timed_objective(self):
        """Report whether the accepted mission completes at a saved deadline."""
        return self.countdown_seconds is not None or self.wait_for_world_reset

    @property
    def abandonable(self):
        """Report whether an unclaimed mission can be abandoned."""
        return self.can_abandon and self.mission_id >= MIN_ABANDONABLE_MISSION_ID and self.copy_scene is None

    def abandon(self, database, account_id, role_id):
        """Remove an unclaimed quest owned by the account.

        Global hides abandonment below its minimum quest ID and consults
        IsCanAbandon for other entries. A battle copy has its own lifecycle.
        The database protects a private arrival after the transfer starts.

        Args:
            database: Connection in the transaction for the request.
            account_id: Account that owns the selected role.
            role_id: Selected character ID from the game session.

        Returns:
            Whether the active mission was removed.

        Raises:
            pwm.db.errors.Error: The mission could not be updated.
        """
        if not self.abandonable:
            return False
        return mission_store.abandon(
            database, account_id, role_id, self.mission_id, before_entry=self.arrival_scene is not None
        )

    def advance(self, database, role_id, previous, stage):
        """Advance a mission only if its current stage matches the expected one.

        Args:
            database: Transaction owned by the calling operation.
            role_id: ID of the affected character.
            previous: Stage required for this transition.
            stage: New mission stage.

        Returns:
            True if the stored stage changed.
        """
        return mission_store.advance(database, role_id, self.mission_id, previous, stage)

    @property
    def progression_objective(self):
        """Identify reports that need a fresh check of the character's progression.

        Returns:
            Whether the objective is a level, a cultivation rank or a pending ascension.
        """
        return (
            self.reach_level is not None or self.reach_cultivation is not None or self.ready_for_ascension is not None
        )

    def complete_refinement_objective(
        self, database, role, item_id, guid, previous_level, level, *, equipped_slot=None
    ):
        """Credit a qualifying rank increase in the caller's refinement transaction.

        Args:
            database: Write transaction containing the equipment and mission updates.
            role: Stored character snapshot in the same transaction.
            item_id: Catalog item ID of the upgraded equipment.
            guid: Actual upgraded item instance.
            previous_level: Rank before the refinement order.
            level: Successfully saved rank after the order.
            equipped_slot: The stored worn slot, or None for a backpack item.

        Returns:
            Whether the objective newly completed.

        Raises:
            IntegrityError: A qualifying accepted objective could not advance.
        """
        target = self.refine_gear
        role_id = role["id"]
        if (
            target is None
            or not role["hp"]
            or role["scene_class"] != self.scene_class
            or item_id not in target.item_ids
            or target.equipped_slots
            and equipped_slot not in target.equipped_slots
            or not previous_level < target.level <= level
            or mission_stage(database, role_id, self.mission_id) != ACCEPTED
            or not self.prerequisite_met(database, role_id)
            or (
                target.grant_mission_id is not None
                and mission_store.issued_item(database, role_id, target.grant_mission_id) != guid
            )
        ):
            return False
        if not mission_store.complete_refinement(database, role_id, self.mission_id, guid, level):
            raise IntegrityError("Could not complete the refinement objective")
        return True

    def refinement_ready(self, database, role, bag):
        """Check that the character can perform the required new refinement.

        Args:
            database: Open game database connection.
            role: Stored character that wants to accept the mission.
            bag: Configured items and refinement ladder.

        Returns:
            Whether the mission can be accepted with the current character and supplies.
        """
        target = self.refine_gear
        if target is None or not target.require_inputs:
            return True
        role_id = role["id"]
        grant_id = target.grant_mission_id
        issued = mission_store.issued_item(database, role_id, grant_id) if grant_id is not None else None
        if grant_id is not None and issued is None:
            return False
        rule = bag.refinement
        material = sum(
            stack.quantity for stack in load_bag(database, role_id).values() if stack.item_id == rule.material_id
        )
        for item_id in target.item_ids:
            ladder = rule.steps_for(item_id)[: target.level]
            ranks = refinement_store.refinement_levels(database, role_id, item_id, include_unranked=True)
            for guid, level in ranks.items():
                remaining = ladder[level or 0 :]
                if (
                    remaining
                    and (issued is None or guid == issued)
                    and role["level"] >= max(step.min_level for step in remaining)
                    and material >= sum(step.material_quantity for step in remaining)
                ):
                    return True
        return False

    @property
    def shared_defeat_source(self):
        """Return the public population for a daily hunt or a one-time field report.

        Returns:
            The scene and NPC model that produce shared credit, or None.
        """
        if self.loot is not None and not self.loot.personal_targets and (self.repeat_daily or self.loot.auto_report):
            return self.scene_class, self.loot.npc_data_id
        return None

    def credit_defeat(self, database, role_id):
        """Apply progress for one qualifying defeat up to the configured objective.

        Args:
            database: Transaction owned by the calling operation.
            role_id: ID of the affected character.

        Returns:
            New loot count and stage, or None when the mission cannot progress.
        """
        return mission_store.credit_defeat(database, role_id, self.mission_id, self.loot.per_defeat, self.loot.count)


def credit_item_operation(
    database,
    missions,
    role_id,
    *,
    kind,
    item_id,
    count,
    source_id,
    operation_id,
    mission_id=None,
    scene_class=None,
    rank=None,
):
    """Apply one confirmed item mutation to its active objectives.

    The operation identity is reserved in the same transaction, including when
    the character has not accepted an otherwise matching quest yet.

    Args:
        database: Transaction containing the authorised item mutation.
        missions: Loaded mission profiles keyed by ID.
        role_id: Character that received, handed over or used the items.
        kind: Type of confirmed operation.
        item_id: Item involved in the verified operation.
        count: Actual item quantity in this operation.
        source_id: Verified NPC, exchange offer, gathering position, restorative or equipment ID.
        operation_id: Server-issued identity stable on replay of the mutation.
        mission_id: Explicit target quest for an NPC hand-in.
        scene_class: Actual scene, when relevant to the operation.
        rank: Resulting rank after a confirmed engraving.

    Returns:
        The changed mission IDs, capped counts and completion flags.

    Raises:
        ValueError: A caller supplies an invalid amount or operation identity.
        IntegrityError: A matching active mission could not record the operation.
    """
    if not positive_item_integer(count) or not isinstance(operation_id, str) or not 1 <= len(operation_id) <= 128:
        raise ValueError("Mission item credit requires a positive count and stable operation identity")
    if kind == "deliver" and mission_id is None:
        return []
    candidates = missions.values() if mission_id is None else (missions.get(mission_id),)
    objectives = [
        (quest.mission_id, rule.count, 1 if rule.count_by == "operations" else count)
        for quest in candidates
        if quest is not None
        and (rule := quest.item_operation) is not None
        and kind == rule.kind
        and (
            kind == "fish"
            or (item_id, source_id) == (rule.item_id, rule.source_id)
            or (rule.training_socket and mission_id is not None)
        )
        and (rule.scene_class is None or rule.scene_class == scene_class)
        and (rule.payment is None or mission_id is not None)
        and (rule.min_rank is None or (rank is not None and rank >= rule.min_rank))
    ]
    if not objectives or not mission_store.record_item_operation(database, role_id, kind, operation_id):
        return []
    changed = []
    for key, target, award in objectives:
        if result := mission_store.credit_objective(database, role_id, key, award, target):
            progress, stage = result
            changed.append((key, progress, stage == COMPLETED))
            if kind in ("craft", "dig_treasure", "engrave", "fish", "recast"):
                break
        elif mission_store.mission_stage(database, role_id, key) == ACCEPTED:
            raise IntegrityError(f"Could not credit item operation for mission {key}")
    return changed


def mission_snapshot(
    database,
    missions,
    role_id,
    *,
    scene_class=None,
    extra_entries=(),
    daily_day=None,
    date_legacy=True,
    defeat_counts=None,
):
    """Collect active mission entries and completed flags for the character.

    Args:
        database: Transaction owned by the calling operation.
        missions: Active profile indexed by mission ID.
        role_id: ID of the affected character.
        scene_class: Current scene for resolving objective locations, when known.
        extra_entries: Active entries persisted outside ordinary mission rows.
        daily_day: World-day key when publishing daily availability.
        date_legacy: In a write transaction, record the first day of a previously undated payout.
        defeat_counts: Optional loader for the saved actor counts of a grouped defeat.

    Returns:
        Serialized mission state for entry or synchronization.
    """
    done_flags = [0] * DONE_FLAG_WORDS
    active = []
    rows = mission_store.snapshot(database, role_id) if missions else ()
    for mission_id, stage, loot_count in rows:
        mission = missions.get(mission_id)
        if mission is None:
            continue
        if stage == TURNED_IN:
            if (
                mission.repeat_daily
                and daily_day is not None
                and mission_store.can_start_daily(database, role_id, mission_id, daily_day, date_legacy=date_legacy)
            ):
                continue
            word, bit = divmod(mission_id, 32)
            done_flags[word] |= 1 << bit
        else:
            counts = defeat_counts(database, role_id, mission) if mission.defeat_group_sizes and defeat_counts else None
            active.append(mission.entry(stage, loot_count, scene_class=scene_class, group_counts=counts))
    active.extend(extra_entries)
    return MissionSyncList(missions=active, done_flag=done_flags).SerializeToString()


def validate_mission_rewards(missions, bag, *, delivery="bag"):
    """Validate mission items against the backpack catalogue and capacity.

    A profession-specific item is granted together with the fixed rewards.
    Test each alternative separately because a character receives only one.
    Mail and overflow policies permit separate grants whose combined size
    exceeds backpack capacity, but each attachment must fit independently.

    Args:
        missions: Parsed missions indexed by ID.
        bag: Backpack catalog and regular slot capacity, or None.
        delivery: Configured mission reward delivery policy.

    Raises:
        ValueError: A configured item is absent or a single grant or payment cannot fit.
    """
    use_triggers = set()
    for mission in missions.values():
        if (trigger := mission.timer_item) is not None:
            item = bag.items.get(trigger) if bag is not None else None
            if item is None or not item.bound or trigger in use_triggers:
                raise ValueError(f"Mission {mission.mission_id}: an item-started timer requires a unique bound item")
            use_triggers.add(trigger)
        fixed = mission.items
        for item_id, quantity in mission.entry_cost:
            item = bag.items.get(item_id) if bag is not None else None
            if item is None or quantity > item.max_stack * bag.slots:
                raise ValueError(f"Mission {mission.mission_id}: an entry payment item is unavailable")
        entry_slots = 0
        for item_id, quantity in mission.entry_items:
            item = bag.items.get(item_id) if bag is not None else None
            if item is None or not item.bound:
                raise ValueError(f"Mission {mission.mission_id}: entry items require bound backpack definitions")
            entry_slots += (quantity - 1) // item.max_stack + 1
        if entry_slots and entry_slots > bag.slots:
            raise ValueError(f"Mission {mission.mission_id}: entry items exceed the backpack capacity")
        if mission.copy_scene is not None:
            for event in mission.copy_scene.events:
                if (spent := event.consume_item) is not None:
                    item = bag.items.get(spent.item_id) if bag is not None else None
                    if item is None or not item.bound or spent.quantity > item.max_stack * bag.slots:
                        raise ValueError(f"Mission {mission.mission_id}: a copy item is unavailable")
        if mission.copy_scene is not None and (recipe := mission.copy_scene.production) is not None:
            if (
                bag is None
                or not bag.items.keys() >= set(recipe.item_ids)
                or recipe.quantity > bag.items[recipe.material].max_stack * bag.slots
            ):
                raise ValueError(f"Mission {mission.mission_id}: production items do not fit in the backpack")
        for pickup in mission.pickup_steps:
            action_item = pickup.grant_item or pickup.consume_item
            if action_item is not None and (
                bag is None
                or (item := bag.items.get(action_item.item_id)) is None
                or action_item.quantity > item.max_stack * bag.slots
            ):
                raise ValueError(f"Mission {mission.mission_id}: pickup item cannot fit in the backpack")
        operation = mission.item_operation
        if operation is not None and operation.item_id is not None:
            item = bag.items.get(operation.item_id) if bag is not None else None
            if item is None:
                raise ValueError(f"Mission {mission.mission_id}: objective item {operation.item_id} is missing")
            if (recipe := operation.use_recipe) is not None:
                if (
                    recipe.trigger_item in use_triggers
                    or not item.bound
                    or any(
                        (ingredient := bag.items.get(entry.item_id)) is None
                        or not ingredient.bound
                        or entry.quantity > ingredient.max_stack * bag.slots
                        for entry in recipe.materials
                    )
                ):
                    raise ValueError(
                        f"Mission {mission.mission_id}: use recipes require unique bound materials and products"
                    )
                if recipe.trigger_item is not None:
                    use_triggers.add(recipe.trigger_item)
            if operation.kind == "deliver" and operation.count > item.max_stack * bag.slots:
                raise ValueError(f"Mission {mission.mission_id}: NPC item operation exceeds the backpack capacity")
            if operation.payment is not None:
                payment = bag.items.get(operation.payment.item_id)
                if payment is None or operation.payment.quantity > payment.max_stack * bag.slots:
                    raise ValueError(f"Mission {mission.mission_id}: NPC exchange payment is unavailable")
                fixed += ((operation.item_id, operation.count),)
        variants = [fixed + ((item_id, 1),) for item_id in mission.profession_items.values()] or [fixed]
        for items in variants:
            quantities = Counter()
            for item_id, quantity in items:
                if bag is None or item_id not in bag.items:
                    raise ValueError(
                        f"Mission reward item {item_id} for mission {mission.mission_id} is missing from the backpack catalogue"
                    )
                maximum = bag.items[item_id].max_stack * bag.slots
                if quantity > maximum:
                    raise ValueError(
                        f"Mission reward item {item_id} for mission {mission.mission_id} exceeds backpack capacity ({maximum})"
                    )
                quantities[item_id] += quantity
            if delivery == "bag" and quantities:
                required_slots = sum(
                    (quantity - 1) // bag.items[key].max_stack + 1 for key, quantity in quantities.items()
                )
                if required_slots > bag.slots:
                    raise ValueError(
                        f"Mission reward for mission {mission.mission_id} requires {required_slots} backpack slots, "
                        f"only {bag.slots} configured"
                    )


def validate_item_operation_sources(
    missions, scenes, craft, exchange, combat_targets, *, bag=None, treasure_maps=None, engraving=None, recast=None
):
    """Require each item objective to have a matching live source.

    Args:
        missions: Parsed quest profiles keyed by ID.
        scenes: Mounted scenes keyed by class ID.
        craft: Configured gathering profile or None.
        exchange: Configured shop exchange profile or None.
        combat_targets: Verified combat targets keyed by scene and actor.
        bag: Backpack catalog with restorative and socket definitions.
        treasure_maps: Verified digging sites keyed by map item ID.
        engraving: Verified equipment-slot engraving rules.
        recast: Verified equipment recast rules.

    Raises:
        ValueError: A configured item cannot come from its specified operation source.
    """
    objectives = [quest for quest in missions.values() if quest.item_operation is not None]
    if not objectives:
        return
    pickup_sources = {
        (scene.class_id, npc.data_id, reward.item_id)
        for scene in scenes.values()
        for npc in scene.npcs
        if (target := combat_targets.get((scene.class_id, npc.server_id))) is not None
        for reward in target.victory_drop_options()
    }
    for quest in objectives:
        operation = quest.item_operation
        if operation.kind == "heal":
            item = bag.items.get(operation.item_id) if bag is not None else None
            valid = item is not None and item.restore_resource == "hp" and operation.scene_class in scenes
        elif operation.kind == "pneuma_use":
            item = bag.items.get(operation.item_id) if bag is not None else None
            valid = (
                item is not None
                and item.restore_resource == "pneuma_scroll"
                and item.pneuma_card == operation.source_id
                and (operation.scene_class is None or operation.scene_class in scenes)
            )
        elif operation.kind == "equip_elixir":
            valid = (
                bag is not None
                and operation.item_id in bag.items
                and (operation.scene_class is None or operation.scene_class in scenes)
            )
        elif operation.kind == "engrave":
            valid = (
                bool(engraving)
                and (operation.scene_class is None or operation.scene_class in scenes)
                and (
                    operation.min_rank is None
                    or any(len(rule.ranks) >= operation.min_rank for rule in engraving.values())
                )
            )
        elif operation.kind == "recast":
            valid = bool(recast) and (operation.scene_class is None or operation.scene_class in scenes)
        elif operation.training_socket:
            valid = (
                bag is not None
                and bag.training_socket is not None
                and (operation.scene_class is None or operation.scene_class in scenes)
                and (not operation.issue_at_accept or not quest.abandonable)
            )
        elif operation.kind == "socket":
            socket = bag.gem_socket if bag is not None else None
            valid = (
                socket is not None
                and (operation.source_id, operation.item_id) == (socket.item_id, socket.gem_id)
                and (operation.scene_class is None or operation.scene_class in scenes)
            )
        elif operation.kind == "deliver" or operation.payment is not None:
            contacts = (quest.turn_in_npc, quest.npc) if operation.has_entry else (quest.turn_in_npc,)
            valid = all(
                (scene := scenes.get(contact.scene_class)) is not None
                and any(
                    npc.data_id == contact.data_id and scene.reaches_objective(npc.position, contact.area)
                    for npc in scene.npcs
                )
                for contact in contacts
            )
        elif operation.kind == "gather":
            valid = craft is not None and any(
                (source.pos_id, source.item_id) == (operation.source_id, operation.item_id)
                and source.skill_type == HERB_GATHERING
                and operation.scene_class in (None, source.scene_class)
                for source in craft.sources
            )
        elif operation.kind == "fish":
            valid = craft is not None and any(
                source.skill_type == FISHING and operation.scene_class in (None, source.scene_class)
                for source in craft.sources
            )
        elif operation.forge_recipe is not None:
            valid = (
                bag is not None
                and all(entry.item_id in bag.items for entry in operation.forge_recipe.materials)
                and (operation.scene_class is None or operation.scene_class in scenes)
            )
        elif operation.kind == "craft":
            valid = (
                craft is not None
                and (operation.scene_class is None or operation.scene_class in scenes)
                and any(
                    (recipe.item_id, recipe.material_id) == (operation.item_id, operation.source_id)
                    for recipe in craft.recipes
                )
            )
        elif operation.kind == "dig_treasure":
            site = (treasure_maps or {}).get(operation.item_id)
            valid = site is not None and site.scene_class == operation.scene_class
        elif operation.kind == "exchange":
            offer = exchange.offers.get(operation.source_id) if exchange is not None else None
            valid = (
                offer is not None
                and offer.item_id == operation.item_id
                and (operation.scene_class is None or operation.scene_class in scenes)
            )
        else:
            valid = any(
                (npc, item) == (operation.source_id, operation.item_id) and operation.scene_class in (None, scene_class)
                for scene_class, npc, item in pickup_sources
            )
        if not valid:
            raise ValueError(
                f"Mission {quest.mission_id}: no matching {operation.kind} source for item {operation.item_id}"
            )


def mount_ride_issues(missions, bag, scenes):
    """Check that every training ride has a permanent token and permitted scene.

    Args:
        missions: Parsed mission profiles by ID.
        bag: Backpack catalog including its mount definitions.
        scenes: Registered scenes by class ID.

    Returns:
        Diagnostics for invalid or unavailable training rides.
    """
    issues = []
    for mission in missions.values():
        ride = mission.mount_ride
        if ride is None:
            continue
        item = bag.items.get(ride.item_id) if bag is not None else None
        if (
            item is None
            or not bag.mount_skins_enabled
            or item.mount_skin is None
            or item.mount_skin.auto_mount_id != ride.mount_id
            or bag.mount_ids_by_fashion.get(item.mount_skin.fashion_id) != ride.mount_id
            or not item.bound
            or item.mount_skin_duration_seconds
        ):
            issues.append(f"Mission {mission.mission_id}: training ride requires its permanent mount token")
        scene = scenes.get(mission.scene_class)
        if scene is None or scene.mount_min_level is None:
            issues.append(f"Mission {mission.mission_id}: training ride requires a mount-enabled scene")
        elif item is not None and not item.min_level <= scene.mount_min_level <= item.max_level:
            issues.append(f"Mission {mission.mission_id}: training token cannot be used at the scene's mount level")
    return issues


def has_prerequisite_route(mission, missions, order, *, profession=None, active_starter=None, unavailable=frozenset()):
    """Check that one profession satisfies all admission conditions along an entire route.

    Earlier missions have already passed validation. A new restriction can
    invalidate their previously viable choices, including instance admission and profession transfers.
    Automatic starting missions already passed their initial mission exclusions
    in profile order. Their instance admission restrictions still apply.
    Shared ancestors may be reached with different professions and restrictions. Drop IDs
    outside the remaining prefix so unrelated choices can converge again.

    Args:
        mission: Mission being added to the ordered profile.
        missions: Validated earlier missions indexed by ID.
        order: Profile positions for the current and earlier missions.
        profession: Optional profession whose non-abandonable starters remain recorded
            and that must be admitted by every step.
        active_starter: Initial mission that must stay active throughout the route.
        unavailable: Mission IDs locked until after the required mission is completed.

    Returns:
        Whether one profession can reach a root without crossing an excluded step.
    """
    professions = None if profession is None else frozenset({profession})
    started = set()
    if profession is not None:
        started.update(
            key
            for key, starter in missions.items()
            if profession in starter.start_professions and not starter.abandonable
        )
    if active_starter is not None:
        started.add(active_starter)
    pending = [(mission, frozenset(), professions)]
    seen = set()
    while pending:
        current, blocked, professions = pending.pop()
        if current.mission_id in blocked or current.mission_id in unavailable or current.mission_id == active_starter:
            continue
        if (profession not in current.start_professions and started.intersection(current.excluded_missions)) or (
            current.copy_scene is not None and started.intersection(current.copy_scene.excluded_missions)
        ):
            continue
        restrictions = [current.start_professions]
        if current.access:
            if started.intersection(current.access.excluded):
                continue
            restrictions.append(current.access.professions)
            blocked = blocked.union(current.access.excluded)
        if current.transfer_profession is not None:
            restrictions.append((current.transfer_profession,))
        restrictions.extend(
            entry.allowed_professions for entry in (current.client_accept, current.copy_scene) if entry is not None
        )
        for restriction in restrictions:
            if restriction:
                professions = frozenset(restriction) if professions is None else professions.intersection(restriction)
        if professions is not None and not professions:
            continue
        if not current.prerequisites:
            return True
        if current.excluded_missions:
            blocked = blocked.union(current.excluded_missions)
        if current.copy_scene is not None:
            blocked = blocked.union(current.copy_scene.excluded_missions)
        index = order[current.mission_id]
        blocked = frozenset(key for key in blocked if order.get(key, index) < index)
        if not blocked and professions is None and active_starter is None and not unavailable:
            return True
        state = current.mission_id, blocked, professions
        if state not in seen:
            seen.add(state)
            pending.extend((missions[key], blocked, professions) for key in current.prerequisites)
    return False


def parse_missions(profile):
    """Parse a profile and validate its prerequisite and acceptance routes.

    Each prerequisite of a mission available only as an automatic follow-up
    must point to it because turning in any one prerequisite can open the route.
    A prerequisite path must satisfy mission and instance exclusions and profession restrictions.
    Each profession transfer is a manual branch after a private arrival report.

    Args:
        profile: A mission configuration, an ordered list, or None.

    Returns:
        The validated missions keyed by mission ID.

    Raises:
        ValueError: A mission or its prerequisite and acceptance routes are invalid.
    """
    if profile is None:
        return {}
    entries = profile if isinstance(profile, list) else [profile]
    if not entries:
        raise ValueError("A mission chain requires at least one mission")
    missions = {}
    order = {}
    prerequisite_id = None
    for entry in entries:
        mission = parse_mission(entry, prerequisite_id)
        if mission.mission_id in missions:
            raise ValueError("Duplicate mission ID")
        if mission.legacy_admission is not None and mission.legacy_admission.prerequisite_id not in missions:
            raise ValueError("A legacy admission requires its earlier predecessor")
        if any(prerequisite not in missions for prerequisite in mission.prerequisites) or (
            mission.legacy_predecessor_id is not None and mission.legacy_predecessor_id not in missions
        ):
            raise ValueError("A mission prerequisite must refer to an earlier mission")
        if mission.legacy_predecessor_id is not None:
            report = missions.get(mission.prerequisite_id)
            if report is None or not (
                report.movement_checkpoint is not None
                and report.auto_accept_next == mission.mission_id
                or report.ready_for_ascension is not None
                and report.scene_class == mission.scene_class
                and report.prerequisites == (mission.legacy_predecessor_id,)
                and mission.mission_id in report.excluded_missions
            ):
                raise ValueError("A legacy admission requires an inserted ascension wait or a final checkpoint")
        if access := mission.access:
            blocked = set(mission.excluded_missions) | set(access.excluded)
            available = missions.keys() - blocked
            if (
                set(access.all_of) - available
                or access.any_of
                and not available.intersection(access.any_of)
                or mission.prerequisites
                and not available.intersection(mission.prerequisites)
            ):
                raise ValueError(f"Mission access requires an available earlier route for {mission.mission_id}")
        order[mission.mission_id] = len(missions)
        if not has_prerequisite_route(mission, missions, order):
            raise ValueError(
                f"Mission {mission.mission_id} excludes every prerequisite route through mission or profession restrictions"
            )
        missions[mission.mission_id] = mission
        prerequisite_id = mission.mission_id
    daily = {mission.mission_id for mission in missions.values() if mission.repeat_daily}
    for mission in missions.values():
        if mission.paired_mission_id is not None:
            peer = missions.get(mission.paired_mission_id)
            if peer is None or peer.paired_mission_id != mission.mission_id or peer.scene_class != mission.scene_class:
                raise ValueError("Paired gestures and battles must refer to reciprocal missions in the same scene")
            copy = mission.copy_scene
            if (copy is None) != (peer.copy_scene is None):
                raise ValueError("Paired missions require the same kind of proof")
            if copy is not None and (
                copy.scene_class != peer.copy_scene.scene_class or copy.defeat_targets != peer.copy_scene.defeat_targets
            ):
                raise ValueError("Paired battles require one shared scene and roster")
        references = set(mission.prerequisites)
        if mission.legacy_predecessor_id is not None:
            references.add(mission.legacy_predecessor_id)
        if mission.legacy_admission is not None:
            references.add(mission.legacy_admission.prerequisite_id)
        if access := mission.access:
            references.update(access.mission_ids)
        if daily.intersection(references):
            raise ValueError(f"A daily mission cannot be a prerequisite for mission {mission.mission_id}")
        if mission.auto_accept_next in daily or daily.intersection(mission.choice or ()):
            raise ValueError("A daily mission requires explicit acceptance at its contact")
    unlocks = [mission.unlock_function for mission in missions.values() if mission.unlock_function is not None]
    if len(unlocks) != len(set(unlocks)):
        raise ValueError("An unlocked function must have one mission prerequisite")
    transfer_branches, local_ids = set(), set()
    for mission in missions.values():
        if mission.access is not None and (
            mission.start_professions or (mission.choice_parents and not mission.choice_alternative)
        ):
            raise ValueError("Mission access is not supported on starting or automatic choice missions")
        if target := mission.refine_gear:
            if target.require_inputs and mission.start_professions:
                raise ValueError("A starting mission cannot require existing refinement supplies")
            if target.grant_mission_id is not None:
                source = missions.get(target.grant_mission_id)
                if (
                    source is None
                    or order[source.mission_id] >= order[mission.mission_id]
                    or not source.profession_items
                    or not set(source.profession_items.values()) <= set(target.item_ids)
                ):
                    raise ValueError("A refinement objective requires its earlier compatible equipment grant")
        if gate := mission.refinement_prerequisite:
            step_id = gate.client_mission_id
            lesson = missions[mission.prerequisites[0]]
            grant = missions.get(gate.grant_mission_id)
            if (
                step_id in missions
                or step_id in local_ids
                or grant is None
                or not grant.profession_items
                or lesson.refine_gear is None
                or lesson.refine_gear.grant_mission_id not in (None, gate.grant_mission_id)
                or lesson.prerequisites != (grant.mission_id,)
                or lesson.auto_accept_next is not None
                or lesson.scene_class != mission.scene_class
                or gate.level <= lesson.refine_gear.level
                or not set(grant.profession_items.values()) <= set(lesson.refine_gear.item_ids)
            ):
                raise ValueError("A refinement step requires its earlier workshop grant and lesson")
            missions[lesson.mission_id] = replace(
                lesson, refine_gear=replace(lesson.refine_gear, grant_mission_id=grant.mission_id)
            )
            local_ids.add(step_id)
        for pickup in mission.pickup_steps:
            pickup_id = pickup.pickup_mission_id
            if (pickup_id in missions and not mission.owns_pickup_step) or pickup_id in local_ids:
                raise ValueError("A pickup prerequisite must have a unique local mission ID")
            local_ids.add(pickup_id)
        if mission.area_prerequisite is not None:
            prerequisite = mission.area_prerequisite
            step_id = prerequisite.area_mission_id
            parent = missions[mission.prerequisites[0]]
            parent_in_scene = (
                (
                    parent.turn_in_on_move
                    and parent.scene_class == prerequisite.scene_class
                    or parent.movement_checkpoint is not None
                    and parent.arrival_scene == prerequisite.scene_class
                )
                if mission.remote_arrival_report
                else parent.turn_in_npc is not None and parent.turn_in_npc.scene_class == prerequisite.scene_class
            )
            if mission.area_in_arrival:
                parent_in_scene = (
                    mission.area_after_entry
                    or parent.arrival_scene == prerequisite.scene_class
                    or parent.arrival_continuation
                    and parent.scene_class == prerequisite.scene_class
                )
            selected_report = mission.choice_prerequisite == parent.mission_id and not mission.choice_alternative
            if (
                (
                    step_id in missions
                    and not (step_id == mission.mission_id and mission.speak)
                    and not mission.arrival_station_activity
                )
                or step_id in local_ids
                or (
                    parent.auto_accept_next is not None
                    and not (mission.arrival_station_activity and parent.auto_accept_next == mission.mission_id)
                )
                or (parent.choice is not None and not selected_report)
                or (not parent_in_scene and mission.copy_scene is None)
            ):
                raise ValueError(
                    "A remote arrival area requires a unique local ID and its private walking predecessor"
                    if mission.remote_arrival_report
                    else "An area prerequisite requires a unique local ID and its delivery predecessor"
                )
            local_ids.add(step_id)
        if mission.transfer_profession is not None:
            for parent in mission.prerequisites:
                report = missions[parent]
                branch = parent, mission.transfer_profession
                if (
                    not report.arrival_report
                    or report.scene_class != mission.npc.scene_class
                    or branch in transfer_branches
                ):
                    raise ValueError("A profession transfer requires one manual branch per private report")
                transfer_branches.add(branch)
        if mission.public_transfer:
            prior = missions[mission.prerequisites[0]]
            if prior.turn_in_npc != mission.npc or prior.scene_class != mission.npc.scene_class:
                raise ValueError("A public delivery must start at the preceding report NPC")
        if mission.choice is not None:
            for successor_id in mission.choice:
                successor = missions.get(successor_id)
                if (
                    successor is None
                    or mission.mission_id not in successor.choice_parents
                    or (not successor.speak and successor.scene_class != mission.scene_class)
                    or successor.abandonable
                    or successor.visit_before_speech is not None
                    or successor.pickup_steps
                    or (
                        not successor.choice_alternative
                        and (
                            mission.mission_id not in successor.prerequisites
                            or (
                                successor.speak
                                and (
                                    successor.turn_in_npc != mission.turn_in_npc
                                    or (successor.npc is not None and successor.area_prerequisite is None)
                                )
                            )
                        )
                    )
                ):
                    raise ValueError("A mission choice requires eligible successors in its authorized routes")
        for parent_id in mission.choice_parents:
            parent = missions.get(parent_id)
            if parent is None or parent.choice is None or mission.mission_id not in parent.choice:
                raise ValueError("A selected successor requires its declaring choice mission")
            if mission.merge_choices and (
                parent.choice != (mission.mission_id, mission.mission_id)
                or not set(mission.choice_parents).difference({parent_id}).issubset(parent.excluded_missions)
            ):
                raise ValueError("A merged report needs mutually exclusive menus with one shared outcome")
        if (
            mission.read_message
            and not mission.deliver_on_arrival
            and missions[mission.prerequisites[0]].auto_accept_next != mission.mission_id
        ):
            raise ValueError("A read-message mission requires its automatic predecessor")
        if mission.report_at_temporary_contact is not None:
            provider = missions.get(mission.report_at_temporary_contact)
            previous = missions[mission.prerequisites[0]]
            contact = mission.turn_in_npc
            if (
                provider is None
                or not provider.temporary_report
                or previous is not provider
                and previous.report_at_temporary_contact != provider.mission_id
                or (contact.scene_class, contact.data_id, contact.area.position)
                != (
                    provider.turn_in_npc.scene_class,
                    provider.turn_in_npc.data_id,
                    provider.turn_in_npc.area.position,
                )
            ):
                raise ValueError(f"Mission {mission.mission_id} lacks the matching temporary report chain")
        if mission.temporary_report:
            parent = missions[mission.prerequisites[0]]
            if (
                not parent.read_message
                or parent.auto_accept_next != mission.mission_id
                or parent.scene_class == mission.scene_class
            ):
                raise ValueError("A temporary report requires its automatic cross-map letter predecessor")
        if mission.personal_level_report:
            for prerequisite in mission.prerequisites:
                parent = missions[prerequisite]
                alternate = parent.character_objective is not None and parent.character_objective.kind == "ascension"
                if (
                    parent.auto_accept_next != mission.mission_id
                    or parent.scene_class != mission.scene_class
                    and not alternate
                    or parent.arrival_scene is not None
                    or parent.enter_scene_on_turn_in is not None
                    or parent.arrival_report
                ):
                    raise ValueError("A personal level report requires an automatic public predecessor for each route")
        if mission.auto_accept_next is not None:
            target = missions.get(mission.auto_accept_next)
            if target is not None and target.access is not None:
                raise ValueError("Mission access is not supported on an automatic follow-up")
            if (
                target is None
                or mission.mission_id not in target.prerequisites
                or target.client_accept is not None
                or (target.choice_parents and not target.choice_alternative)
                or (target.item_operation is not None and target.item_operation.has_entry)
                or target.increase_rating is not None
                or target.transfers_on_accept
                or (target.area_prerequisite is not None and not target.arrival_station_activity)
                or target.accept_in_arrival
                or target.turn_in_on_public_move
                or target.turn_in_on_survey
                or (target.pickup_steps and not target.speak and not target.auto_report_capture)
            ):
                raise ValueError("An automatic follow-up must be a later mission requiring its predecessor")
        if mission.mount_ride is not None and any(
            missions[parent].scene_class != mission.scene_class or missions[parent].enter_scene_on_turn_in is not None
            for parent in mission.prerequisites
        ):
            raise ValueError("A training ride requires a predecessor in its own scene")
        if mission.exclusive_arrival is not None:
            alternate = missions.get(mission.exclusive_arrival)
            if (
                alternate is None
                or alternate.exclusive_arrival != mission.mission_id
                or alternate.arrival_scene != mission.arrival_scene
                or alternate.scene_class != mission.scene_class
            ):
                raise ValueError("Exclusive arrivals require reciprocal entrances to the same copy")
        if mission.arrival_route is not None:
            entrance = missions.get(mission.arrival_route)
            if (
                entrance is None
                or mission.scene_class not in (entrance.arrival_scene, entrance.enter_scene_on_turn_in)
                or any(
                    parent != mission.arrival_route and missions[parent].arrival_route != mission.arrival_route
                    for parent in mission.prerequisites
                )
            ):
                raise ValueError("A local arrival objective must continue the same checked route")
        if mission.arrival_continuation and any(
            mission.scene_class not in (missions[parent].arrival_scene, missions[parent].enter_scene_on_turn_in)
            and not (missions[parent].arrival_continuation and missions[parent].scene_class == mission.scene_class)
            for parent in mission.prerequisites
        ):
            raise ValueError("A private objective requires its own arrival route")
        if mission.accept_in_arrival:
            parent = missions[mission.prerequisites[0]]
            if parent.auto_accept_next is not None or not (
                parent.arrival_scene == mission.scene_class
                or parent.turn_in_on_move
                and parent.scene_class == mission.scene_class
            ):
                raise ValueError("A manual private walk requires a turned-in arrival or walking predecessor")
        if (
            mission.npc is None
            and not mission.start_professions
            and mission.client_accept is None
            and not mission.accept_in_arrival
            and not mission.deliver_on_arrival
            and mission.life_skill_rank is None
            and not mission.turn_in_on_survey
            and mission.home_objective is None
            and not (mission.copy_scene and mission.copy_scene.enroll_on_solo_admission)
            and mission.character_objective is None
        ):
            if not mission.prerequisites or any(
                missions[prerequisite].auto_accept_next != mission.mission_id
                and prerequisite not in mission.choice_parents
                for prerequisite in mission.prerequisites
            ):
                raise ValueError(f"Mission {mission.mission_id} requires an automatic predecessor for every route")
    return missions


def validate_arrival_scene(quest, scenes):
    """Validate a private arrival route and its public exit.

    An automatically assigned route may have an explicit entry area instead of an NPC.

    Args:
        quest: Parsed arrival mission.
        scenes: All registered scene profiles.

    Raises:
        ValueError: The route is incompatible with its approved destination or exit.
    """
    if quest.arrival_scene is None:
        return
    source = scenes.get(quest.scene_class)
    destination = scenes.get(quest.arrival_scene)
    exit_scene = None if destination is None else scenes.get(destination.exit_to)
    if (
        source is None
        or destination is None
        or exit_scene is None
        or not source.require_ground_contact
        or (quest.arrival_entry is not None and (source.arrival_only or not source.supports_public_return))
        or not source.reaches_objective(quest.arrival_contact.position, quest.arrival_contact)
        or not destination.arrival_only
        or exit_scene.arrival_only
        or not exit_scene.supports_public_return
        or (exit_scene is not source and not exit_scene.supports_public_recovery)
        or not exit_scene.require_ground_contact
        or not exit_scene.accepts_entry_position(
            destination.exit_position or exit_scene.spawn, exit_scene.ground_profile
        )
        or not destination.accepts_entry_position(destination.spawn, destination.ground_profile)
    ):
        raise ValueError("Mission arrival requires a checked private destination and public exit")
    if quest.turn_in_on_move:
        validate_arrival_walk(quest, scenes)
    if quest.arrival_dialogue and not any(
        actor.data_id == quest.turn_in_npc.data_id
        and actor.force in (0, 1)
        and destination.reaches_objective(actor.position, quest.turn_in_npc.area)
        for actor in destination.npcs
    ):
        raise ValueError("Arrival dialogue requires its grounded recipient in the assigned copy")
    area = quest.arrival_return_area
    if area is not None and (
        not destination.accepts_entry_position(area.position, destination.ground_profile)
        or destination.reaches_objective(destination.spawn, area)
    ):
        raise ValueError("Mission return area requires a valid destination away from the arrival point")
    if quest.turn_in_on_return:
        contact = quest.turn_in_npc
        if (
            exit_scene is not source
            or not source.supports_public_return
            or not source.reaches_objective(destination.exit_position or source.spawn, contact.area)
            or sum(
                actor.data_id == contact.data_id
                and actor.position == contact.area.position
                and actor.force in (0, 1)
                and actor.recovery_silver is None
                for actor in source.npcs
            )
            != 1
        ):
            raise ValueError("Arrival return requires its grounded public contact at the destination's exit")


def validate_private_contact(quest, scene):
    """Require the assigned private recipient on the report's walkable floor.

    Args:
        quest: Parsed objective with an explicit arrival route.
        scene: Verified private destination.

    Raises:
        ValueError: No matching, reachable non-hostile contact exists.
    """
    contact = quest.turn_in_npc
    if not any(
        npc.data_id == contact.data_id and npc.force in (0, 1) and scene.reaches_objective(npc.position, contact.area)
        for npc in scene.npcs
    ):
        raise ValueError(f"Mission {quest.mission_id} lacks its private report contact")


def validate_arrival_walk(quest, scenes):
    """Require a grounded objective in a private arrival scene.

    A remote report also requires a real recipient at the registered public exit.

    Args:
        quest: Parsed private walking objective.
        scenes: All registered scene profiles.

    Raises:
        ValueError: The objective cannot be reached in its approved scene.
    """
    scene = scenes.get(quest.private_walk_scene or quest.scene_class)
    if (
        scene is None
        or not scene.arrival_only
        or not scene.reaches_objective(quest.action.position, quest.action)
        or quest.arrival_scene is not None
        and scene.reaches_objective(scene.spawn, quest.action)
    ):
        raise ValueError("A private walking mission requires an arrival-only scene with checked ground")
    if quest.arrival_route is not None and quest.reports_after_arrival and not quest.remote_arrival_report:
        validate_private_contact(quest, scene)
    if quest.remote_arrival_report:
        contact = quest.turn_in_npc
        destination = scenes.get(contact.scene_class)
        if (
            destination is None
            or scene.exit_to != destination.class_id
            or not destination.supports_public_return
            or not destination.require_ground_contact
            or not destination.reaches_objective(contact.area.position, contact.area)
            or sum(
                actor.data_id == contact.data_id
                and contact.area.same_column(actor.position)
                and destination.reaches_objective(actor.position, contact.area)
                for actor in destination.npcs
            )
            != 1
        ):
            raise ValueError("A remote arrival report requires a checked public exit recipient")


def validate_public_walk(quest, scenes):
    """Require a checked public contact and surface movement objective.

    The giver and objective may be in different public scenes.
    A swim-enabled public journey can finish at its mapped water surface.
    Deeper underwater objectives require their own interaction mechanism.

    Args:
        quest: Parsed public movement objective.
        scenes: All registered scene profiles.

    Raises:
        ValueError: The giver or target cannot be reached in the public scene.
    """
    scene = scenes.get(quest.scene_class)
    if (
        scene is None
        or scene.arrival_only
        or not scene.supports_public_return
        or not scene.require_ground_contact
        or not scene.reaches_objective(quest.npc.area.position, quest.npc.area)
        or sum(
            npc.data_id == quest.npc.data_id
            and quest.npc.area.same_column(npc.position)
            and scene.accepts_move(npc.position, quest.npc.area.position)
            for npc in scene.npcs
        )
        != 1
    ):
        raise ValueError("A public walking mission requires a checked public scene and ground contact")
    scene = scenes.get(quest.public_walk_scene)
    if (
        scene is None
        or scene.arrival_only
        or not scene.supports_public_return
        or not scene.require_ground_contact
        or not scene.reaches_objective(quest.action.position, quest.action)
    ):
        raise ValueError("A public walking mission requires a checked public destination")
    x, y, z = quest.action.position
    if scene.ground.in_water(quest.action.position) and not (
        scene.allow_pole_swim and any(abs(y - surface) <= 0.001 for _, surface in scene.ground.water_layers(x, z))
    ):
        raise ValueError("A public walking mission cannot finish at a submerged objective")


def validate_arrival_defeat(quest, scenes):
    """Require a private one-time encounter in its arrival scene.

    Args:
        quest: Parsed private defeat objective.
        scenes: All registered scene profiles.

    Raises:
        ValueError: The objective does not belong to an arrival-only scene.
    """
    scene = scenes.get(quest.scene_class)
    if scene is None or not scene.arrival_only:
        raise ValueError("A private defeat mission requires an arrival-only scene")
    if quest.reports_after_arrival:
        validate_private_contact(quest, scene)


def validate_pickup_scene(quest, scenes):
    """Require a registered scene with a checked approach for each pickup object.

    Args:
        quest: Parsed owning mission with a pickup prerequisite.
        scenes: All registered scene profiles.

    Raises:
        ValueError: The collection scene or an objective location is unavailable.
    """
    for pickup in quest.pickup_steps:
        scene = scenes.get(pickup.scene_class)
        if scene is None or any(
            scene.pickup_approach(obj.area) is None for target in pickup.targets for obj in target.objects
        ):
            raise ValueError("A pickup prerequisite requires reachable objects in a registered scene")
    if quest.captures_actors:
        pickup = quest.pickup_prerequisite
        scene = scenes[pickup.scene_class]
        report = quest.turn_in_npc if scene.arrival_only else None
        if report is not None and (
            report.scene_class != scene.class_id
            or sum(
                npc.data_id == report.data_id
                and npc.force in (0, 1)
                and scene.reaches_objective(npc.position, report.area)
                for npc in scene.npcs
            )
            != 1
        ):
            raise ValueError("A private capture report requires one grounded recipient in its own room")
        actors = {npc.server_id: npc for npc in scene.npcs}
        if (
            not (scene.arrival_only if quest.arrival_scene == scene.class_id else scene.supports_public_return)
            or not scene.require_ground_contact
            or any(
                (npc := actors.get(obj.object_id)) is None
                or npc.data_id != obj.actor_data_id
                or npc.position != obj.area.position
                or not scene.reaches_pickup(npc.position, obj.area)
                for obj in pickup.targets[0].objects
            )
        ):
            raise ValueError("Capture targets require matching grounded NPCs in their authorized scene")


def validate_area_scene(quest, scenes):
    """Require grounded, reachable client interaction points in the approved scene.

    Args:
        quest: Parsed owning mission with an area prerequisite.
        scenes: All registered scene profiles.

    Raises:
        ValueError: A target cannot be checked on the configured public map.
    """
    prerequisite = quest.area_prerequisite
    scene = scenes.get(prerequisite.scene_class)
    if (
        scene is None
        or (
            not scene.arrival_only
            if quest.remote_arrival_report or quest.area_in_arrival
            else not scene.supports_public_return
        )
        or not scene.require_ground_contact
        or any(not scene.reaches_objective(area.position, area) for area in prerequisite.areas)
    ):
        raise ValueError(
            "A remote arrival area requires checked points in its private scene"
            if quest.remote_arrival_report or quest.area_in_arrival
            else "An area prerequisite requires checked points on a public scene"
        )


def validate_transfer_scene(quest, scenes):
    """Require a real source and delivery NPC along a checked scene transfer.

    Args:
        quest: Parsed public delivery or profession transfer mission.
        scenes: All registered scene profiles.

    Raises:
        ValueError: The source, ordinary destination or contacts are invalid.
    """
    source = scenes.get(quest.npc.scene_class)
    destination = scenes.get(quest.scene_class)
    if (
        source is None
        or not (source.supports_public_return if quest.public_transfer else source.arrival_only)
        or destination is None
        or not destination.supports_public_return
        or not destination.accepts_entry_position(destination.spawn, destination.ground_profile)
    ):
        raise ValueError("A mission transfer requires a compatible source and an ordinary destination")
    for scene, contact in ((source, quest.npc), (destination, quest.turn_in_npc)):
        if not any(
            actor.data_id == contact.data_id
            and contact.area.same_column(actor.position)
            and scene.reaches_objective(actor.position, contact.area)
            for actor in scene.npcs
        ):
            raise ValueError("A mission transfer requires an actor at each mission contact")


def register_copy_route(quest, scenes, scripted_quests, leave_positions):
    """Validate a mission copy and register its scene-specific return and events.

    A personal room is reused by different assignments. Each return belongs
    to the accepted assignment and must not replace the room's default exit.

    Args:
        quest: Parsed mission profile.
        scenes: Registered scenes by class ID.
        scripted_quests: Scene owners of scripted events, updated on success.
        leave_positions: Configured ordinary copy exits, updated on success.

    Raises:
        ValueError: A copy route, event actor or return position is incompatible.
    """
    if quest.copy_scene is None:
        return
    copy = quest.copy_scene
    source = scenes.get(quest.copy_source_scene_class)
    destination = scenes.get(copy.scene_class)
    if (
        source is None
        or destination is None
        or source is destination
        or not source.require_ground_contact
        or not destination.require_ground_contact
        or (quest.npc is not None and not source.accepts_saved_position(quest.npc.area.position, source.ground_profile))
    ):
        raise ValueError("Mission copy scene requires a registered route with checked ground at both ends")
    if quest.turn_in_on_return and (
        not source.supports_public_return
        or source.arrival_only
        or destination.requires_solo_admission
        or destination.copy_deadline is not None
        or (copy.events or len(copy.defeat_targets) > 1)
        and not destination.personal_copy
        or not source.accepts_entry_position(copy.return_position, source.ground_profile)
        or not source.reaches_objective(copy.return_position, quest.npc.area)
        or not (
            source.ground.on_surface(copy.return_position)
            or source.ground_mesh is not None
            and source.ground_mesh.supports(source.ground, copy.return_position, copy.return_position)
        )
    ):
        raise ValueError("Automatic return turn-in requires a checked public return to its source NPC")
    if copy.entry_area is not None:
        if destination.requires_solo_admission:
            raise ValueError("A solo challenge cannot use a mission copy entry_area")
        if not source.accepts_saved_position(copy.entry_area.position, source.ground_profile):
            raise ValueError("Mission copy entry_area requires checked ground in its source scene")
    if copy.enroll_on_solo_admission and (
        not destination.requires_solo_admission or destination.exit_to != source.class_id
    ):
        raise ValueError("Solo enrollment requires the registered admission route")
    if destination.requires_solo_admission and copy.events:
        raise ValueError("A solo challenge cannot start a scripted mission copy")
    if destination.extra_lines or destination.arrival_only:
        raise ValueError("A mission copy cannot have public lines or use a private arrival scene")
    if quest.repeat_daily and quest.paired_mission_id is None and not destination.personal_copy:
        raise ValueError("A daily copy objective requires a personal instance")
    if copy.production is not None and not destination.personal_copy:
        raise ValueError("Mission production requires a personal copy")
    checked_events = copy.events and all(event.interaction is not None for event in copy.events)
    if (copy.auto_report_events or any(event.request[0] == SINGLE_INTERACT for event in copy.events)) and (
        not checked_events or not destination.personal_copy
    ):
        raise ValueError("Copy gestures and automatic event reports require checked personal stations")
    if (
        any(event.seconds or event.wardrobe or event.consume_item is not None for event in copy.events)
        and not destination.personal_copy
    ):
        raise ValueError("Timed copy actions and item interactions require a personal instance")
    if destination.personal_copy and (
        not (copy.production is not None or copy.defeat_targets and not copy.events or checked_events)
        or quest.start_professions
    ):
        raise ValueError("A personal copy requires a separately accepted battle or checked event")
    if copy.target_groups and not destination.personal_copy:
        raise ValueError("Copy target groups require a personal mission copy")
    if copy.encounter is not None and not destination.personal_copy:
        raise ValueError("A timed encounter requires a personal mission copy")
    if destination.practice_recovery:
        raise ValueError("Practice recovery cannot be used in a mission copy")
    if destination.practice_flight is not None:
        raise ValueError("Practice flight cannot be used in a mission copy")
    if copy.events:
        npc_ids = {npc.server_id for npc in destination.npcs}
        event_npcs = {npc_id for event in copy.events for npc_id in event.npc_ids}
        if (
            copy.scene_class in scripted_quests
            and not destination.personal_copy
            or destination.exit_to != source.class_id
            or destination.environment_id is None
            or event_npcs - npc_ids
            or not source.accepts_saved_position(copy.return_position, source.ground_profile)
        ):
            raise ValueError("Scripted mission copy requires a unique route, environment and checked return")
        if copy.transient_mount is not None and not destination.accepts_saved_position(
            copy.transient_mount.position, destination.ground_profile
        ):
            raise ValueError("A transient copy mount requires a checked position in the destination")
        if any(
            event.interaction is not None
            and not destination.accepts_saved_position(event.interaction.position, destination.ground_profile)
            for event in copy.events
        ):
            raise ValueError("A copy interaction requires a checked position in the destination")
        if copy.scene_class in leave_positions:
            raise ValueError("A scripted copy scene already has a configured leave route")
        scripted_quests.setdefault(copy.scene_class, []).append(quest)
    elif copy.return_position is not None:
        if destination.exit_to != source.class_id or not source.accepts_saved_position(
            copy.return_position, source.ground_profile
        ):
            raise ValueError("Mission copy requires a checked return position in its exit scene")
        if destination.personal_copy:
            return
        position = leave_positions.get(copy.scene_class, copy.return_position)
        if position != copy.return_position:
            raise ValueError("A copy scene requires a single configured leave position")
        if copy.scene_class in scripted_quests:
            raise ValueError("A scripted copy scene already has a configured leave route")
        leave_positions[copy.scene_class] = copy.return_position


def parse_copy_events(config, mission_id):
    """Parse ordered copy events, interactions and optional passage blockers.

    Args:
        config: Authored event list in progression order.
        mission_id: Mission identified by the interaction request.

    Returns:
        Parsed events with exact client message bodies and optional blockers.

    Raises:
        ValueError: An event or passage blocker has an invalid profile.
    """
    if not isinstance(config, list) or not config:
        raise ValueError("A scripted mission copy requires ordered events")
    events = []
    requests = set()
    interactions = []
    for event in config:
        if (
            not isinstance(event, dict)
            or len(keys := event.keys() - {"npcs", "closed_passage", "recipe", "consume_item", "gesture", "wardrobe"})
            != 1
        ):
            raise ValueError("A mission copy event requires one story, cutscene, trigger or interaction")
        (kind,) = keys
        if kind != "interaction" and kind not in COPY_SCENE_EVENTS:
            raise ValueError("Unknown mission copy event")
        npc_ids = event.get("npcs", [])
        if (
            not isinstance(npc_ids, list)
            or not all(map(positive_item_integer, npc_ids))
            or len(set(npc_ids)) != len(npc_ids)
        ):
            raise ValueError("Invalid mission copy event NPC IDs")
        passage = None
        if "closed_passage" in event:
            blocker = event["closed_passage"]
            if not isinstance(blocker, dict) or blocker.keys() != {"position", "radius"}:
                raise ValueError("A closed copy passage requires a position and radius")
            passage = parse_area(blocker["position"], blocker["radius"])
        interaction = None
        recipe = None
        consume_item = None
        wardrobe = ()
        if "wardrobe" in event:
            options = event["wardrobe"]
            if (
                kind != "interaction"
                or len(config) != 1
                or event.keys() & {"consume_item", "recipe", "gesture"}
                or not isinstance(options, list)
                or len(options) != 2
                or any(
                    not isinstance(option, dict)
                    or option.keys() != {"fashion_id", "visual_id"}
                    or not all(map(positive_item_integer, option.values()))
                    for option in options
                )
                or any(options[0][key] == options[1][key] for key in ("fashion_id", "visual_id"))
            ):
                raise ValueError("A makeover requires one interaction and two distinct wardrobe looks")
            wardrobe = tuple((option["fashion_id"], option["visual_id"]) for option in options)
        gesture = event.get("gesture")
        if "gesture" in event and (
            kind != "interaction" or not positive_item_integer(gesture) or event.keys() & {"consume_item", "recipe"}
        ):
            raise ValueError("A copy gesture requires its own interaction area and positive action ID")
        if "consume_item" in event:
            if kind != "interaction" or "recipe" in event:
                raise ValueError("A copy item use requires an independent interaction area")
            consume_item = ItemAmount.model_validate(event["consume_item"])
        if "recipe" in event:
            if kind != "interaction" or len(config) != 1:
                raise ValueError("A production copy requires one interaction event")
            recipe = parse_combine_recipe(event["recipe"])
            if recipe.second_material is not None:
                raise ValueError("Mission production uses one material type")
        if kind == "interaction":
            area = event[kind]
            if not isinstance(area, dict) or area.keys() - {"seconds"} != {"position", "radius"}:
                raise ValueError("A copy interaction requires a position and radius")
            interaction = parse_area(area["position"], area["radius"])
            if "seconds" in area:
                seconds = area["seconds"]
                if type(seconds) is not int or not 1 <= seconds <= 60 or recipe or consume_item or gesture:
                    raise ValueError("A timed copy interaction requires a short independent action")
                interaction = AreaTarget(interaction.position, interaction.radius, seconds)
            if any(
                dist(interaction.position, other.position) < interaction.radius + other.radius for other in interactions
            ):
                raise ValueError("Mission copy interactions must have separate areas")
            interactions.append(interaction)
            request_id, token = (MISSION_STATE_REQUEST, mission_id) if gesture is None else (SINGLE_INTERACT, gesture)
            request, start = (request_id, command_type(request_id)(f1=token).SerializeToString()), None
        else:
            values = event[kind] if kind == "trigger" else [event[kind]]
            count = 2 if kind == "trigger" else 1
            if not isinstance(values, list) or len(values) != count or not all(map(positive_item_integer, values)):
                raise ValueError("Invalid mission copy event values")
            request_id, start_id = COPY_SCENE_EVENTS[kind]
            body = command_type(request_id)(f1=values[0])
            if count == 2:
                body.f2 = values[1]
            request = request_id, body.SerializeToString()
            start = (
                (start_id, command_type(start_id)(f1=values[0]).SerializeToString()) if start_id is not None else None
            )
            if request in requests:
                raise ValueError("Duplicate mission copy event request")
            requests.add(request)
        events.append(
            MissionCopyEvent(request, start, tuple(npc_ids), passage, interaction, recipe, consume_item, wardrobe)
        )
    return tuple(events)


def parse_copy_mount(config):
    identifiers = {"mount_id", "fashion_id", "impact_id", "buff_id", "notice_event", "fashion_lifetime_seconds"}
    if (
        not isinstance(config, dict)
        or config.keys() != identifiers | {"position", "facing"}
        or not all(positive_item_integer(config[key]) for key in identifiers)
    ):
        raise ValueError("Invalid transient copy mount metadata")
    facing = config["facing"]
    if type(facing) not in (int, float) or not -1e7 <= facing <= 1e7:
        raise ValueError("Invalid transient copy mount facing")
    return MissionCopyMount(**(config | {"position": parse_area(config["position"], 1).position}))


def valid_profession(value):
    """Include profession zero while excluding booleans and out-of-range identifiers."""
    return type(value) is int and 0 <= value < 2**31


def parse_profession_admission(values):
    """Validate the single or grouped profession restriction in a mission route.

    Args:
        values: Runtime copy or client acceptance settings.

    Returns:
        The scalar profession or a tuple of distinct allowed professions.

    Raises:
        ValueError: No valid independent restriction is configured.
    """
    fields = values.keys() & {"profession", "professions"}
    if fields == {"profession"} and valid_profession(values["profession"]):
        return values["profession"], ()
    if fields == {"professions"}:
        professions = values["professions"]
        if (
            isinstance(professions, list)
            and professions
            and all(map(valid_profession, professions))
            and len(professions) == len(set(professions))
        ):
            return None, tuple(professions)
    raise ValueError("Mission admission requires one valid profession restriction")


def parse_entry_bundle(config):
    """Check a nonempty collection of distinct mission entry items.

    Args:
        config: Entry payment or grant with item IDs and quantities.

    Returns:
        Inventory entries ready for a single acceptance transaction.

    Raises:
        ValueError: A quantity, item ID or duplicate is invalid.
    """
    if (
        not isinstance(config, list)
        or not config
        or not all(
            isinstance(item, dict)
            and item.keys() == {"item_id", "quantity"}
            and all(map(positive_item_integer, item.values()))
            for item in config
        )
    ):
        raise ValueError("Mission entry items require positive item_id and quantity")
    result = tuple((item["item_id"], item["quantity"]) for item in config)
    if len({key for key, _ in result}) != len(result):
        raise ValueError("Mission entry items require distinct item IDs")
    return result


def parse_mission(profile, previous_mission_id):
    """Validate and parse one mission profile.

    Scripted copies need an explicit return position for their final event.
    A client-accepted copy also uses this position when the role leaves early,
    because there is no acceptance NPC. A regular copy can specify a
    return position for its Leave action. A scripted copy can announce a first
    event that has a start message as soon as the server assigns the scene.
    A prerequisite_any_of list replaces the single or default predecessor.
    A profession transfer uses different acceptance and delivery scenes.
    Checked movement checkpoints finish in a private route. A legacy report
    prerequisite only applies to records already present in the role's history.

    Args:
        profile: Mission configuration loaded from the server profile.
        previous_mission_id: Default prerequisite for this mission.

    Returns:
        The parsed mission and its admission, objectives, and rewards.

    Raises:
        ValueError: The profile is inconsistent or uses unsupported settings.
    """
    optional = {
        "access",
        "experience",
        "items",
        "entry_items",
        "entry_cost",
        "timer_item",
        "profession_items",
        "turn_in_npc",
        "move_recipient",
        "temporary_report",
        "report_at_temporary_contact",
        "silver",
        "prerequisite_id",
        "prerequisite_any_of",
        "legacy_predecessor_id",
        "trade_prerequisite",
        "airbus_prerequisite",
        "excluded_missions",
        "auto_accept_next",
        "start_professions",
        "title_id",
        "client_accept",
        "can_abandon",
        "repeat_daily",
        "paired_mission_id",
        "offer_window",
        "skill_soul",
        "unlock_function",
        "unlock_function_min_level",
        "turn_in_on_interaction",
        "turn_in_on_move",
        "accept_in_arrival",
        "arrival_route",
        "exclusive_arrival",
        "revisit_arrival",
        "turn_in_on_public_move",
        "public_walk_scene",
        "turn_in_on_defeat",
        "trail",
        "turn_in_on_return",
        "arrival_report",
        "transfer_profession",
        "public_transfer",
        "pickup_prerequisite",
        "pickup_chain",
        "legacy_admission",
        "area_prerequisite",
        "area_in_arrival",
        "auto_report_stations",
        "refinement_prerequisite",
        "choice_prerequisite",
        "choice_alternative",
        "merge_choices",
        "enter_scene_on_turn_in",
        "personal_level_report",
    }
    if not isinstance(profile, dict) or profile.keys() - optional != {"scene_class", "mission_id", "npc", "action"}:
        raise ValueError("A mission requires scene_class, mission_id, npc and action")
    scene_class, mission_id = profile["scene_class"], profile["mission_id"]
    alternatives = profile.get("prerequisite_any_of", [])
    if "prerequisite_any_of" in profile and (
        "prerequisite_id" in profile
        or not isinstance(alternatives, list)
        or not alternatives
        or any(type(value) is not int or not 1 <= value <= MAX_MISSION_ID for value in alternatives)
        or len(alternatives) != len(set(alternatives))
    ):
        raise ValueError("Mission prerequisite alternatives require distinct mission IDs and no single prerequisite")
    prerequisite_id = profile.get("prerequisite_id", None if alternatives else previous_mission_id)
    if prerequisite_id is not None and (type(prerequisite_id) is not int or not 1 <= prerequisite_id <= MAX_MISSION_ID):
        raise ValueError("Invalid mission prerequisite ID")
    prerequisites = (prerequisite_id,) if prerequisite_id is not None else tuple(alternatives)
    excluded_missions = profile.get("excluded_missions", [])
    if (
        not isinstance(excluded_missions, list)
        or any(type(value) is not int or not 1 <= value <= MAX_MISSION_ID for value in excluded_missions)
        or len(excluded_missions) != len(set(excluded_missions))
        or any(value == mission_id or value in prerequisites for value in excluded_missions)
    ):
        raise ValueError("Invalid excluded mission IDs")
    can_abandon = profile.get("can_abandon", False)
    if type(can_abandon) is not bool:
        raise ValueError("Mission can_abandon must be a boolean")
    repeat_daily = profile.get("repeat_daily", False)
    window = Window.model_validate(profile["offer_window"]) if "offer_window" in profile else None
    paired_mission_id = profile.get("paired_mission_id")
    if paired_mission_id is not None and (
        type(paired_mission_id) is not int or not 1 <= paired_mission_id <= MAX_MISSION_ID
    ):
        raise ValueError("Invalid paired mission ID")
    if type(repeat_daily) is not bool:
        raise ValueError("Mission repeat_daily must be a boolean")
    unlock_function = profile.get("unlock_function")
    if unlock_function is not None and not positive_item_integer(unlock_function):
        raise ValueError("Invalid mission unlock function ID")
    unlock_function_min_level = profile.get("unlock_function_min_level", 1)
    if "unlock_function_min_level" in profile and (
        unlock_function is None or not positive_item_integer(unlock_function_min_level)
    ):
        raise ValueError("A minimum unlock level requires a function ID and positive level")
    action = profile["action"]
    checkpoint = None
    if isinstance(action, dict) and "movement_checkpoint" in action:
        checkpoint = parse_movement_checkpoint(action["movement_checkpoint"])
        action = {key: value for key, value in action.items() if key != "movement_checkpoint"}
        allowed = {
            "mission_id",
            "scene_class",
            "npc",
            "action",
            "prerequisite_id",
            "auto_accept_next",
            "access",
            "experience",
            "silver",
            "items",
            "skill_soul",
            "title_id",
        }
        if (
            action.keys() not in (set(), {"arrival_scene"})
            or action
            and profile["npc"] is None
            or profile["npc"] is None
            and (len(prerequisites) != 1 or "access" in profile)
            or profile["npc"] is not None
            and len(prerequisites) > 1
            or profile.keys() - allowed
        ):
            raise ValueError("A movement checkpoint requires a manual entry or one automatic predecessor")
    experience = profile.get("experience", 0)
    silver = profile.get("silver", 0)
    if type(scene_class) is not int or not 0 < scene_class < 2**31:
        raise ValueError("Invalid mission scene class")
    if type(mission_id) is not int or not 1 <= mission_id <= MAX_MISSION_ID:
        raise ValueError("Invalid mission ID")
    access = MissionAccess.parse(profile["access"], mission_id) if "access" in profile else None
    trade = TradePrerequisite.model_validate(profile["trade_prerequisite"]) if "trade_prerequisite" in profile else None
    auto_accept_next = profile.get("auto_accept_next")
    if auto_accept_next is not None and (
        type(auto_accept_next) is not int or not 1 <= auto_accept_next <= MAX_MISSION_ID
    ):
        raise ValueError("Invalid automatic follow-up ID")
    character_objective = (
        CharacterObjective.model_validate(action["character_objective"])
        if isinstance(action, dict) and action.keys() == {"character_objective"}
        else None
    )
    home_objective = (
        HomeObjective.model_validate(action["home_objective"])
        if isinstance(action, dict) and action.keys() == {"home_objective"}
        else None
    )
    arrival_objective = isinstance(action, dict) and action.keys() - {
        "entry_area",
        "return_area",
        "walk_area",
        "capture",
        "defeat_groups",
        "arrival_dialogue",
    } == {"arrival_scene"}
    arrival_dialogue = isinstance(action, dict) and "arrival_dialogue" in action
    contact_timer = isinstance(action, dict) and "interaction_contact_timer" in action
    if contact_timer and (action["interaction_contact_timer"] is not True or "interaction_seconds" not in action):
        raise ValueError("A contact-started interaction requires a checked duration")
    read_message = (
        isinstance(action, dict)
        and action.keys() - {"recover_reading_after_turn_in", "deliver_on_arrival"} == {"read_message"}
        and action["read_message"] is True
    )
    recover_reading_after_turn_in = action.get("recover_reading_after_turn_in", False) if read_message else False
    deliver_on_arrival = action.get("deliver_on_arrival", False) if read_message else False
    if type(deliver_on_arrival) is not bool:
        raise ValueError("Arrival delivery must be boolean")
    if type(recover_reading_after_turn_in) is not bool:
        raise ValueError("Reading recovery must be boolean")
    life_skill_rank = (
        LifeSkillRank.model_validate(action["life_skill_rank"])
        if isinstance(action, dict) and action.keys() == {"life_skill_rank"}
        else None
    )
    personal_level_report = profile.get("personal_level_report", False)
    if type(personal_level_report) is not bool:
        raise ValueError("A personal level report must be boolean")
    pickup_departure = arrival_objective and "pickup_prerequisite" in profile
    npc = (
        parse_mission_npc(profile["npc"], scene_class, allow_area=pickup_departure)
        if profile["npc"] is not None
        else None
    )
    if trade is not None and (
        npc is None
        or trade.mission_id in (*prerequisites, *excluded_missions, mission_id)
        or "start_professions" in profile
    ):
        raise ValueError("A trade prerequisite requires a manual NPC follow-up with a distinct terminal step")
    start_professions = profile.get("start_professions", [])
    if (
        not isinstance(start_professions, list)
        or not all(map(valid_profession, start_professions))
        or len(start_professions) != len(set(start_professions))
        or (start_professions and (npc is not None or prerequisites))
    ):
        raise ValueError(
            "An automatic starting mission requires unique professions and no acceptance NPC or prerequisite"
        )
    public_move = profile.get("turn_in_on_public_move", False)
    walk_scene = profile.get("public_walk_scene", scene_class if public_move else None)
    if "public_walk_scene" in profile and (not public_move or type(walk_scene) is not int or walk_scene <= 0):
        raise ValueError("A public walk destination requires a positive scene class and movement objective")
    turn_in_on_return = profile.get("turn_in_on_return", False)
    if type(turn_in_on_return) is not bool:
        raise ValueError("Mission turn_in_on_return must be a boolean")
    trail = parse_trail(profile["trail"]) if "trail" in profile else None
    manual_trail_report = trail is not None and trail.manual_report
    choice_trail_arrival = arrival_objective and trail is not None and "choice_prerequisite" in profile
    raw_area = profile.get("area_prerequisite")
    arrival_station_activity = (
        arrival_objective
        and profile.get("area_in_arrival") is True
        and isinstance(raw_area, dict)
        and raw_area.get("area_mission_id") == mission_id
    )
    auto_report_stations = profile.get("auto_report_stations", False)
    if type(auto_report_stations) is not bool or auto_report_stations and not arrival_station_activity:
        raise ValueError("An automatic station result requires dedicated private mission stations")
    manual_arrival_report = manual_trail_report or arrival_station_activity
    capture_report = arrival_objective and "capture" in action and "turn_in_npc" in profile
    dungeon_thresholds = ()
    dungeon_clear = isinstance(action, dict) and action.keys() == {"dungeon_thresholds"}
    grouped_arrival = arrival_objective and "defeat_groups" in action
    loot_action = action.get("loot") if isinstance(action, dict) else None
    auto_report_defeat = isinstance(loot_action, dict) and loot_action.get("auto_report") is True
    turn_in_npc = (
        None
        if (
            arrival_objective
            and not turn_in_on_return
            and not choice_trail_arrival
            and not manual_arrival_report
            and not capture_report
            and not grouped_arrival
            and not arrival_dialogue
        )
        or (read_message and not deliver_on_arrival)
        or dungeon_clear
        or personal_level_report
        or ((public_move or auto_report_defeat) and "turn_in_npc" not in profile)
        or (home_objective is not None and home_objective.operation == "visit_self" and "turn_in_npc" not in profile)
        else (
            parse_mission_npc(profile["turn_in_npc"], scene_class, allow_area=True) if "turn_in_npc" in profile else npc
        )
    )
    turn_in_on_interaction = profile.get("turn_in_on_interaction", False)
    turn_in_on_move = profile.get("turn_in_on_move", False)
    accept_in_arrival = profile.get("accept_in_arrival", False)
    turn_in_on_defeat = profile.get("turn_in_on_defeat", False)
    arrival_report = profile.get("arrival_report", False)
    if any(
        type(flag) is not bool
        for flag in (turn_in_on_move, accept_in_arrival, public_move, turn_in_on_defeat, arrival_report)
    ):
        raise ValueError("Automatic movement and defeat settings must be boolean")

    remote_arrival_report = arrival_report and turn_in_npc is not None and turn_in_npc.scene_class != scene_class
    if type(turn_in_on_interaction) is not bool:
        raise ValueError("Mission turn_in_on_interaction must be a boolean")
    arrival_scene = profile.get("enter_scene_on_turn_in")
    passage_dialogue = (
        "arrival_route" in profile
        and isinstance(action, dict)
        and action.get("speak") is True
        and turn_in_npc is not None
        and turn_in_npc.scene_class == scene_class
    )
    if "enter_scene_on_turn_in" in profile and (
        not (turn_in_on_interaction or auto_report_defeat or passage_dialogue)
        or type(arrival_scene) is not int
        or not 0 < arrival_scene < 2**31
        or arrival_scene == scene_class
    ):
        raise ValueError("enter_scene_on_turn_in requires a verified objective and a different scene")
    if not isinstance(action, dict):
        raise ValueError("Expected a mission action object")
    if personal_level_report:
        allowed = {
            "scene_class",
            "mission_id",
            "npc",
            "action",
            "prerequisite_id",
            "prerequisite_any_of",
            "auto_accept_next",
            "can_abandon",
            "experience",
            "silver",
            "skill_soul",
            "items",
            "title_id",
            "profession_items",
            "personal_level_report",
        }
        if "ready_for_ascension" in action:
            allowed.add("excluded_missions")
        if (
            action.keys() not in ({"reach_level"}, {"ready_for_ascension"})
            or npc is not None
            or not prerequisites
            or len(prerequisites) > 1
            and action.keys() != {"reach_level"}
            or can_abandon
            or profile.get("experience", 0) != 0
            or profile.keys() - allowed
        ):
            raise ValueError("A personal level report requires automatic admission and no contact or experience reward")
    capture_action = action.get("capture")
    auto_report_capture = isinstance(capture_action, dict) and capture_action.get("auto_report") is True
    survey = set(action) == {"survey"}
    airborne_survey = False
    copy_action = action.get("copy_scene")
    trial_action = copy_action.get("encounter") if isinstance(copy_action, dict) else None
    automatic_trial = isinstance(trial_action, dict) and trial_action.get("auto_report") is True
    if turn_in_npc is None and not (
        turn_in_on_interaction
        or arrival_objective
        or read_message
        or personal_level_report
        or life_skill_rank is not None
        or automatic_trial
        or dungeon_clear
        or auto_report_capture
        or auto_report_defeat
        or survey
        or turn_in_on_move
        or public_move
        or turn_in_on_defeat
        or action.keys() == {"mount_ride"}
        or checkpoint is not None
        or home_objective is not None
        or character_objective is not None
    ):
        raise ValueError("A mission requires a turn-in NPC")
    loot = None
    defeat_groups = ()
    area = None
    requires_interaction = False
    gestures = ()
    interaction_seconds = quiz_answer = None
    world_chat = False
    copy_scene = None
    guild_commission = None
    sworn_expedition = None
    activity_match = None
    guild_circle = None
    mentor_result = None
    fireworks = None
    complete_on_accept = False
    countdown_seconds = None
    wait_for_world_reset = False
    pay_silver = None
    item_operation = None
    reach_level = None
    ready_for_ascension = None
    reach_cultivation = None
    observe_sequence = ()
    cultivation_trial_id = None
    mount_ride = None
    refine_gear = None
    increase_rating = None
    speak = False
    visit_before_speech = None
    destination_on_arrival = None
    arrival_entry = None
    arrival_return_area = None
    choice = None
    choice_deltas = ((), ())
    pickup = None
    choice_notices = (0, 0)
    if arrival_objective:
        destination_on_arrival = action["arrival_scene"]
        if arrival_dialogue:
            if (
                action["arrival_dialogue"] is not True
                or action.keys() != {"arrival_scene", "arrival_dialogue"}
                or turn_in_npc is None
                or turn_in_npc.data_id is None
                or turn_in_npc.scene_class != destination_on_arrival
                or turn_in_on_return
                or turn_in_on_move
                or turn_in_on_defeat
                or arrival_report
            ):
                raise ValueError("An arrival dialogue requires a local report inside its assigned copy")
            area, speak = turn_in_npc.area, True
        if "capture" in action:
            if (
                auto_report_capture == capture_report
                or capture_report
                and turn_in_npc.scene_class != destination_on_arrival
                or npc is None
                or can_abandon
                or turn_in_on_return
                or checkpoint is not None
                or action.keys() != {"arrival_scene", "capture"}
                or profile.keys() & {"area_prerequisite", "pickup_chain", "trail"}
            ):
                raise ValueError("A private capture requires an independent arrival and a consistent report")
            pickup = actor_capture_step(action["capture"], mission_id, destination_on_arrival)
        if grouped_arrival:
            groups = DefeatGroups.model_validate({"defeat_groups": action["defeat_groups"]}).defeat_groups
            if (
                action.keys() != {"arrival_scene", "defeat_groups"}
                or "turn_in_npc" not in profile
                or turn_in_npc.data_id is None
                or turn_in_npc.scene_class != destination_on_arrival
                or npc is None
                or can_abandon
                or repeat_daily
                or turn_in_on_return
                or turn_in_on_defeat
                or checkpoint is not None
                or "trail" in profile
                or len({group.npc_data_id for group in groups}) != len(groups)
            ):
                raise ValueError(
                    "A private grouped battle requires exact distinct targets and a report inside its room"
                )
            defeat_groups = tuple(groups)
        if "walk_area" in action:
            stop = action["walk_area"]
            if (
                not turn_in_on_move
                or turn_in_on_return
                or checkpoint is not None
                or not isinstance(stop, dict)
                or stop.keys() != {"position", "radius"}
            ):
                raise ValueError("Mission walk_area requires a private movement objective")
            area = parse_area(stop["position"], stop["radius"])
        if "return_area" in action:
            departure = action["return_area"]
            if not turn_in_on_return or not isinstance(departure, dict) or departure.keys() != {"position", "radius"}:
                raise ValueError("Mission return_area requires return turn-in, a position and a radius")
            arrival_return_area = parse_area(departure["position"], departure["radius"])
        if "entry_area" in action:
            entrance = action["entry_area"]
            if not isinstance(entrance, dict) or entrance.keys() != {"position", "radius"}:
                raise ValueError("Mission arrival entry_area requires a position and radius")
            if npc is not None or can_abandon or pickup_departure:
                raise ValueError("Mission arrival entry_area requires an automatic non-abandonable route")
            arrival_entry = parse_area(entrance["position"], entrance["radius"])
        if (
            not positive_item_integer(destination_on_arrival)
            or destination_on_arrival == scene_class
            or (npc is None and arrival_entry is None)
            or (npc is not None and npc.scene_class != scene_class)
            or not prerequisites
            and checkpoint is None
            and not manual_trail_report
            or (
                "turn_in_npc" in profile
                and not (
                    turn_in_on_return
                    or manual_arrival_report
                    or capture_report
                    or grouped_arrival
                    or arrival_dialogue
                    or choice_trail_arrival
                    and npc == turn_in_npc
                )
            )
            or turn_in_on_interaction
            or "client_accept" in profile
        ):
            raise ValueError("Mission arrival requires a prerequisite, source contact and distinct destination")
    elif read_message:
        allowed = {
            "scene_class",
            "mission_id",
            "npc",
            "action",
            "prerequisite_id",
            "prerequisite_any_of",
            "auto_accept_next",
            "can_abandon",
            "experience",
            "silver",
            "skill_soul",
            "items",
            "title_id",
            "profession_items",
        }
        if deliver_on_arrival:
            allowed.update(("access", "turn_in_npc", "offer_window"))
            if access is None or prerequisites or recover_reading_after_turn_in:
                raise ValueError("An arrival letter needs its own access rule and no automatic predecessor")
            if turn_in_npc and (turn_in_npc.scene_class != scene_class or turn_in_npc.area is None):
                raise ValueError("The letter recipient must be reachable in the delivery scene")
        elif len(prerequisites) != 1:
            raise ValueError("A read-message mission requires one automatic predecessor")
        if npc is not None or can_abandon or profile.keys() - allowed:
            raise ValueError("A reading mission cannot have another contact or action")
    elif action.keys() == {"mount_ride"}:
        values = action["mount_ride"]
        if (
            not isinstance(values, dict)
            or values.keys() != {"item_id", "mount_id"}
            or not all(map(positive_item_integer, values.values()))
            or npc is not None
            or turn_in_npc is not None
            or not prerequisites
            or start_professions
            or can_abandon
            or turn_in_on_interaction
        ):
            raise ValueError("A training ride requires a token, mount and automatic predecessor")
        mount_ride = MissionMountRide(**values)
    elif action.keys() == {"loot"}:
        values = action["loot"]
        fields = {"npc_data_id", "count", "per_defeat"}
        if (
            not isinstance(values, dict)
            or values.keys() - {"auto_report", "personal_targets", "additional_npc_data_ids", "airborne"} != fields
            or not all(positive_item_integer(values[field]) for field in fields)
            or type(values.get("personal_targets", False)) is not bool
            or type(values.get("airborne", False)) is not bool
            or type(values.get("auto_report", False)) is not bool
        ):
            raise ValueError("A mission loot objective requires positive npc_data_id, count and per_defeat")
        if values.get("airborne") and not values.get("personal_targets"):
            raise ValueError("An airborne hunt requires individual targets")
        if values.get("personal_targets") and (values["per_defeat"] != 1 or turn_in_on_defeat):
            raise ValueError("An open personal defeat requires one credit per target and ordinary turn-in")
        if auto_report_defeat and (
            repeat_daily
            or not prerequisites
            or values["per_defeat"] != 1
            or turn_in_npc is not None
            or turn_in_on_defeat
            or turn_in_on_interaction
            or turn_in_on_move
        ):
            raise ValueError("Automatic field reports require a one-time hunt after a prerequisite")
        if auto_report_defeat:
            if values.get("personal_targets"):
                if npc is not None:
                    raise ValueError("A personal automatic hunt requires an automatic entry")
            elif npc is None or npc.scene_class != scene_class or arrival_scene is not None:
                raise ValueError("A shared automatic hunt requires a local contact and no scene transfer")
        kinds = values.get("additional_npc_data_ids", [])
        if (
            not isinstance(kinds, list)
            or not all(positive_item_integer(kind) for kind in kinds)
            or len(set(kinds)) != len(kinds)
            or values["npc_data_id"] in kinds
            or kinds
            and (not turn_in_on_defeat or values["count"] != 1 + len(kinds))
        ):
            raise ValueError("Distinct defeat kinds require one target of each kind in a private objective")
        loot = MissionLoot(**(values | {"additional_npc_data_ids": tuple(kinds)}))
    elif survey:
        values = action["survey"]
        if (
            not isinstance(values, dict)
            or values.keys() - {"airborne"} != {"position", "radius"}
            or type(values.get("airborne", False)) is not bool
            or npc is not None
            or turn_in_npc is not None
            or repeat_daily
            or start_professions
            or can_abandon
            or turn_in_on_move
            or public_move
            or turn_in_on_interaction
            or "client_accept" in profile
        ):
            raise ValueError("A survey requires a one-time automatic area without contacts")
        area = parse_area(values["position"], values["radius"])
        airborne_survey = values.get("airborne", False)
    elif dungeon_clear:
        thresholds = DungeonThresholds.model_validate(action).dungeon_thresholds
        if (
            not repeat_daily
            or prerequisites
            or npc is None
            or npc.data_id is None
            or "turn_in_npc" in profile
            or len({threshold.activity_id for threshold in thresholds}) != len(thresholds)
        ):
            raise ValueError("Dungeon thresholds require an independent daily offer with distinct activity results")
        dungeon_thresholds = tuple(thresholds)
    elif action.keys() == {"defeat_groups"}:
        groups = DefeatGroups.model_validate(action).defeat_groups
        if (
            repeat_daily
            or turn_in_on_defeat
            or npc is None
            or npc.scene_class != scene_class
            or turn_in_npc is None
            or turn_in_npc.scene_class != scene_class
            or len({group.npc_data_id for group in groups}) != len(groups)
        ):
            raise ValueError("A grouped defeat requires distinct targets and ordinary local acceptance and delivery")
        defeat_groups = tuple(groups)
    elif action.keys() == {"fireworks"}:
        fireworks = Fireworks.model_validate(action["fireworks"])
        if not repeat_daily or prerequisites:
            raise ValueError("A fireworks assignment requires an independent daily offer")
    elif action.keys() == {"mentor_result"}:
        mentor_result = MentorResult.model_validate(action["mentor_result"])
        if not repeat_daily or prerequisites:
            raise ValueError("A mentor result requires an independent daily assignment")
    elif life_skill_rank is not None:
        if npc is not None or turn_in_npc is not None or repeat_daily or can_abandon or len(prerequisites) != 1:
            raise ValueError("A life skill guide requires one predecessor and personal acceptance")
    elif action.keys() == {"sworn_expedition"}:
        sworn_expedition = SwornExpedition.model_validate(action["sworn_expedition"])
        if npc is None or turn_in_npc is None or repeat_daily or turn_in_on_interaction or start_professions:
            raise ValueError("A sworn expedition requires a personal acceptance and manual report")
    elif action.keys() == {"activity_match"}:
        activity_match = ActivityMatch.model_validate(action["activity_match"])
        if npc is None or turn_in_npc is None or repeat_daily or turn_in_on_interaction or start_professions:
            raise ValueError("An activity match requires a public contact and ordinary report")
    elif action.keys() == {"guild_circle"}:
        guild_circle = GuildCircle.model_validate(action["guild_circle"])
        if repeat_daily or prerequisites or npc is None or npc.scene_class != scene_class:
            raise ValueError("A guild circle requires a one-time introduction at its base contact")
    elif action.keys() == {"guild_commission"}:
        guild_commission = CommissionEncounter.model_validate(action["guild_commission"])
        if not repeat_daily or prerequisites or scene_class == guild_commission.scene_class:
            raise ValueError("A guild commission requires an independent daily assignment on its base")
    elif action.keys() == {"copy_scene"}:
        values = action["copy_scene"]
        optional_copy_fields = {
            "defeat_targets",
            "target_groups",
            "events",
            "return_position",
            "transient_mount",
            "announce_first_event_on_assignment",
            "auto_report_events",
            "block_while_counter_buff_active",
            "victory_exit_seconds",
            "time_limit_seconds",
            "encounter",
            "enter_on_accept",
            "enroll_on_solo_admission",
            "entry_area",
        }
        if not isinstance(values, dict) or values.keys() - optional_copy_fields - {"profession", "professions"} != {
            "scene_class",
            "min_level",
            "excluded_missions",
        }:
            raise ValueError("A mission copy scene requires scene_class, min_level, profession and excluded_missions")
        destination, level, excluded = (values[key] for key in ("scene_class", "min_level", "excluded_missions"))
        profession, professions = parse_profession_admission(values)
        if (
            not all(map(positive_item_integer, (destination, level)))
            or destination == scene_class
            or not isinstance(excluded, list)
            or any(type(value) is not int or not 1 <= value <= MAX_MISSION_ID for value in excluded)
            or len(excluded) != len(set(excluded))
            or {mission_id, *prerequisites}.intersection(excluded)
        ):
            raise ValueError("Invalid mission copy scene requirements")
        defeat_targets = values.get("defeat_targets", [])
        if (
            not isinstance(defeat_targets, list)
            or not all(map(positive_item_integer, defeat_targets))
            or len(defeat_targets) != len(set(defeat_targets))
        ):
            raise ValueError("Invalid mission copy scene defeat targets")
        target_groups = values.get("target_groups")
        if "target_groups" in values and (
            not isinstance(target_groups, list)
            or not 1 <= len(target_groups) <= 3
            or any(
                not isinstance(group, list) or not group or not all(map(positive_item_integer, group))
                for group in target_groups
            )
            or Counter(actor for group in target_groups for actor in group) != Counter(defeat_targets)
            or values.keys() & {"encounter", "events"}
            and len(target_groups) != 1
        ):
            raise ValueError("Copy target groups require an exact partition of the defeat roster")
        events = parse_copy_events(values["events"], mission_id) if "events" in values else ()
        auto_report_events = values.get("auto_report_events", False)
        if (
            type(auto_report_events) is not bool
            or auto_report_events
            and (not events or defeat_targets or turn_in_npc is None or turn_in_npc.scene_class != scene_class)
        ):
            raise ValueError("An automatic copy event report requires a local recipient and events without combat")
        if events and events[0].recipe is not None and defeat_targets:
            raise ValueError("A production copy completes on the recipe instead of a battle")
        encounter = Encounter.model_validate(values["encounter"]) if "encounter" in values else None
        if encounter is not None and (
            not defeat_targets
            or events
            or "time_limit_seconds" in values
            or "return_position" not in values
            or repeat_daily
            or (encounter.protected_actor in defeat_targets)
            or encounter.goal == "bout"
            and (len(defeat_targets) != 1 or values.get("enter_on_accept", True))
        ):
            raise ValueError("A timed encounter needs combatants and an explicit return")
        enter_on_accept = values.get("enter_on_accept", bool(events or (encounter and npc is not None)))
        if type(enter_on_accept) is not bool or (enter_on_accept and not (events or encounter)):
            raise ValueError("Immediate mission copy entry requires a scripted event or timed encounter")
        enroll_on_solo_admission = values.get("enroll_on_solo_admission", False)
        if (
            type(enroll_on_solo_admission) is not bool
            or enroll_on_solo_admission
            and (
                npc is not None
                or not prerequisites
                or repeat_daily
                or events
                or not defeat_targets
                or "client_accept" in profile
                or access is not None
            )
        ):
            raise ValueError("Solo enrollment requires a prior mission and a private defeat roster")
        entry_area = None
        if "entry_area" in values:
            entrance = values["entry_area"]
            if not isinstance(entrance, dict) or entrance.keys() != {"position", "radius"}:
                raise ValueError("Mission copy entry_area requires a position and radius")
            automatic = npc is None and bool(prerequisites)
            daily_trial = repeat_daily and npc is not None and bool(defeat_targets) and not events
            makeover = npc is not None and bool(events and events[0].wardrobe)
            if "client_accept" in profile or enter_on_accept or not (automatic or daily_trial or makeover):
                raise ValueError(
                    "Mission copy entry_area requires an automatic predecessor and delayed admission "
                    "or a delayed daily trial or wardrobe event"
                )
            entry_area = parse_area(entrance["position"], entrance["radius"])
        if events and "return_position" not in values:
            raise ValueError("Scripted mission copies require a return position")
        if set(defeat_targets).intersection(npc_id for event in events for npc_id in event.npc_ids):
            raise ValueError("A scripted mission copy's final battle targets must follow its events")
        announce_first = values.get("announce_first_event_on_assignment", False)
        if type(announce_first) is not bool or (announce_first and (not events or events[0].start is None)):
            raise ValueError("Early announcement requires a boolean setting and a first event with a start message")
        block_while_counter_buff_active = values.get("block_while_counter_buff_active", False)
        if type(block_while_counter_buff_active) is not bool:
            raise ValueError("Mission copy block_while_counter_buff_active must be a boolean")
        return_position = parse_area(values["return_position"], 1).position if "return_position" in values else None
        transient_mount = parse_copy_mount(values["transient_mount"]) if "transient_mount" in values else None
        if transient_mount is not None and not events:
            raise ValueError("A transient mount requires scripted mission copy events")
        limit = values.get("time_limit_seconds")
        if "time_limit_seconds" in values and (
            not positive_item_integer(limit) or not events or defeat_targets or announce_first or transient_mount
        ):
            raise ValueError("A timed story requires events without early announcements, mounts or battle targets")
        victory_exit = values.get("victory_exit_seconds")
        if victory_exit is not None and (
            type(victory_exit) is not int or not 1 <= victory_exit <= 60 or not events or not defeat_targets
        ):
            raise ValueError("A victory exit delay requires scripted events and final battle targets")
        copy_scene = MissionCopyScene(
            destination,
            level,
            profession,
            tuple(excluded),
            defeat_targets=tuple(defeat_targets),
            target_groups=tuple(tuple(group) for group in target_groups or ()),
            events=events,
            return_position=return_position,
            transient_mount=transient_mount,
            announce_first_event_on_assignment=announce_first,
            block_while_counter_buff_active=block_while_counter_buff_active,
            victory_exit_seconds=victory_exit,
            time_limit_seconds=limit,
            encounter=encounter,
            enter_on_accept=enter_on_accept,
            enroll_on_solo_admission=enroll_on_solo_admission,
            entry_area=entry_area,
            professions=professions,
            auto_report_events=auto_report_events,
        )
    elif action.keys() == {"complete_on_accept"} and action["complete_on_accept"] is True:
        complete_on_accept = True
    elif action.keys() - {"visit_before_speech"} == {"speak"} and action["speak"] is True:
        if turn_in_npc is None or turn_in_npc.data_id is None or turn_in_npc.scene_class != scene_class:
            raise ValueError("A speaking objective requires a local delivery NPC")
        area = turn_in_npc.area
        speak = True
        if "visit_before_speech" in action:
            visit = action["visit_before_speech"]
            if (
                not prerequisites
                or npc is not None
                and npc.scene_class != scene_class
                or not isinstance(visit, dict)
                or visit.keys() != {"position", "radius"}
            ):
                raise ValueError("A speaking waypoint requires a local route after a prerequisite and a valid area")
            visit_before_speech = parse_area(visit["position"], visit["radius"])
    elif action.keys() == {"choose_branch"}:
        branches = ChoiceBranches.model_validate(action["choose_branch"])
        if (
            mission_id in branches.successors
            or npc is None
            or npc != turn_in_npc
            or npc.scene_class != scene_class
            or npc.data_id is None
            or auto_accept_next is not None
            or turn_in_on_interaction
            or "pickup_prerequisite" in profile
        ):
            raise ValueError("A local branch choice requires configured successors and one manual NPC contact")
        choice = branches.successors
        choice_deltas = tuple(branches.left_deltas or ()), tuple(branches.right_deltas or ())
        if branches.notice_ids is not None:
            left_notice, right_notice = branches.notice_ids
            choice_notices = left_notice, right_notice
    elif action.keys() == {"capture"}:
        if (
            not prerequisites
            or can_abandon
            or (auto_report_capture and (npc is not None or turn_in_npc is not None or repeat_daily))
            or (not auto_report_capture and (npc is None or npc.scene_class != scene_class or turn_in_npc != npc))
            or profile.keys() & {"client_accept", "pickup_prerequisite", "area_prerequisite"}
        ):
            raise ValueError("A capture requires a prior report and a consistent delivery mode")
        pickup = actor_capture_step(action["capture"], mission_id, scene_class)
    elif action.keys() == {"increase_rating"}:
        increase_rating = action["increase_rating"]
        if (
            type(increase_rating) is not int
            or not 0 < increase_rating < 2**31
            or npc is None
            or npc.scene_class != scene_class
            or turn_in_npc != npc
            or repeat_daily
            or can_abandon
            or turn_in_on_interaction
        ):
            raise ValueError("A rating increase requires a positive gain and one persistent manual NPC lesson")
    elif action.keys() == {"refine_gear"}:
        values = action["refine_gear"]
        if (
            not isinstance(values, dict)
            or values.keys() - {"require_inputs", "grant_mission_id", "equipped_slots"} != {"item_ids", "level"}
            or not isinstance(values["item_ids"], list)
            or not values["item_ids"]
            or not all(map(positive_item_integer, values["item_ids"]))
            or len(set(values["item_ids"])) != len(values["item_ids"])
            or not positive_item_integer(values["level"])
        ):
            raise ValueError("A refinement objective requires distinct item IDs and a positive rank")
        grant_id = values.get("grant_mission_id")
        require_inputs = values.get("require_inputs", False)
        slots = values.get("equipped_slots")
        if (
            type(require_inputs) is not bool
            or grant_id is not None
            and (type(grant_id) is not int or not 1 <= grant_id <= MAX_MISSION_ID)
            or slots is not None
            and (
                not isinstance(slots, list)
                or not slots
                or any(type(slot) is not int or not 0 <= slot < 2**31 for slot in slots)
                or len(set(slots)) != len(slots)
            )
        ):
            raise ValueError("Invalid refinement objective supply requirements")
        refine_gear = MissionRefineGear(
            tuple(values["item_ids"]), values["level"], grant_id, require_inputs, tuple(slots or ())
        )
    elif action.keys() == {"reach_level"}:
        reach_level = action["reach_level"]
        if not positive_item_integer(reach_level):
            raise ValueError("A mission level objective requires a positive level")
    elif action.keys() == {"ready_for_ascension"}:
        ready_for_ascension = action["ready_for_ascension"]
        if not personal_level_report or not positive_item_integer(ready_for_ascension):
            raise ValueError("A personal ascension report requires a positive boundary")
    elif action.keys() - {"cultivation_trial_id"} == {"reach_cultivation"}:
        reach_cultivation = action["reach_cultivation"]
        cultivation_trial_id = action.get("cultivation_trial_id")
        if "cultivation_trial_id" in action and (
            type(cultivation_trial_id) is not int or not 1 <= cultivation_trial_id <= MAX_MISSION_ID
        ):
            raise ValueError("Invalid cultivation trial mission ID")
        if (
            not positive_item_integer(reach_cultivation)
            or npc is None
            or npc != turn_in_npc
            or npc.data_id is None
            or npc.scene_class != scene_class
            or experience != 0
            or turn_in_on_interaction
        ):
            raise ValueError("A cultivation report requires a positive rank, one NPC and no experience reward")
    elif action.keys() == {"pay_silver"}:
        pay_silver = action["pay_silver"]
        if (
            type(pay_silver) is not int
            or not 0 < pay_silver <= MAX_BALANCE
            or silver != 0
            or turn_in_npc is None
            or turn_in_npc.data_id is None
        ):
            raise ValueError("A mission fee requires positive silver, an NPC and no silver reward")
    elif character_objective is not None:
        if start_professions or turn_in_on_interaction or repeat_daily:
            raise ValueError("A character objective requires a confirmed persisted action and a manual report")
    elif home_objective is not None:
        if start_professions or turn_in_on_interaction or can_abandon:
            raise ValueError("A home objective requires a confirmed native action and a manual report")
    elif action.keys() == {"item_operation"}:
        item_operation = ItemOperationTarget.model_validate(action["item_operation"])
        if (item_operation.kind == "deliver" or item_operation.payment is not None) and (
            turn_in_npc is None
            or turn_in_npc.data_id != item_operation.source_id
            or item_operation.scene_class not in (None, turn_in_npc.scene_class)
            or turn_in_on_interaction
        ):
            raise ValueError("An NPC item operation requires manual turn-in at the configured recipient")
        if item_operation.has_entry and (
            npc is None
            or can_abandon
            or start_professions
            or profile.get("client_accept") is not None
            or profile.get("choice_prerequisite") is not None
            and not item_operation.issue_at_accept
        ):
            raise ValueError("An NPC item grant requires a non-abandonable manual quest")
    elif action.keys() == {"countdown_seconds"}:
        countdown_seconds = action["countdown_seconds"]
        if not positive_item_integer(countdown_seconds):
            raise ValueError("A mission countdown requires a positive duration in seconds")
    elif action.keys() == {"observe_sequence"}:
        areas = action["observe_sequence"]
        if (
            not isinstance(areas, list)
            or not 2 <= len(areas) <= 3
            or can_abandon
            or npc is None
            or npc.data_id is None
            or npc.scene_class != scene_class
            or turn_in_npc is None
            or turn_in_npc.data_id is None
            or turn_in_npc.scene_class != scene_class
        ):
            raise ValueError("An observation sequence requires local contacts, two or three stages and no abandonment")
        observe_sequence = parse_area_targets(areas)
        if any(not area.seconds for area in observe_sequence):
            raise ValueError("Every observation stage requires a positive duration")
    elif checkpoint is not None and not action:
        area = None
    elif action.keys() == {"next_world_reset"} and action["next_world_reset"] is True:
        wait_for_world_reset = True
    else:
        native_proofs = action.keys() & {"gestures", "interaction_seconds", "quiz_answer", "world_chat"}
        if action.keys() - native_proofs - {
            "requires_interaction",
            "allow_npc_talk",
            "interaction_contact_timer",
        } != {"position", "radius"}:
            raise ValueError("A mission action requires position and radius")
        area = parse_area(action["position"], action["radius"])
        requires_interaction = action.get("requires_interaction", False)
        if type(requires_interaction) is not bool:
            raise ValueError("Mission requires_interaction must be a boolean")
        if native_proofs and (
            len(native_proofs) != 1 or not requires_interaction or action.get("allow_npc_talk", False)
        ):
            raise ValueError("A local action needs exactly one explicit proof and no speaking shortcut")
        if "interaction_seconds" in native_proofs:
            interaction_seconds = action["interaction_seconds"]
            if type(interaction_seconds) not in (int, float) or not 0 < interaction_seconds <= 180:
                raise ValueError("A timed interaction requires a positive bounded duration")
        if "quiz_answer" in native_proofs:
            quiz_answer = action["quiz_answer"]
            if type(quiz_answer) is not int or not 0 <= quiz_answer <= 4:
                raise ValueError("A quiz requires a supported answer index")
        if "world_chat" in native_proofs:
            if action["world_chat"] is not True:
                raise ValueError("A chat objective requires an actual World text message")
            world_chat = True
        if "gestures" in action:
            values = action["gestures"]
            if (
                not requires_interaction
                or action.get("allow_npc_talk", False)
                or not isinstance(values, list)
                or not values
                or any(type(value) is not int or not 0 < value < 2**31 for value in values)
                or len(values) != len(set(values))
            ):
                raise ValueError("A gesture objective requires its own interaction and distinct positive IDs")
            gestures = tuple(values)
    move_recipient = profile.get("move_recipient", False)
    if (
        type(move_recipient) is not bool
        or move_recipient
        and (
            npc is None
            or turn_in_npc is None
            or turn_in_npc.data_id is None
            or npc.scene_class != scene_class
            or turn_in_npc.scene_class != scene_class
            or area is None
            or copy_scene
            or turn_in_on_interaction
            or start_professions
            or profile.get("client_accept")
        )
    ):
        raise ValueError("A relocated contact requires a local route between two NPCs")
    legacy_predecessor_id = profile.get("legacy_predecessor_id")
    if "legacy_predecessor_id" in profile and (
        type(legacy_predecessor_id) is not int
        or not 1 <= legacy_predecessor_id <= MAX_MISSION_ID
        or legacy_predecessor_id in (*prerequisites, *excluded_missions, mission_id)
        or not speak
        or len(prerequisites) != 1
        or repeat_daily
    ):
        raise ValueError("A legacy prerequisite requires a one-time report and a separate predecessor")
    allow_npc_talk = action.get("allow_npc_talk", False)
    if type(allow_npc_talk) is not bool or (
        allow_npc_talk
        and (
            requires_interaction
            or npc is None
            or npc != turn_in_npc
            or npc.scene_class != scene_class
            or npc.area.position != area.position
        )
    ):
        raise ValueError("A dialogue objective requires a single matching ground contact")
    private_trail_dialogue = manual_trail_report and "arrival_route" in profile
    if manual_trail_report and (
        not (arrival_objective or private_trail_dialogue)
        or npc is None
        or turn_in_npc is None
        or turn_in_npc.data_id is None
        or turn_in_npc.scene_class != scene_class
    ):
        raise ValueError("A manual trail result requires a local report in the approved scene")
    if trail is not None and (
        not (turn_in_on_move or public_move or arrival_objective)
        or not arrival_objective
        and (area is None or trail.positions[-1] != area.position or trail.radius != area.radius)
        or turn_in_on_return
        or repeat_daily
    ):
        raise ValueError("A trail requires a matching one-time walking objective")
    if turn_in_on_move and (
        area is None
        or requires_interaction
        or turn_in_on_interaction
        or (npc is not None and not (arrival_objective or private_trail_dialogue))
        or (turn_in_npc is not None and turn_in_npc.scene_class != scene_class)
        or not prerequisites
        or (can_abandon and not accept_in_arrival)
        or "client_accept" in profile
    ):
        raise ValueError("A private walking mission requires an automatic predecessor and movement objective")
    area_in_arrival = profile.get("area_in_arrival", False)
    if type(area_in_arrival) is not bool or area_in_arrival and "area_prerequisite" not in profile:
        raise ValueError("A private client area requires a timed area prerequisite")
    if accept_in_arrival and (
        not (turn_in_on_move or remote_arrival_report or turn_in_on_defeat and area_in_arrival)
        or len(prerequisites) != 1
        or npc is not None
        or ("turn_in_npc" in profile and not remote_arrival_report)
        or start_professions
        or public_move
        or turn_in_on_defeat
        and not area_in_arrival
        or (arrival_report and not remote_arrival_report)
        or turn_in_on_interaction
        or action.keys() - ({"loot"} if turn_in_on_defeat else {"position", "radius", "requires_interaction"})
        or profile.keys()
        & {
            "client_accept",
            "pickup_prerequisite",
            "choice_prerequisite",
            "transfer_profession",
            "public_transfer",
            "move_recipient",
            "enter_scene_on_turn_in",
        }
    ):
        raise ValueError("A manual private walk requires one predecessor and no other contact or admission mode")
    if public_move and (
        area is None
        or action.keys() - {"position", "radius", "requires_interaction"}
        or requires_interaction
        or npc is None
        or npc.scene_class != scene_class
        or turn_in_npc is not None
        or not prerequisites
        or start_professions
        or turn_in_on_move
        or turn_in_on_defeat
        or arrival_report
        or turn_in_on_interaction
        or "client_accept" in profile
    ):
        raise ValueError("A public walking mission requires a manual local giver and movement objective")
    if arrival_report and (
        area is None
        or requires_interaction
        or npc is not None
        or turn_in_npc is None
        or turn_in_npc.data_id is None
        or (
            (not accept_in_arrival or "area_prerequisite" not in profile)
            if remote_arrival_report
            else area.position != turn_in_npc.area.position and profile.get("arrival_route") is None
        )
        or not prerequisites
        or can_abandon
        or turn_in_on_move
        or turn_in_on_defeat
        or turn_in_on_interaction
        or "client_accept" in profile
    ):
        raise ValueError(
            "A remote arrival report requires an explicitly accepted, area-gated private objective"
            if remote_arrival_report
            else "A private report requires a local recipient and automatic predecessor"
        )
    if turn_in_on_defeat and (
        loot is None
        or loot.per_defeat != 1
        or npc is not None
        or turn_in_npc is not None
        or not prerequisites
        or can_abandon
        or turn_in_on_move
        or turn_in_on_interaction
        or "client_accept" in profile
    ):
        raise ValueError("A private defeat mission requires an automatic predecessor and defeat objective")
    temporary_report = profile.get("temporary_report", False)
    if (
        type(temporary_report) is not bool
        or temporary_report
        and (
            npc is not None
            or turn_in_npc is None
            or turn_in_npc.data_id is None
            or turn_in_npc.scene_class != scene_class
            or len(prerequisites) != 1
            or area is None
            or requires_interaction
            or allow_npc_talk
            or move_recipient
            or can_abandon
            or any(
                (
                    turn_in_on_move,
                    public_move,
                    turn_in_on_defeat,
                    arrival_report,
                    accept_in_arrival,
                    turn_in_on_interaction,
                )
            )
            or profile.keys() & {"client_accept", "pickup_prerequisite", "area_prerequisite"}
        )
    ):
        raise ValueError("A temporary report requires an automatically accepted ordinary walking objective")
    report_at_temporary_contact = profile.get("report_at_temporary_contact")
    if "report_at_temporary_contact" in profile and (
        type(report_at_temporary_contact) is not int
        or not 1 <= report_at_temporary_contact <= MAX_MISSION_ID
        or copy_scene is None
        or not copy_scene.enroll_on_solo_admission
        or len(prerequisites) != 1
        or turn_in_npc is None
        or turn_in_npc.scene_class != scene_class
    ):
        raise ValueError("A temporary copy report needs solo enrollment and its predecessor's contact")
    if turn_in_on_return:
        if npc is None or npc.data_id is None or npc != turn_in_npc or npc.scene_class != scene_class or move_recipient:
            raise ValueError("Automatic return turn-in requires its source NPC")
        if destination_on_arrival is None and (
            copy_scene is None
            or not copy_scene.defeat_targets
            or copy_scene.encounter is not None
            or copy_scene.return_position is None
            or copy_scene.victory_exit_seconds is not None
            or copy_scene.time_limit_seconds is not None
            or "client_accept" in profile
        ):
            raise ValueError("Automatic return turn-in requires an untimed copy battle or a private arrival")
    if turn_in_on_interaction and not requires_interaction:
        raise ValueError("Mission turn_in_on_interaction requires an interaction objective")
    client_accept = None
    if "client_accept" in profile:
        values = profile["client_accept"]
        copy_objective = (
            copy_scene is not None
            and bool(copy_scene.events or copy_scene.defeat_targets)
            and copy_scene.return_position is not None
        )
        if (
            npc is not None
            or not prerequisites
            or not (requires_interaction or copy_objective)
            or not isinstance(values, dict)
            or values.keys() - {"profession", "professions"} != {"logic_id", "min_level"}
            or not positive_item_integer(values["logic_id"])
            or not positive_item_integer(values["min_level"])
        ):
            raise ValueError(
                "A client acceptance requires a prerequisite and an interaction or complete copy objective"
            )
        profession, professions = parse_profession_admission(values)
        client_accept = MissionClientAccept(values["logic_id"], values["min_level"], profession, professions)
    elif copy_scene is not None and npc is None and not prerequisites:
        raise ValueError("A mission copy requires an acceptance NPC, client acceptance or an automatic predecessor")
    public_transfer = profile.get("public_transfer", False)
    if (
        type(public_transfer) is not bool
        or public_transfer
        and (
            "transfer_profession" in profile
            or not speak
            or npc is None
            or npc.scene_class == scene_class
            or len(prerequisites) != 1
            or start_professions
            or client_accept is not None
            or visit_before_speech
            or move_recipient
        )
    ):
        raise ValueError("Public deliveries need one manual handoff and a remote speech objective")
    transfer_profession = profile.get("transfer_profession")
    if "transfer_profession" in profile and (
        not valid_profession(transfer_profession)
        or not speak
        or npc is None
        or npc.scene_class == scene_class
        or not prerequisites
        or can_abandon
        or start_professions
        or client_accept is not None
    ):
        raise ValueError("A profession transfer requires manual acceptance and a remote speech objective")
    arrival_pickup = ()
    if "pickup_prerequisite" in profile:
        if not prerequisites or start_professions or client_accept is not None or (npc is None and not speak):
            raise ValueError("A pickup prerequisite requires a prior mission and a manual or speaking objective")
        gate = parse_pickup_prerequisite(profile["pickup_prerequisite"])
        if pickup_departure and gate.scene_class != scene_class:
            raise ValueError("A departure requires pickup in its source scene")
        if pickup is None:
            pickup = gate
        else:
            if gate.accept_on_completion or gate.pickup_mission_id == mission_id:
                raise ValueError("An arrival capture requires a distinct public pickup prerequisite")
            arrival_pickup = (gate,)
    if (
        pickup is not None
        and pickup.accept_on_completion
        and (not speak or pickup.scene_class != scene_class or repeat_daily or access is not None)
    ):
        raise ValueError("Automatic pickup follow-up requires an ordinary speaking objective in its scene")
    pickup_chain = arrival_pickup
    if "pickup_chain" in profile:
        entries = profile["pickup_chain"]
        if (
            not isinstance(entries, list)
            or not 2 <= len(entries) <= 8
            or pickup is not None
            or npc is None
            or not prerequisites
            or repeat_daily
            or start_professions
            or client_accept is not None
            or "choice_prerequisite" in profile
            or destination_on_arrival is not None
            or transfer_profession is not None
        ):
            raise ValueError("A pickup chain requires several client stages and a manual objective")
        pickup_chain = tuple(parse_pickup_prerequisite(entry) for entry in entries)
        if any(step.accept_on_completion for step in pickup_chain):
            raise ValueError("A pickup chain cannot automatically accept its owning mission")
    legacy = None
    if "legacy_admission" in profile:
        old = profile["legacy_admission"]
        if (
            not isinstance(old, dict)
            or old.keys() - {"turn_in_npc"} != {"prerequisite_id"}
            or not positive_item_integer(old["prerequisite_id"])
            or old["prerequisite_id"] in (*prerequisites, *excluded_missions, mission_id)
            or not (
                speak
                or "turn_in_npc" not in old
                and (wait_for_world_reset or item_operation is not None and item_operation.kind == "deliver")
            )
            or not prerequisites
            or turn_in_npc is None
            or turn_in_npc.data_id is None
            or repeat_daily
            or "choice_prerequisite" in profile
            or "legacy_predecessor_id" in profile
            or profile.get("merge_choices")
        ):
            raise ValueError("Legacy admission requires a previous predecessor and an ordinary manual report")
        old_contact = parse_mission_npc(old["turn_in_npc"], scene_class) if "turn_in_npc" in old else None
        legacy = LegacyAdmission(old["prerequisite_id"], old_contact)
    area_prerequisite = None
    if "area_prerequisite" in profile:
        area_prerequisite = parse_area_prerequisite(profile["area_prerequisite"])
        if arrival_station_activity:
            local_acceptance = (
                not (trail or turn_in_on_return or can_abandon)
                and turn_in_npc is not None
                and turn_in_npc.scene_class == scene_class
                and turn_in_npc.data_id is not None
                and destination_on_arrival == area_prerequisite.scene_class
            )
        elif remote_arrival_report:
            rescue = area_prerequisite.areas[0]
            local_acceptance = (
                accept_in_arrival
                and len(area_prerequisite.areas) == 1
                and rescue.seconds > 0
                and dist(rescue.position, area.position) > rescue.radius + area.radius
            )
        elif area_in_arrival:
            local_acceptance = all(area.seconds > 0 for area in area_prerequisite.areas) and (
                (trail is not None or grouped_arrival)
                and destination_on_arrival == area_prerequisite.scene_class
                or accept_in_arrival
                and scene_class == area_prerequisite.scene_class
            )
        else:
            local_acceptance = (
                npc is not None and npc.data_id is not None and npc.scene_class == scene_class and not accept_in_arrival
            )
        if (
            len(prerequisites) != 1
            or not area_in_arrival
            and scene_class != area_prerequisite.scene_class
            or not local_acceptance
            or start_professions
            or client_accept is not None
            or pickup is not None
            or choice is not None
            or public_transfer
            or transfer_profession is not None
            or ("choice_prerequisite" in profile and (not speak or profile.get("choice_alternative")))
        ):
            raise ValueError("A client area step requires one predecessor and manual local acceptance")
    refinement_prerequisite = None
    if "refinement_prerequisite" in profile:
        value = profile["refinement_prerequisite"]
        if (
            not isinstance(value, dict)
            or value.keys() != {"client_mission_id", "grant_mission_id", "level"}
            or any(
                type(value[name]) is not int or not 1 <= value[name] <= MAX_MISSION_ID
                for name in ("client_mission_id", "grant_mission_id")
            )
            or type(value["level"]) is not int
            or value["level"] < 2
            or len(prerequisites) != 1
            or npc is None
            or start_professions
            or client_accept is not None
            or pickup is not None
            or area_prerequisite is not None
            or "choice_prerequisite" in profile
        ):
            raise ValueError("A refinement prerequisite requires one manual mission after its lesson")
        refinement_prerequisite = MissionRefinementPrerequisite(**value)
    choice_prerequisite = profile.get("choice_prerequisite")
    choice_alternative = profile.get("choice_alternative", False)
    merge_choices = profile.get("merge_choices", False)
    if type(merge_choices) is not bool:
        raise ValueError("Mission merge_choices must be a boolean")
    if merge_choices and (
        action != {"speak": True}
        or len(alternatives) < 2
        or npc is not None
        or choice_prerequisite is not None
        or choice_alternative
        or client_accept is not None
        or area_prerequisite is not None
        or start_professions
        or can_abandon
    ):
        raise ValueError("A merged choice requires one automatic speaking report after multiple menus")
    choice_copy = (
        copy_scene is not None
        and bool(copy_scene.defeat_targets)
        and not copy_scene.enter_on_accept
        and not turn_in_on_return
    )
    choice_fee = action.keys() == {"pay_silver"}
    choice_delivery = (
        item_operation is not None
        and item_operation.kind == "deliver"
        and (not item_operation.has_entry or item_operation.issue_at_accept)
    )
    choice_walk = action.keys() in ({"position", "radius"}, {"position", "radius", "requires_interaction"}) and not (
        turn_in_on_move or public_move or turn_in_on_interaction
    )
    if type(choice_alternative) is not bool or (
        choice_alternative and (choice_prerequisite is None or choice_prerequisite in prerequisites)
    ):
        raise ValueError("A choice alternative requires an independent ordinary route")
    if "choice_prerequisite" in profile and (
        type(choice_prerequisite) is not int
        or not 1 <= choice_prerequisite <= MAX_MISSION_ID
        or (not choice_alternative and prerequisites != (choice_prerequisite,))
        or not (
            speak
            or choice_copy
            or choice_fee
            or choice_walk
            or choice_delivery
            or countdown_seconds is not None
            or arrival_objective
            and trail is not None
        )
        or client_accept is not None
        or can_abandon
    ):
        raise ValueError("A selected successor requires one valid choice and a supported objective")
    if "choice_prerequisite" in profile:
        if choice_alternative or not speak or area_prerequisite is not None:
            if (
                npc is None
                or npc.scene_class != scene_class
                or npc.data_id is None
                or turn_in_npc is None
                or turn_in_npc.scene_class != scene_class
                or turn_in_npc.data_id is None
            ):
                raise ValueError("A selected successor requires its own local acceptance and report contacts")
        elif npc is not None:
            raise ValueError("An exclusive speaking successor uses its choice contact")
    airbus_prerequisite = profile.get("airbus_prerequisite")
    if "airbus_prerequisite" in profile and (
        type(airbus_prerequisite) is not int
        or not 0 <= airbus_prerequisite < 2**31
        or action != {"speak": True}
        or npc is None
        or npc != turn_in_npc
        or npc.scene_class != scene_class
        or npc.data_id is None
        or choice_prerequisite is not None
    ):
        raise ValueError("An AirBus prerequisite requires a local speaking report at the terminal scene")
    if type(experience) is not int or not 0 <= experience <= MAX_EXPERIENCE:
        raise ValueError("Invalid mission experience award")
    if type(silver) is not int or not 0 <= silver <= MAX_BALANCE:
        raise ValueError("Invalid mission silver award")
    skill_soul = profile.get("skill_soul", 0)
    if type(skill_soul) is not int or not 0 <= skill_soul < 2**31:
        raise ValueError("Invalid mission SkillSoul award")
    title_id = profile.get("title_id")
    if title_id is not None and not positive_item_integer(title_id):
        raise ValueError("Invalid mission title award")
    items = profile.get("items", [])
    if not isinstance(items, list) or not all(
        isinstance(item, dict)
        and item.keys() == {"item_id", "quantity"}
        and all(map(positive_item_integer, item.values()))
        for item in items
    ):
        raise ValueError("Mission items require positive item_id and quantity")
    timer_item = profile.get("timer_item")
    if "timer_item" in profile and (
        not positive_item_integer(timer_item)
        or countdown_seconds is None
        or npc is None
        or npc.data_id is None
        or can_abandon
        or repeat_daily
    ):
        raise ValueError("An item-started timer requires one ordinary countdown at a mission contact")
    entry_items, entry_cost = (), ()
    if "entry_items" in profile:
        entry_items = parse_entry_bundle(profile["entry_items"])
        if "entry_cost" in profile:
            entry_cost = parse_entry_bundle(profile["entry_cost"])
            if {key for key, _ in entry_items} & {key for key, _ in entry_cost}:
                raise ValueError("A mission entry cannot return a payment item")
        if (
            not entry_items
            or npc is None
            or npc.data_id is None
            or npc.scene_class != scene_class
            or repeat_daily
            or can_abandon
            or choice_prerequisite is not None
            or "client_accept" in profile
            or start_professions
            or destination_on_arrival is not None
            or transfer_profession is not None
            or copy_scene is not None
            and copy_scene.enter_on_accept
            or item_operation is not None
            and item_operation.has_entry
        ):
            raise ValueError("Mission entry items require one manual local acceptance")
    elif "entry_cost" in profile:
        raise ValueError("An entry item cost requires a manual exchange at acceptance")
    profession_items = profile.get("profession_items", {})
    if "profession_items" in profile and (
        not isinstance(profession_items, dict)
        or not profession_items
        or not all(
            isinstance(key, str)
            and len(key) <= 10
            and key.isascii()
            and key.isdecimal()
            and str(int(key)) == key
            and valid_profession(int(key))
            and positive_item_integer(item_id)
            for key, item_id in profession_items.items()
        )
    ):
        raise ValueError("Mission profession items require canonical profession keys and positive item IDs")
    if repeat_daily and (
        (home_objective is None or npc is not None)
        and (
            npc is None
            or npc.scene_class != scene_class
            or not dungeon_thresholds
            and (turn_in_npc is None or turn_in_npc.scene_class != scene_class)
        )
        or start_professions
        or auto_accept_next is not None
        or choice_prerequisite is not None
        or can_abandon
        and paired_mission_id is None
        and (guild_commission is None or guild_commission.kind != "clear")
        or unlock_function is not None
        or "client_accept" in profile
        or any((turn_in_on_defeat, turn_in_on_interaction, turn_in_on_move, turn_in_on_return, public_move))
        or not (
            loot is not None
            or guild_commission is not None
            or mentor_result is not None
            or fireworks is not None
            or home_objective is not None
            or dungeon_thresholds
            or requires_interaction
            or copy_scene is not None
            and copy_scene.defeat_targets
            and not copy_scene.events
            or item_operation is not None
            and item_operation.kind in ("craft", "dig_treasure", "fish")
        )
    ):
        raise ValueError("A daily mission requires an independent objective with manual local acceptance and delivery")
    if paired_mission_id is not None:
        if not repeat_daily or prerequisites or pickup is not None or item_operation is not None:
            raise ValueError("A paired mission requires an independent recurring objective")
        if copy_scene is None and (not requires_interaction or len(gestures) != 1 or paired_mission_id == mission_id):
            raise ValueError("A paired gesture requires two daily missions with a single native gesture each")
        if copy_scene is not None and (
            not copy_scene.defeat_targets
            or copy_scene.return_position is None
            or copy_scene.entry_area is not None
            or copy_scene.events
            or copy_scene.encounter is not None
            or copy_scene.victory_exit_seconds is not None
        ):
            raise ValueError("A paired battle requires a shared roster with a checked manual return")
    arrival_route = profile.get("arrival_route")
    exclusive_arrival = profile.get("exclusive_arrival")
    revisit_arrival = profile.get("revisit_arrival", False)
    if type(revisit_arrival) is not bool or any(
        type(key) is not int or not 1 <= key <= MAX_MISSION_ID or key == mission_id
        for key in (arrival_route, exclusive_arrival)
        if key is not None
    ):
        raise ValueError("Invalid private story arrival linkage")
    if arrival_route is not None and (
        destination_on_arrival is not None or copy_scene is not None or not prerequisites or repeat_daily
    ):
        raise ValueError("A local private objective requires one established arrival route")
    if (
        arrival_route is not None
        and loot is not None
        and not turn_in_on_defeat
        and (
            loot.per_defeat != 1
            or loot.auto_report
            or loot.personal_targets
            or can_abandon
            or turn_in_npc is None
            or turn_in_npc.scene_class != scene_class
            or npc is not None
            and npc.scene_class != scene_class
        )
    ):
        raise ValueError("A private hunt must report to a local contact after individual defeats")
    if (exclusive_arrival is not None or revisit_arrival) and (
        destination_on_arrival is None or npc is None or turn_in_on_return or turn_in_on_move
    ):
        raise ValueError("An exclusive or revisitable entrance requires a checked direct arrival")
    return MissionProfile(
        scene_class,
        mission_id,
        npc,
        turn_in_npc,
        area,
        experience,
        prerequisite_id,
        legacy_predecessor_id=legacy_predecessor_id,
        items=tuple((item["item_id"], item["quantity"]) for item in items),
        entry_items=entry_items,
        entry_cost=entry_cost,
        requires_interaction=requires_interaction,
        gestures=gestures,
        interaction_seconds=interaction_seconds,
        quiz_answer=quiz_answer,
        world_chat=world_chat,
        allow_npc_talk=allow_npc_talk or speak,
        speak=speak,
        move_recipient=move_recipient,
        temporary_report=temporary_report,
        report_at_temporary_contact=report_at_temporary_contact,
        arrival_scene=destination_on_arrival,
        arrival_entry=arrival_entry,
        arrival_return_area=arrival_return_area,
        visit_before_speech=visit_before_speech,
        turn_in_on_move=turn_in_on_move,
        accept_in_arrival=accept_in_arrival,
        arrival_route=arrival_route,
        exclusive_arrival=exclusive_arrival,
        revisit_arrival=revisit_arrival,
        turn_in_on_public_move=public_move,
        turn_in_on_survey=survey,
        airborne_survey=airborne_survey,
        auto_report_capture=auto_report_capture,
        public_walk_scene=walk_scene,
        turn_in_on_defeat=turn_in_on_defeat,
        trail=trail,
        turn_in_on_return=turn_in_on_return,
        arrival_report=arrival_report,
        transfer_profession=transfer_profession,
        public_transfer=public_transfer,
        pickup_prerequisite=pickup,
        pickup_chain=pickup_chain,
        legacy_admission=legacy,
        area_prerequisite=area_prerequisite,
        area_in_arrival=area_in_arrival,
        auto_report_stations=auto_report_stations,
        choice=choice,
        choice_prerequisite=choice_prerequisite,
        choice_alternative=choice_alternative,
        merge_choices=merge_choices,
        choice_deltas=choice_deltas,
        choice_notices=choice_notices,
        silver=silver,
        skill_soul=skill_soul,
        loot=loot,
        defeat_groups=defeat_groups,
        dungeon_thresholds=dungeon_thresholds,
        copy_scene=copy_scene,
        complete_on_accept=complete_on_accept,
        auto_accept_next=auto_accept_next,
        start_professions=tuple(start_professions),
        countdown_seconds=countdown_seconds,
        timer_item=timer_item,
        wait_for_world_reset=wait_for_world_reset,
        reach_level=reach_level,
        ready_for_ascension=ready_for_ascension,
        reach_cultivation=reach_cultivation,
        cultivation_trial_id=cultivation_trial_id,
        pay_silver=pay_silver,
        item_operation=item_operation,
        home_objective=home_objective,
        character_objective=character_objective,
        title_id=title_id,
        client_accept=client_accept,
        can_abandon=can_abandon,
        repeat_daily=repeat_daily,
        paired_mission_id=paired_mission_id,
        offer_window=window,
        unlock_function=unlock_function,
        unlock_function_min_level=unlock_function_min_level,
        turn_in_on_interaction=turn_in_on_interaction,
        enter_scene_on_turn_in=arrival_scene,
        arrival_dialogue=arrival_dialogue,
        interaction_contact_timer=contact_timer,
        prerequisite_any_of=tuple(alternatives),
        excluded_missions=tuple(excluded_missions),
        mount_ride=mount_ride,
        refine_gear=refine_gear,
        increase_rating=increase_rating,
        refinement_prerequisite=refinement_prerequisite,
        profession_items=dict(profession_items),
        access=access,
        trade_prerequisite=trade,
        airbus_prerequisite=airbus_prerequisite,
        read_message=read_message,
        recover_reading_after_turn_in=recover_reading_after_turn_in,
        deliver_on_arrival=deliver_on_arrival,
        observe_sequence=observe_sequence,
        personal_level_report=personal_level_report,
        guild_commission=guild_commission,
        sworn_expedition=sworn_expedition,
        activity_match=activity_match,
        movement_checkpoint=checkpoint,
        guild_circle=guild_circle,
        life_skill_rank=life_skill_rank,
        mentor_result=mentor_result,
        fireworks=fireworks,
    )
