"""Inputs for practice nodes, authored transport and system deliveries."""

from typing import Literal

from pwm.config.base import Model, Name
from pwm.config.profile_fields import Amount, Area, Balance, Count, Id, NullMarker, Point

Bonus = dict[Literal["max_hp", "physical_attack_min", "physical_attack_max"], Id]


class Stage(Model):
    """Common breakthrough gate and the possible target nodes."""

    stage: Id
    luck_bonus: Id | None = None
    candidate_node_ids: list[Id] | None = None


class SilverStage(Stage):
    """Breakthrough paid directly from the wallet."""

    silver_cost: Amount


class PillStage(Stage):
    """Breakthrough charged with a pill."""

    pill_id: Id
    chance_per_pill: Id | None = None
    required_mission: Id | None = None
    native: bool | None = None
    previous_stage: Id | None = None


class PracticeNode(Model):
    """Prerequisites and optional breakthroughs for a practice node."""

    node_id: Id
    min_level: Id
    profession: Count | None = None
    mission_id: Id | None = None
    prerequisite_id: Id | None = None
    prerequisite_rank: Id | None = None
    luck_bonus: Id | None = None
    breakthrough: SilverStage | PillStage | NullMarker | None = None
    breakthroughs: list[SilverStage | PillStage] | None = None


class Rank(Model):
    """Cost and stat bonuses for a single rank."""

    silver_cost: Amount
    bonus: Bonus | None = None


class SingleRank(PracticeNode, Rank):
    """Practice node with a single cost."""


class Ranked(PracticeNode):
    """Practice node with a sequence of individual rank costs."""

    ranks: list[Rank]


class XiuZhen(Model):
    """Initial cultivation level and completed scenes."""

    role_id: Id
    level: Id
    cleared_scenes: list[Id] | None = None


Nodes = SingleRank | Ranked | list[SingleRank | Ranked]


class CultivationPractice(Model):
    """Practice profile with starting cultivation state."""

    xiu_zhen: XiuZhen
    nodes: Nodes | NullMarker


Practice = Nodes | CultivationPractice


class Arrival(Area):
    """Timed endpoint of a route."""

    last_index: Id
    min_travel_ms: Id


class Transfer(Area):
    """Cross-scene route checkpoint."""

    scene_class: Id
    checkpoint_position: Point
    next_index: Id
    min_travel_ms: Id
    resume_position: Point | None = None


class AirBus(Area):
    """Boarding location, mission gates and optional route checkpoints."""

    line_id: Count
    scene_class: Id
    create_mission: Id | NullMarker
    remove_mission: Id | NullMarker
    unlock_missions: list[Id]
    arrival: Arrival | None = None
    transfer: Transfer | None = None
    transfers: list[Transfer] | None = None


class Letter(Model):
    """Initial system delivery for a character."""

    guid: Amount
    role_id: Id
    writer: Name
    content: str
    sent_at: Amount
    item_id: Id | NullMarker | None = None
    quantity: Id | None = None
    silver: Balance | None = None
    bound_ingots: Balance | None = None
    unbound_ingots: Balance | None = None
