"""Typed progression, account exercises and world chat inputs."""

from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from pwm.config.base import Model, Name
from pwm.config.profile_fields import Amount, Balance, Count, Distance, Id, IdKey, IndexKey, ItemAmount, NullMarker

Stats = dict[Literal["max_hp", "max_mp", "strength", "dexterity", "vitality", "magic"], Count]
ProfessionSex = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,9}):(0|[1-9][0-9]{0,9})$")]


class StartingStats(Model):
    """Starting attributes for one profession and sex."""

    max_hp: Id
    max_mp: Count
    strength: Count
    dexterity: Count
    vitality: Count
    magic: Count
    hp: Id | None = None


class Level(Model):
    """Experience needed to apply one stat increase."""

    exp_required: Amount
    stat_increases: Stats


class AutomaticLevel(Model):
    """Experience threshold with different increases per profession."""

    exp_required: Amount
    stat_increases_by_profession: dict[IndexKey, Stats]


class Achievement(Model):
    """Level threshold and optional point contribution."""

    min_level: Id
    points: Count | None = None


class SilverAchievement(Achievement):
    """Level threshold that grants silver."""

    silver: Amount


class ItemAchievement(Achievement, ItemAmount):
    """Level threshold that grants an item."""


class PointItem(ItemAmount):
    """Single item for a point total."""

    min_points: Id


class PointBundle(Model):
    """Ordered bundle for a point total."""

    min_points: Id
    items: list[ItemAmount]


class Automatic(Model):
    """Automatic progression and optional achievement milestones."""

    max_auto_level: Id
    server_level: Id
    levels: dict[IdKey, AutomaticLevel]
    ascension_gates: dict[IdKey, Id] | None = None
    show_achievement_level: bool | None = None
    achievement_level_records: dict[IndexKey, Id | Achievement | SilverAchievement | ItemAchievement] | None = None
    achievement_point_rewards: dict[IndexKey, PointItem | PointBundle] | None = None


def _progression(rows):
    """Distinguish the automatic table from individual numbered levels."""
    if any((key == "automatic") != isinstance(value, Automatic) for key, value in rows.items()):
        raise ValueError("Automatic levels belong in the automatic table")
    return rows


Progression = Annotated[dict[Literal["automatic"] | IdKey, Level | Automatic], AfterValidator(_progression)]


class LevelGate(Model):
    """Manual level cap with an explicit optional mission dependency."""

    max_auto_level: Id
    server_level: Id
    season_prepare_start_level: Id
    unlock_time: Amount
    required_mission: Id | NullMarker


class Cultivation(Model):
    """Mission unlocking a cultivation target."""

    target_level: Id
    mission_id: Id


class PublicCultivationTrial(Model):
    """An assigned solo public battle with a minimum ordinary level for promotion."""

    mission_id: Id
    min_role_level: Id
    professions: Annotated[list[Count], Field(min_length=1)]


class LegacyCultivationAdmission(Model):
    """Existing private battle route accepted independently of cultivation progress."""

    prerequisite_id: Id
    alternative_ids: list[Id] = Field(default_factory=list)
    professions: Annotated[list[Count], Field(min_length=1)]

    @property
    def prerequisites(self):
        """Return every earlier storyline that had access before promotion was linked."""
        return (self.prerequisite_id, *self.alternative_ids)


class CultivationChoiceProof(Model):
    """The selection and preceding shared trial authorizing a faction report."""

    menu_id: Id
    trial_mission: Id


class CultivationRank(Model):
    """One cultivation rank and the missions that can prove the transition."""

    rank_id: Id
    level: Id
    camp: Literal[-1, 0, 1]
    previous_rank: Id | None = None
    trial_missions: Annotated[list[Id], Field(min_length=1)]
    public_trials: Annotated[list[PublicCultivationTrial], Field(min_length=1)] | None = None
    min_role_level: Id | None = None
    legacy_admission: LegacyCultivationAdmission | None = None
    choice_proof: CultivationChoiceProof | None = None


class CultivationProgression(Model):
    """Ordered rank definitions with explicit predecessor and camp constraints."""

    ranks: Annotated[list[CultivationRank], Field(min_length=1)]


class CurrencyExchange(Model):
    """Coin exchange terms and optional ingot operations."""

    rate: Amount
    fee: Balance
    allow_silver_ingots: bool | None = None
    allow_gold_ingots: bool | None = None
    gold_coins_per_gold_ingot: Amount | None = None
    silver_ingots_per_gold_ingot: Amount | None = None

    @model_validator(mode="after")
    def validate_ingot_targets(self):
        """Require permission to spend Gold Ingots for any new target rate.

        Returns:
            The validated currency exchange profile.

        Raises:
            ValueError: A target rate was configured without Gold Ingot spending.
        """
        if self.allow_gold_ingots is not True and (
            self.gold_coins_per_gold_ingot is not None or self.silver_ingots_per_gold_ingot is not None
        ):
            raise ValueError("Gold Ingot target rates require allow_gold_ingots=true")
        return self


class TournamentLottery(Model):
    """Scene and reward for the tournament exercise."""

    scene_class: Id
    radius: Distance
    stone_id: Id


class ChatWorld(Model):
    """One named world in the chat directory."""

    id: Id
    name: Name


class BigWorldChat(Model):
    """Chat visibility and optional local relay."""

    server_level: Count
    minimum_server_level: Count
    minimum_role_level: Count
    cooldown_seconds: Count
    worlds: list[ChatWorld] | None = None
    relay_directory: Name | NullMarker | None = None
    relay_peers: list[Id] | None = None


class ChatEnergy(Model):
    """Role chat costs and energy replenishment rules."""

    world_cost: Count = 10
    bigworld_cost: Count = 20
    daily_amount: Count = 100
    daily_min_level: Count = 15
    limit: Id = 5000
    per_activity_point: Count = 1
