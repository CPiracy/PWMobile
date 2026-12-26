"""Typed scene inputs before resolving terrain, actors and event dependencies."""

from typing import Annotated, Literal

from pydantic import Field, NonNegativeInt, PositiveInt, model_validator

from pwm.config.base import Model, Name
from pwm.config.profile_fields import Count, Distance, Id, ItemAmount, NullMarker, Point


class Npc(Model):
    """One visible actor in a scene."""

    server_id: Id
    data_id: Id
    position: Point
    level: Count
    force: Count
    recovery_silver: Id | NullMarker | None = None


class Duel(Model):
    """Durations and optional practice damage."""

    confirm_seconds: Id
    prepare_seconds: Id
    fight_seconds: Id | NullMarker | None = None
    hit_damage: Id | NullMarker | None = None


class FlightReward(Model):
    """Item granted on completing the flight tutorial."""

    mission_id: Id
    item_id: Id
    fashion_base_id: Id | None = None


class Flight(Model):
    """Practice aircraft and its movement limits."""

    aircraft_id: Id
    profession: Count | None = None
    professions: Annotated[list[Count], Field(min_length=1)] | None = None
    highest_surface: bool | None = None
    fast_step_limit: Distance | None = None
    tutorial_reward: FlightReward | None = None

    @model_validator(mode="after")
    def distinct_professions(self):
        """Require one unambiguous single or grouped flight admission.

        Returns:
            The validated flight configuration.

        Raises:
            ValueError: Profession restrictions are absent, repeated or conflicting.
        """
        if (self.profession is None) == (self.professions is None):
            raise ValueError("Flight requires exactly one profession restriction")
        if self.professions is not None and len(set(self.professions)) != len(self.professions):
            raise ValueError("Flight professions must be distinct")
        return self


class PetFood(Model):
    """Hunger restored by a feeding item."""

    group_id: Id
    item_id: Id
    increase: Id
    max_hunger: Id


class Pet(Model):
    """Pet and optional taming actor."""

    role_id: Id
    data_id: Id
    name: Name
    tame_target_id: Id | NullMarker | None = None
    food: PetFood | NullMarker | None = None


class Army(Model):
    """One side in a practice battle."""

    id: Id
    name: Name
    home: Point


class Battle(Model):
    """Practice battle timing, scoring and home positions."""

    start_at: Id
    armies: Annotated[list[Army], Field(min_length=2, max_length=2)]
    score_target: Id | NullMarker | None = None
    reward: ItemAmount | NullMarker | None = None
    finish_on_target: bool | None = None
    home_safe_radius: Distance | NullMarker | None = None
    spawn_at_home: bool | None = None


class AuctionReward(Model):
    """Auction lot awarded to a guild."""

    item_id: Id
    exclusive: bool
    guild_duration: Id
    world_duration: Id


class Admission(Model):
    """Eligible roles, parties or guilds."""

    scene_class: Id
    role_ids: list[Id] | NullMarker | None = None
    battle: Battle | NullMarker | None = None
    guild_ids: Annotated[list[Id], Field(min_length=2, max_length=2)] | NullMarker | None = None
    use_active_round: bool | None = None
    match_parties: bool | None = None
    guild_rosters: Annotated[list[list[Id]], Field(min_length=2, max_length=2)] | NullMarker | None = None
    auction_reward: AuctionReward | NullMarker | None = None


class CopyReward(ItemAmount):
    """Roles eligible for an instance reward."""

    role_ids: list[Id] | Literal["participants"]
    grant_on_clear: bool | None = None


class Landing(Model):
    """Jump objective with departure and landing radii."""

    mission_id: Id
    departure: Point
    departure_radius: Distance
    landing: Point
    landing_radius: Distance


class Portal(Model):
    """Mission transition with optional progress requirements."""

    portal_id: Id
    mission_id: Id
    source: Point
    radius: Distance
    destination: Point
    requires_clear: bool | None = None
    active_defeats: NonNegativeInt | None = None
    destination_scene: Id | None = None


class FeitianRoute(Model):
    """Public map transfer offered at an authored point."""

    destination_scene: Id
    source: Point
    radius: Distance
    destination: Point


class Upgrade(Model):
    """Homestead replacement and material cost."""

    old_guid: PositiveInt
    new_guid: PositiveInt
    old_config_id: Id
    new_config_id: Id
    material_id: Id
    quantity: Id


class HomeStats(Model):
    """Homestead level and production skills."""

    level: Count
    plant: Count
    tame: Count
    mining: Count


class Door(Model):
    """One destination on a solo floor."""

    scene_class: Id
    object_id: Id
    data_id: Id
    position: Point


class SoloFloor(Model):
    """Solo instance and optional season boundary."""

    layer: Id
    region: Id
    boss_id: Id | NullMarker | None = None
    doors: Annotated[list[Door], Field(min_length=2, max_length=2)] | None = None
    season_id: Id | NullMarker | None = None
    season_start: PositiveInt | NullMarker | None = None
