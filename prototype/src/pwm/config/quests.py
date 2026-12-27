"""Authored mission fixtures for tests that do not use the full client tables."""

from math import dist
from typing import Annotated, Literal

from pydantic import AfterValidator, ConfigDict, Field, model_validator

from pwm.config.base import Model
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_trade_cycle import TradePrerequisite
from pwm.config.profile_fields import (
    Amount,
    Area,
    Balance,
    Count,
    Distance,
    Id,
    IndexKey,
    ItemAmount,
    NullMarker,
    Pair,
    Point,
    Window,
)
from pwm.config.skills import Combine

MissionId = Annotated[int, Field(gt=0, le=8191)]


def require_distinct_ids(values: list[int]) -> list[int]:
    """Return the IDs in their original order, rejecting duplicates.

    Args:
        values: Numeric identifiers supplied by the authored profile.

    Returns:
        The validated identifiers in their authored order.

    Raises:
        ValueError: At least one identifier occurs more than once.
    """
    if len(set(values)) != len(values):
        raise ValueError("IDs must be distinct")
    return values


DistinctIds = Annotated[list[Id], AfterValidator(require_distinct_ids)]
DistinctMissionIds = Annotated[list[MissionId], AfterValidator(require_distinct_ids)]


def require_profession_item_keys(values: dict[str, int]) -> dict[str, int]:
    """Require the profession keys to fit the server's nonnegative integer domain.

    Args:
        values: Catalog item IDs keyed by canonical decimal profession strings.

    Returns:
        The validated selection.

    Raises:
        ValueError: A profession key exceeds the supported integer range.
    """
    if any(int(profession) >= 2**31 for profession in values):
        raise ValueError("Profession item keys must be valid professions")
    return values


ProfessionItems = Annotated[dict[IndexKey, Id], Field(min_length=1), AfterValidator(require_profession_item_keys)]


class Contact(Area):
    """Quest-giving NPC, potentially outside the objective scene."""

    data_id: Id
    scene_class: Id | None = None


class Destination(Area):
    """Delivery area with an optional NPC."""

    data_id: Id | None = None
    scene_class: Id | None = None


class ProfessionAdmission(Model):
    """Minimum level and one unambiguous single or grouped profession restriction."""

    min_level: Id
    profession: Count | None = None
    professions: Annotated[list[Count], Field(min_length=1)] | None = None

    @model_validator(mode="after")
    def distinct_professions(self):
        """Require exactly one profession field with distinct values.

        Returns:
            The validated admission profile.

        Raises:
            ValueError: A profession restriction is absent, repeated or ambiguous.
        """
        if (self.profession is None) == (self.professions is None):
            raise ValueError("Admission requires exactly one profession restriction")
        if self.professions is not None and len(set(self.professions)) != len(self.professions):
            raise ValueError("Admission professions must be distinct")
        return self

    @property
    def allowed_professions(self):
        """Return the admitted professions in the configured order."""
        return tuple(self.professions) if self.professions is not None else (self.profession,)


class ClientAccept(ProfessionAdmission):
    """Requirements for an invitation presented by the client."""

    logic_id: Id


class Mount(Model):
    """Transient mount and its effects inside a mission instance."""

    mount_id: Id
    fashion_id: Id
    impact_id: Id
    buff_id: Id
    notice_event: Id
    fashion_lifetime_seconds: Id
    position: Point
    facing: int | float


class Event(Model):
    """Optional actors and passage restrictions during one step."""

    npcs: DistinctIds | None = None
    closed_passage: Area | None = None


class Story(Event):
    """Story sequence ID."""

    story: Id


class Cutscene(Event):
    """Cutscene sequence ID."""

    cutscene: Id


class Trigger(Event):
    """Two identifiers carried by a trigger acknowledgment."""

    trigger: Annotated[list[Id], Field(min_length=2, max_length=2)]


class MakeoverOutfit(Model):
    """Wardrobe entry and its verified in-world visual."""

    fashion_id: Id
    visual_id: Id


class CopyInteractionArea(Area):
    """Checked position with an optional stationary event interval."""

    seconds: Annotated[int, Field(ge=1, le=60)] | None = None


class Interaction(Event):
    """Interaction area for the current event."""

    interaction: CopyInteractionArea
    gesture: Id | None = None
    recipe: Combine | None = None
    consume_item: ItemAmount | None = None
    wardrobe: Annotated[list[MakeoverOutfit], Field(min_length=2, max_length=2)] | None = None


class Instance(ProfessionAdmission):
    """Entry restrictions and ordered mission events inside a copy scene."""

    scene_class: Id
    excluded_missions: DistinctMissionIds
    entry_area: Area | None = None
    defeat_targets: DistinctIds | None = None
    target_groups: list[list[Id]] | None = None
    events: Annotated[list[Story | Cutscene | Trigger | Interaction], Field(min_length=1)] | None = None
    return_position: Point | None = None
    transient_mount: Mount | None = None
    announce_first_event_on_assignment: bool | None = None
    auto_report_events: bool | None = None
    block_while_counter_buff_active: bool | None = None
    enter_on_accept: bool | None = None
    enroll_on_solo_admission: bool | None = None
    victory_exit_seconds: Id | NullMarker | None = None
    time_limit_seconds: Id | None = None
    encounter: dict[str, int | str | bool] | None = None


class Copy(Model):
    """Entry to an instance as a mission objective."""

    copy_scene: Instance


class SwornExpedition(Model):
    """Repeat a checked cooperative encounter with a sworn circle."""

    scene_class: Id
    entry_scene: Id
    entry: Destination
    rounds: Annotated[int, Field(ge=1, le=10)]
    members: Annotated[int, Field(ge=3, le=6)]
    targets: Annotated[DistinctIds, Field(min_length=1)]
    duration_seconds: Annotated[int, Field(gt=0, le=3600)] = 600

    @model_validator(mode="after")
    def check_separate_room(self):
        """Use a separate room and a contact in the public source."""
        if self.scene_class == self.entry_scene or self.entry.scene_class not in (None, self.entry_scene):
            raise ValueError("A sworn expedition requires a separate entrance and room")
        return self


class SwornExpeditionAction(Model):
    """Complete an authored activity through verified circle participation."""

    sworn_expedition: SwornExpedition


class ActivityMatch(Model):
    """Describe a matched group and the objective of its native room."""

    kind: Literal["heavenfall_war", "void_war", "werewolf"]
    scene_class: Id
    players: Annotated[int, Field(ge=2, le=12)]
    duration_seconds: Annotated[int, Field(ge=20, le=1800)]
    briefing: MissionId | None = None
    lobby_scene: Id | None = None
    flag_actor: Id | None = None
    capture_seconds: Annotated[int, Field(ge=1, le=15)] = 3
    target_score: Annotated[int, Field(ge=2, le=12)] = 2
    meeting_seconds: Annotated[int, Field(ge=5, le=90)] = 20
    strike_radius: Annotated[float, Field(gt=0, le=8)] = 2.5
    spawn_points: list[Point] | None = None

    @model_validator(mode="after")
    def validate_match(self):
        """Check the minimum meaningful population and mode-specific location."""
        if self.kind == "werewolf":
            if self.players < 4 or self.flag_actor is not None or self.briefing is not None or self.lobby_scene:
                raise ValueError("A Werewolf round needs four or more distinct players")
        elif self.players % 2 or self.flag_actor is None:
            raise ValueError("A battlefield needs two equal sides and a mounted flag")
        if (self.kind == "heavenfall_war") != (self.briefing is not None):
            raise ValueError("Only Heavenfall War uses a required activity introduction")
        if (self.kind == "void_war") != (self.lobby_scene is not None):
            raise ValueError("Only Void War uses a separate guild-alliance lobby")
        if self.spawn_points is not None and len(self.spawn_points) != (self.players if self.kind == "werewolf" else 2):
            raise ValueError("Use one spawn per team or per Werewolf player")
        return self


class ActivityMatchAction(Model):
    """Require a server-settled multiplayer event."""

    activity_match: ActivityMatch


class CommissionEncounter(Model):
    """Describe the distinct contacts, roster and entrance of a guild commission."""

    kind: Literal["fight", "rescue", "clear"]
    scene_class: Id
    entry_scene: Id
    entry_npc: Contact
    spawn: Point
    targets: Annotated[DistinctIds, Field(min_length=1)]
    rescue_actor_id: Id | None = None
    rescue_radius: Distance | None = None
    duration_seconds: Annotated[int, Field(gt=0, le=3600)] = 1800
    daily_quota: Annotated[int, Field(gt=0, le=31)] = 3
    contribution: Count = 0

    @model_validator(mode="after")
    def validate_route(self):
        """Require distinct scenes and a real actor for the rescue objective."""
        rescue_fields = (self.rescue_actor_id is not None, self.rescue_radius is not None)
        if self.scene_class == self.entry_scene or self.entry_npc.scene_class not in (None, self.entry_scene):
            raise ValueError("A guild commission requires a separate entrance and encounter")
        if rescue_fields != (self.kind == "rescue",) * 2 or self.rescue_actor_id in self.targets:
            raise ValueError("A rescue requires a separate actor and interaction radius")
        return self


class GuildCommission(Model):
    """An independent daily assignment owned by the role's current guild."""

    guild_commission: CommissionEncounter


class LifeSkillRank(Model):
    """Require an actual rank in the specified native life skill."""

    skill_id: Id
    rank: Annotated[int, Field(gt=0, lt=1000)]


class LifeSkillRankAction(Model):
    """A personal guide synchronized from established life skill progress."""

    life_skill_rank: LifeSkillRank


class GuildCircle(Model):
    """A one-time guide following the local guild introduction."""

    guide_mission_id: MissionId


class GuildCircleAction(Model):
    """A guide objective for one complete guild commission circle."""

    guild_circle: GuildCircle


class Fireworks(Model):
    """Bind one festival command to a local actor and permitted effect IDs."""

    kind: Literal["launch", "watch"]
    npc_data_id: Id
    radius: Distance
    effects: Annotated[DistinctIds, Field(min_length=1)]


class FireworksAction(Model):
    """Require an actual fireworks operation rather than a nearby dialogue."""

    fireworks: Fireworks


class MentorResult(Model):
    """Count individual outcomes of one authorized game activity."""

    kind: Literal["guild_commission", "crazy_stone"]
    count: Id


class MentorResultAction(Model):
    """A mentor offer whose objective is fulfilled by committed game results."""

    mentor_result: MentorResult


class Counter(Model):
    """Progress awarded for each matching NPC defeat."""

    npc_data_id: Id
    count: Id
    per_defeat: Id
    personal_targets: bool | None = None
    airborne: bool | None = None
    additional_npc_data_ids: list[Id] | None = None
    auto_report: bool | None = None


class Loot(Model):
    """Collection of mission objectives from NPCs."""

    loot: Counter


class DefeatGroup(Model):
    """A personal objective requiring a distinct set of matching actors."""

    npc_data_id: Id
    count: Id


class DefeatGroups(Model):
    """Ordered groups that must each be defeated before delivery."""

    defeat_groups: list[DefeatGroup] = Field(min_length=2, max_length=3)


class DungeonQuota(Model):
    """One activity family and its quota of independent clear receipts."""

    activity_id: Id
    count: Id


class DungeonThresholds(Model):
    """Separate result counters for the selected activity families."""

    dungeon_thresholds: list[DungeonQuota] = Field(min_length=2, max_length=3)


class CaptureActor(Model):
    """A fixed scene actor identified independently of its appearance."""

    server_id: Id
    data_id: Id
    position: Point


class CaptureGroup(Model):
    """Hold position beside a required number of distinct actors."""

    count: Id
    radius: Distance
    seconds: Id
    actors: list[CaptureActor]
    auto_report: bool = False

    @model_validator(mode="after")
    def validate_targets(self):
        """Require distinct identities and enough disjoint interaction areas."""
        if self.count > len(self.actors) or len({actor.server_id for actor in self.actors}) != len(self.actors):
            raise ValueError("A capture objective requires enough distinct actors")
        for index, actor in enumerate(self.actors):
            if any(dist(actor.position, other.position) <= self.radius * 2 for other in self.actors[:index]):
                raise ValueError("Capture areas must not overlap")
        return self


class Capture(Model):
    """Expose a timed capture without consuming an inventory item."""

    capture: CaptureGroup


class Reach(Area):
    """Approach an area and optionally interact or speak to its contact."""

    requires_interaction: bool | None = None
    allow_npc_talk: bool | None = None
    gestures: Annotated[list[Id], Field(min_length=1), AfterValidator(require_distinct_ids)] | None = None
    interaction_seconds: Annotated[int | float, Field(gt=0, le=180)] | None = None
    interaction_contact_timer: Literal[True] | None = None
    quiz_answer: Literal[0, 1, 2, 3, 4] | None = None
    world_chat: Literal[True] | None = None


class MovementCheckpoint(Area):
    """A private landing target or airborne region."""

    mode: Literal["jump", "fly"]
    departure: Area | None = None


class MoveCheckpoint(Model):
    """Complete the current private route checkpoint with a checked movement."""

    movement_checkpoint: MovementCheckpoint


class Arrival(Model):
    """Travel to a registered private arrival scene before automatic turn-in."""

    arrival_scene: Id
    arrival_dialogue: Literal[True] | None = None
    departure_radius: Distance | None = None
    entry_area: Area | None = None
    return_area: Area | None = None
    walk_area: Area | None = None
    capture: CaptureGroup | None = None
    defeat_groups: list[DefeatGroup] | None = Field(default=None, min_length=2, max_length=3)
    movement_checkpoint: MovementCheckpoint | None = None


class Wait(Model):
    """Objective completed after a countdown."""

    countdown_seconds: Id


class WaitForWorldReset(Model):
    """Objective completed at the next boundary of the world calendar."""

    next_world_reset: Literal[True]


class Speak(Model):
    """Objective completed by dialogue with the delivery contact."""

    speak: bool
    visit_before_speech: Area | None = None

    @model_validator(mode="after")
    def requires_dialogue(self):
        """Require a genuine NPC dialogue objective.

        Returns:
            The validated speaking objective.

        Raises:
            ValueError: Dialogue was disabled.
        """
        if not self.speak:
            raise ValueError("A speaking objective requires speak=true")
        return self


ChoiceDeltas = Annotated[list[Annotated[int, Field(ge=-(2**31), le=2**31 - 1)]], Field(min_length=6, max_length=6)]


class ChoiceBranches(Model):
    """Name the successors, attribute deltas and local notice IDs of the answers."""

    left_mission_id: MissionId
    right_mission_id: MissionId
    shared_successor: bool = False
    left_deltas: ChoiceDeltas | None = None
    right_deltas: ChoiceDeltas | None = None
    notice_ids: Pair | None = None

    @model_validator(mode="after")
    def validate_successors(self):
        """Require an explicit declaration when both options lead to the same quest."""
        if self.shared_successor != (self.left_mission_id == self.right_mission_id):
            raise ValueError("A mission choice requires two distinct successors or one explicitly shared successor")
        return self

    @property
    def successors(self):
        """Return the two IDs in explicit selection order."""
        return self.left_mission_id, self.right_mission_id


class ChooseBranch(Model):
    """Complete an authored local dialogue by explicitly selecting an option."""

    choose_branch: ChoiceBranches


class RideTarget(Model):
    """Bind the earned training token to its ordinary ride identifier."""

    item_id: Id
    mount_id: Id


class MountRide(Model):
    """Complete an automatically accepted mission through an actual ride."""

    mount_ride: RideTarget


class RefinementPrerequisite(Model):
    """A non-paying client lesson that requires another earned refinement rank."""

    client_mission_id: MissionId
    grant_mission_id: MissionId
    level: Annotated[int, Field(ge=2)]


class RefinementTarget(Model):
    """Identify the eligible items and rank required for a refinement objective."""

    item_ids: Annotated[DistinctIds, Field(min_length=1)]
    level: Id
    require_inputs: bool = False
    grant_mission_id: MissionId | None = None
    equipped_slots: Annotated[list[Count], Field(min_length=1), AfterValidator(require_distinct_ids)] | None = None


class IncreaseRating(Model):
    """Raise the character's battle rating relative to the accepted value."""

    increase_rating: Id


class RefineGear(Model):
    """Objective completed by refining eligible equipment to the required rank."""

    refine_gear: RefinementTarget


class SurveyArea(Area):
    """Choose whether the approved survey boundary is on foot or in flight."""

    airborne: bool = False


class Survey(Model):
    """Inspect an authored public area by crossing into it in the required mode."""

    survey: SurveyArea


class ReachLevel(Model):
    """Objective completed at an ordinary character level."""

    reach_level: Id


class ReadyForAscension(Model):
    """Wait for a fully funded, still locked manual ascension."""

    ready_for_ascension: Id


class ReachCultivation(Model):
    """Objective completed when an authored cultivation rank has been earned."""

    reach_cultivation: Id
    cultivation_trial_id: MissionId | None = None


class PaySilver(Model):
    """Objective completed by paying an authored in-game silver cost."""

    pay_silver: Annotated[int, Field(gt=0, lt=2**63)]


class QuestUseRecipe(Model):
    """Ingredients and the backpack item that invokes their combination."""

    trigger_item: Id | None = None
    materials: Annotated[list[ItemAmount], Field(min_length=2)]


class QuestForgeRecipe(Model):
    """Ingredients and silver for one ordinary accessory forge cycle."""

    materials: Annotated[list[ItemAmount], Field(min_length=2)]
    silver: Annotated[int, Field(gt=0, lt=2**63)]


class ItemOperationTarget(Model):
    """Match one server-confirmed item operation to an objective."""

    model_config = ConfigDict(frozen=True)
    kind: Literal[
        "deliver",
        "exchange",
        "pickup",
        "gather",
        "fish",
        "craft",
        "dig_treasure",
        "heal",
        "socket",
        "engrave",
        "equip_elixir",
        "pneuma_use",
        "recast",
    ]
    item_id: Id | None = None
    count: Id
    source_id: Id | None = None
    scene_class: Id | None = None
    payment: ItemAmount | None = None
    use_recipe: QuestUseRecipe | None = None
    forge_recipe: QuestForgeRecipe | None = None
    entry_fee_silver: Amount | None = None
    issue_at_accept: bool = False
    entry_injury: Id | None = None
    count_by: Literal["items", "operations"] = "items"
    min_rank: Id | None = None

    @property
    def has_entry(self):
        """Identify a mission that issues its starting items at the acceptance contact."""
        return self.issue_at_accept or self.entry_fee_silver is not None

    @property
    def training_socket(self):
        """Identify a socket lesson that selects its equipment by profession."""
        return self.kind == "socket" and self.item_id is None and self.source_id is None

    @model_validator(mode="after")
    def valid_operation(self):
        """Validate the entry, payment and counting terms for this operation.

        Returns:
            The validated operation target.

        Raises:
            ValueError: Entry terms or counting mode do not apply to the selected operation.
        """
        if (recipe := self.use_recipe) is not None:
            materials = {entry.item_id for entry in recipe.materials}
            if (
                self.kind != "deliver"
                or self.count != 1
                or len(materials) != len(recipe.materials)
                or recipe.trigger_item is not None
                and recipe.trigger_item not in materials
                or self.item_id in materials
                or self.issue_at_accept
            ):
                raise ValueError("A use recipe requires distinct delivery ingredients including its trigger")
        if (forge := self.forge_recipe) is not None:
            materials = {entry.item_id for entry in forge.materials}
            if (
                self.kind != "craft"
                or self.count != 1
                or len(materials) != len(forge.materials)
                or self.item_id in materials
                or self.issue_at_accept
            ):
                raise ValueError("A forge recipe requires distinct materials and a different accessory")
        if self.payment is not None and (self.kind != "exchange" or self.payment.item_id == self.item_id):
            raise ValueError("An NPC exchange requires a distinct payment item")
        if self.entry_fee_silver is not None and self.payment is None:
            raise ValueError("An item operation entry fee requires an NPC exchange payment")
        if self.kind in ("engrave", "fish", "recast"):
            if self.item_id is not None or self.source_id is not None:
                raise ValueError("This objective accepts any supported source of the matching operation")
        elif not self.training_socket and (self.item_id is None or self.source_id is None):
            raise ValueError("An item operation requires its item and source")
        if self.min_rank is not None and (self.kind != "engrave" or self.count != 1):
            raise ValueError("An engraving rank objective requires one verified result")
        if self.issue_at_accept and self.kind not in ("deliver", "heal") and not self.training_socket:
            raise ValueError("Only a delivery, recovery or socket lesson can issue its starting items on acceptance")
        if self.entry_injury is not None and (self.kind != "heal" or not self.issue_at_accept):
            raise ValueError("A recovery injury requires a restorative item issued on acceptance")
        if self.kind == "heal" and (self.item_id != self.source_id or self.scene_class is None):
            raise ValueError("A recovery must identify its restorative item and scene")
        if self.kind == "socket" and (self.count != 1 or (not self.training_socket and self.item_id == self.source_id)):
            raise ValueError("A socket objective requires one gem and its compatible equipment")
        action_kinds = ("craft", "dig_treasure", "engrave", "fish", "recast")
        if self.count_by == "operations" and self.kind not in ("gather", *action_kinds):
            raise ValueError("This objective counts items")
        if self.kind in action_kinds and self.count_by != "operations":
            raise ValueError("This objective counts successful operations")
        if self.kind == "pneuma_use" and self.count != 1:
            raise ValueError("A Pneuma lesson requires one verified card use")
        if self.kind == "equip_elixir" and (self.item_id != self.source_id or self.count != 1):
            raise ValueError("An elixir lesson requires one specific equipped item")
        if self.kind == "dig_treasure" and (self.item_id != self.source_id or self.scene_class is None):
            raise ValueError("A digging objective must identify its treasure map and scene")
        return self


class ItemOperation(Model):
    """Complete an objective through a server-confirmed item operation."""

    item_operation: ItemOperationTarget


class ReadMessage(Model):
    """A recipient's explicit acknowledgement of a delivered dialogue."""

    read_message: bool
    recover_reading_after_turn_in: bool = False
    deliver_on_arrival: bool = False

    @model_validator(mode="after")
    def requires_reading(self):
        """Require the reading event for this objective.

        Returns:
            The enabled reading objective.

        Raises:
            ValueError: The required action has been disabled.
        """
        if not self.read_message:
            raise ValueError("A reading objective requires read_message=true")
        if self.deliver_on_arrival and self.recover_reading_after_turn_in:
            raise ValueError("A letter can only have one delivery route")
        return self


class ObservationStop(Area):
    """A grounded position requiring a positive stay before the next stage."""

    seconds: Annotated[int | float, Field(gt=0, lt=2**31)]


class AreaVisit(Area):
    """One explicitly submitted client-area action."""

    seconds: Annotated[int | float, Field(ge=0, lt=2**31)] = 0


class AreaAdmission(Model):
    """Require the confirmed positions and durations before accepting the report."""

    area_mission_id: MissionId
    scene_class: Id
    ordered: bool | None = None
    areas: Annotated[list[AreaVisit], Field(min_length=1, max_length=3)]


class ObserveSequence(Model):
    """Two or more public viewpoints visited in order."""

    observe_sequence: Annotated[list[ObservationStop], Field(min_length=2, max_length=3)]


class Immediate(Model):
    """Objective completed at acceptance."""

    complete_on_accept: bool

    @model_validator(mode="after")
    def requires_completion(self):
        """Reject disabled immediate completion as the sole objective.

        Returns:
            The validated immediate objective.

        Raises:
            ValueError: The objective does not complete on acceptance.
        """
        if not self.complete_on_accept:
            raise ValueError("An immediate objective requires complete_on_accept=true")
        return self


class PickupEntry(Area):
    """One distinct timed local target with its mounted action identity."""

    object_id: Id
    seconds: Annotated[int | float, Field(gt=0)]
    local_action_id: Literal[20] | None = None


class PickupRequirement(Model):
    """Required distinct objects for one client target slot."""

    count: Id
    objects: Annotated[list[PickupEntry], Field(min_length=1)]


class PickupPrerequisiteProfile(Model):
    """Timed client objectives and their optional final inventory mutation."""

    pickup_mission_id: MissionId
    scene_class: Id
    targets: Annotated[list[PickupRequirement], Field(min_length=1, max_length=3)]
    grant_item: ItemAmount | None = None
    consume_item: ItemAmount | None = None
    accept_on_completion: bool | None = None
    confirm_after_contact: bool | None = None


class LegacyReport(Model):
    """Complete an existing assignment through its previous predecessor and recipient."""

    prerequisite_id: MissionId
    turn_in_npc: Contact | None = None


class TrailHazard(Model):
    """A closed detection area encountered along a movement trial."""

    position: Point
    radius: int | float


class TrailRule(Model):
    """An ordered movement trial with server-controlled pace and hazards."""

    mode: Literal["follow", "escort", "evade", "stealth", "swim"]
    positions: list[Point]
    radius: int | float
    seconds: int | float
    leash: int | float | None = None
    maximum_seconds: int | float | None = None
    actor_data_id: Id | None = None
    underwater: bool | None = None
    hazards: list[TrailHazard] | None = None
    manual_report: bool | None = None


class HomeObjective(Model):
    """Count a specific committed operation in an authorized personal home."""

    operation: Literal[
        "visit_self",
        "visit_guest",
        "unlock",
        "produce",
        "collect",
        "craft",
        "take",
        "upgrade",
        "study",
        "fortune",
        "pray",
        "donate",
    ]
    count: Id = 1
    target: Id | None = None

    @model_validator(mode="after")
    def validate_target(self):
        """Use a selector only for a building, zone or production operation."""
        if (self.operation in ("unlock", "upgrade")) != (self.target is not None) and self.operation not in (
            "produce",
            "collect",
        ):
            raise ValueError("A home objective selector must name a supported zone or facility")
        if self.operation in ("visit_self", "unlock", "upgrade") and self.count != 1:
            raise ValueError("A one-time home objective requires one successful operation")
        return self


class HomeAction(Model):
    """Require an authoritative Homestead event."""

    home_objective: HomeObjective


class CharacterObjective(Model):
    """Require evidence of a committed character development action."""

    kind: Literal[
        "master_book",
        "equip_book",
        "summon_companion",
        "class_skill_rank",
        "promotion",
        "ascension",
        "form_brotherhood",
        "finish_trade_cycle",
    ]
    target: Id
    item_id: Id | None = None

    @model_validator(mode="after")
    def validate_monument_item(self):
        """Require one stone only when the objective performs an Ascension."""
        if (self.kind == "ascension") != (self.item_id is not None):
            raise ValueError("An ascension objective requires a specific consumable stone")
        return self


class CharacterAction(Model):
    """A quest completed from authoritative character state."""

    character_objective: CharacterObjective


class Quest(Model):
    """Preserve the authored acceptance, objective, delivery and reward fields."""

    scene_class: Id
    mission_id: MissionId
    npc: Contact | NullMarker
    action: (
        Copy
        | GuildCommission
        | SwornExpeditionAction
        | ActivityMatchAction
        | GuildCircleAction
        | LifeSkillRankAction
        | MentorResultAction
        | FireworksAction
        | Loot
        | DefeatGroups
        | DungeonThresholds
        | Capture
        | Reach
        | Survey
        | Wait
        | WaitForWorldReset
        | Speak
        | ReadMessage
        | ObserveSequence
        | Immediate
        | Arrival
        | MoveCheckpoint
        | MountRide
        | ReachLevel
        | ReadyForAscension
        | ReachCultivation
        | PaySilver
        | ItemOperation
        | RefineGear
        | IncreaseRating
        | HomeAction
        | CharacterAction
        | ChooseBranch
    )
    experience: Balance | None = None
    items: list[ItemAmount] | None = None
    entry_items: Annotated[list[ItemAmount], Field(min_length=1)] | None = None
    entry_cost: Annotated[list[ItemAmount], Field(min_length=1)] | None = None
    timer_item: Id | None = None
    profession_items: ProfessionItems | None = None
    refinement_prerequisite: RefinementPrerequisite | None = None
    area_prerequisite: AreaAdmission | None = None
    pickup_prerequisite: PickupPrerequisiteProfile | None = None
    pickup_chain: Annotated[list[PickupPrerequisiteProfile], Field(min_length=2)] | None = None
    legacy_admission: LegacyReport | None = None
    area_in_arrival: bool | None = None
    auto_report_stations: bool | None = None
    turn_in_npc: Destination | None = None
    report_at_temporary_contact: MissionId | None = None
    silver: Balance | None = None
    prerequisite_id: MissionId | NullMarker | None = None
    prerequisite_any_of: list[MissionId] | None = None
    legacy_predecessor_id: MissionId | None = None
    trade_prerequisite: TradePrerequisite | None = None
    airbus_prerequisite: Count | None = None
    access: dict[str, int | list[int]] | None = None
    excluded_missions: DistinctMissionIds | None = None
    auto_accept_next: MissionId | NullMarker | None = None
    choice_prerequisite: MissionId | None = None
    choice_alternative: bool | None = None
    merge_choices: bool | None = None
    start_professions: list[Count] | None = None
    title_id: Id | NullMarker | None = None
    client_accept: ClientAccept | None = None
    can_abandon: bool | None = None
    repeat_daily: bool | None = None
    paired_mission_id: Id | None = None
    offer_window: Window | None = None
    skill_soul: Count | None = None
    unlock_function: Id | NullMarker | None = None
    unlock_function_min_level: Id | None = None
    move_recipient: bool | None = None
    turn_in_on_interaction: bool | None = None
    turn_in_on_move: bool | None = None
    accept_in_arrival: bool | None = None
    arrival_route: MissionId | None = None
    exclusive_arrival: MissionId | None = None
    revisit_arrival: bool | None = None
    trail: TrailRule | None = None
    turn_in_on_public_move: bool | None = None
    public_walk_scene: Id | None = None
    turn_in_on_defeat: bool | None = None
    turn_in_on_return: bool | None = None
    arrival_report: bool | None = None
    personal_level_report: bool | None = None
    public_transfer: bool | None = None
    enter_scene_on_turn_in: Id | None = None

    @model_validator(mode="after")
    def validate_admission(self):
        """Validate explicit mission prerequisites and access conditions.

        Returns:
            The validated quest profile.

        Raises:
            ValueError: Prerequisites conflict or an access condition is invalid.
        """
        alternatives = self.prerequisite_any_of
        if alternatives is not None and (
            not alternatives or len(set(alternatives)) != len(alternatives) or self.prerequisite_id is not None
        ):
            raise ValueError(
                "Mission prerequisite alternatives require distinct mission IDs and no single prerequisite"
            )
        if self.access is not None:
            MissionAccess.parse(self.access, self.mission_id)
        return self
