"""Typed manual, crafting, companion and equipment profile inputs."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from pwm.config.base import Model
from pwm.config.profile_fields import (
    Amount,
    Balance,
    Count,
    Distance,
    Id,
    IdKey,
    IndexKey,
    ItemAmount,
    NullMarker,
    Pair,
    Point,
)

GuidKey = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,19}$")]
RecipeKey = Annotated[str, Field(pattern=r"^[0-9]{1,10}$")]
PneumaAttribute = Literal["max_hp", "evasion", "magical_critical_resistance"]
PneumaRankValues = Annotated[list[Count], Field(min_length=1, max_length=6)]
PneumaSlot = Annotated[int, Field(ge=0, lt=5)]


class PneumaCombination(Model):
    """Bonuses awarded when a single formation holds the specified cards."""

    cards: Annotated[list[Id], Field(min_length=2, max_length=5)]
    bonuses: Annotated[dict[PneumaAttribute, Id], Field(min_length=1)]


class PneumaFormation(Model):
    """Unlocked formations and the personal effects of supported card ranks."""

    slots: Annotated[
        dict[IndexKey, Annotated[list[PneumaSlot], Field(min_length=1, max_length=5)]], Field(min_length=1)
    ]
    cards: Annotated[dict[IdKey, dict[PneumaAttribute, PneumaRankValues]], Field(min_length=1)]
    combinations: dict[IdKey, PneumaCombination] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_members(self):
        """Require usable positions and combinations backed by configured cards.

        Returns:
            The validated formation profile.

        Raises:
            ValueError: A slot or combination refers to an invalid position or card.
        """
        if any(int(formation) >= 10 or len(slots) != len(set(slots)) for formation, slots in self.slots.items()):
            raise ValueError("Pneuma formations require distinct slots in formations 0 through 9")
        if any(int(key) >= 2**31 for key in self.cards.keys() | self.combinations.keys()):
            raise ValueError("Pneuma card and combination IDs must fit a positive int32")
        for rule in self.combinations.values():
            if len(rule.cards) != len(set(rule.cards)) or any(str(card) not in self.cards for card in rule.cards):
                raise ValueError("Pneuma combinations require distinct configured cards")
        return self


class Combine(Model):
    """Single material recipe."""

    material: Id
    quantity: Id
    product: Id | None = None


class TwoMaterials(Combine):
    """Combine recipe with a second required stack."""

    second_material: Id
    second_quantity: Id


ItemCombine = dict[RecipeKey, Combine | TwoMaterials]


class Node(Model):
    """One ordered meridian slot and its prerequisites."""

    slot_id: Id
    cost: Id
    requires: Id | None = None
    requires_any: list[Id] | None = None
    luck_bonus: Id | None = None
    critical_bonus: Id | None = None


class BookSalvage(Model):
    """Reserve and reward for duplicate first-rank books."""

    book_id: Id
    reserve: Count
    reward_id: Id


class Meridians(Model):
    """Manual progression and optional learning or salvage resources."""

    manual_id: Id
    manual_level: Id
    min_role_level: Id
    material_id: Id
    nodes: list[Node]
    upgrade_cost: Id | None = None
    learn_material_id: Id | None = None
    page_item_id: Id | None = None
    page_salvage: ItemAmount | None = None
    rank_one_salvage: BookSalvage | None = None


class BookUpgrade(ItemAmount):
    """Requirements and total bonuses for the second rank."""

    luck_bonus: Id
    silver_cost: Count | None = None
    max_hp_bonus: Id | None = None


class BookRecipe(ItemAmount):
    """Book composition material and silver debit."""

    silver_cost: Count


class Book(Model):
    """Sacred book bonuses and optional recipes."""

    item_id: Id
    luck_bonus: Count
    upgrade: BookUpgrade | NullMarker | None = None
    compose: BookRecipe | None = None
    max_hp_bonus: Id | None = None
    equip_physical_bonus: bool | None = None


class Source(Model):
    """Resource node with optional outputs supplied by craft.gather."""

    item_id: Id | None = None
    quantity: Id | None = None

    scene_class: Id
    pos_id: Id
    index: Count
    position: Point
    radius: Distance
    vigor: Id
    skill_level: Id
    skill_type: Id | None = None
    rich: bool | None = None
    respawn_seconds: Id | NullMarker | None = None


class AdditionalSource(Source):
    """Gathering group with its explicitly configured output."""

    item_id: Id
    quantity: Id


class Byproduct(ItemAmount):
    """Optional item granted in addition to the main product."""

    chance: int | float


class Recipe(Model):
    """Recipe with an optional batch size supplied by craft.produce."""

    item_id: Id
    quantity: Id | None = None

    material_id: Id
    material_quantity: Id
    vigor: Id
    skill_level: Id
    skill_type: Id | None = None
    byproduct: Byproduct | NullMarker | None = None


class AdditionalRecipe(Recipe):
    """Full recipe for a product other than the world gathering recipe."""

    quantity: Id


class RankCost(Model):
    """Life skill rank threshold and debits."""

    player_level: Id
    contribution: Count
    silver: Count


class RankUp(Model):
    """Life skill prices keyed by the original skill and rank code."""

    starting_contribution: Count
    rows: dict[IdKey, RankCost]


class Craft(Model):
    """Authored source, recipes and optional progression rules."""

    starting_vigor: Count
    min_role_level: Id
    gather_level: Count
    cooking_level: Count
    fishing_level: Count | None = None
    lucky_level: Count | None = None
    potion_level: Count | None = None
    source: Source
    additional_sources: list[AdditionalSource] | None = None
    recipe: Recipe
    additional_recipes: list[AdditionalRecipe] | None = None
    rank_up: RankUp | NullMarker | None = None
    gather_limit: Id | NullMarker | None = None
    make_limit: Id | NullMarker | None = None
    ap_caps: dict[IdKey, Id] | None = None
    vigor_cap: Id | None = None


class Slot(ItemAmount):
    """Constellation slot with an optional previous-rank threshold."""

    slot_id: Id
    max_rank: Id | None = None
    previous_min_rank: Id | None = None
    silver_cost: Balance | None = None


class Properties(Model):
    """Base and elemental values shown by the shift preview."""

    element_id: Id
    element_value: Id
    base_id: Id
    base_value: Id


class StarShift(Model):
    """Preview and replacement values for one slot."""

    slot_id: Id
    initial: Properties
    replacement: Properties
    material: ItemAmount | NullMarker | None = None


class Constellation(Model):
    """Ordered slots and optional Star Shift for one planet."""

    planet_id: Id
    minimum_level: Id
    slots: list[Slot]
    star_shift: StarShift | NullMarker | None = None


class Feed(Model):
    """Material and thresholds for feeding an equipped star."""

    star_id: Id
    item_id: Id
    points: Id
    limit: Id
    level_up_at: Id | None = None
    weekly_limit: Id | None = None
    initial_exp: Id | None = None


class Starplate(Model):
    """Star levels, trait threshold and optional upgrades."""

    item_id: Id
    min_star_level: Id
    stars: dict[IdKey, Id]
    experience_feed: Feed | NullMarker | None = None
    balance_upgrade: bool | None = None


class Card(Model):
    """Owned card and its eligible display slots."""

    guid: Amount
    card_id: Id
    slots: list[Count]


class Resonance(Model):
    """Critical bonus for a complete combination of cards."""

    card_ids: list[Id]
    critical_bonus: Id


class CardFormation(Card):
    """Primary and optional supplemental cards for one role."""

    role_id: Amount
    additional_cards: list[Card] | None = None
    array_count: Id | None = None
    upgrade: ItemAmount | NullMarker | None = None
    rank_material_guid: Amount | None = None
    reward_mission_id: Id | None = None
    resonance: Resonance | None = None


class Companion(Model):
    """Quest companion with optional mutation data."""

    mission_id: Id
    data_id: Count
    mutant: bool | None = None
    variant_level: Id | None = None
    egg_item: Id | None = None


Companions = dict[GuidKey, Id | Companion]


class CharmUpgrade(ItemAmount):
    """Contribution of one charm upgrade."""

    strength: Id


class FateCharms(Model):
    """Slot compatibility, requirements and deployed companion rates."""

    slots: dict[IndexKey, list[Id]]
    strength: Id
    resonance_strength: Id
    resonance_items: list[Id] | None = None
    upgrade: CharmUpgrade
    slot_missions: dict[IndexKey, Id] | None = None
    slot_levels: dict[IndexKey, Id] | None = None
    slot_companions: dict[IndexKey, Id] | None = None
    companion_rates: dict[GuidKey, Id] | None = None
    native_wire: bool | None = None


class TrainingCost(Model):
    """Guild contribution and silver requirements for a single rank."""

    contribution: Id
    silver: Amount


class Training(Model):
    """Guild training thresholds and rank costs."""

    attribute_index: Count
    guild_limits: dict[GuidKey, Id]
    rank_costs: list[TrainingCost]
    basic_damage_per_rank: Id | None = None
    guild_hall_levels: dict[GuidKey, Id] | None = None


class Talisman(Model):
    """Shard activation and surplus conversion for one talisman."""

    data_id: Id
    server_level: Id
    shard: Id
    quantity: Id
    silver: Id
    reward: Id
    yield_per_shard: Id


class ArtifactUpgrade(ItemAmount):
    """Artifact upgrade cost and resulting bonuses."""

    silver_cost: Count | None = None
    max_hp_bonus: Count | None = None
    equipped_rating: Count | None = None


class Acquisition(Model):
    """Bag material that unlocks an artifact at one inventory position."""

    item_id: Id
    position: Count


class SyncCost(ItemAmount):
    """Requirements for an artifact sync upgrade."""

    silver_cost: Id
    minimum_xiu_zhen: Id


class Salvage(Model):
    """Reward for recycling an artifact within the configured level range."""

    max_sync_level: Id
    reward_id: Id
    quantity: Id


class Temper(Model):
    """Capacity and optional salvage terms for stored artifacts."""

    item_id: Id
    capacity: Id
    minimum_server_level: Id | None = None
    salvage: Salvage | NullMarker | None = None


class Artifact(Model):
    """Artifact catalog row and optional sync progression."""

    minimum_level: Id
    quality: Count
    color: Count
    base_level: Count
    max_hp_bonus: Count | None = None
    equipped_rating: Count | None = None
    upgrade_material: ArtifactUpgrade | NullMarker | None = None
    acquisition_material: Acquisition | NullMarker | None = None
    initial_sync_level: Count | NullMarker | None = None
    sync_cost: SyncCost | NullMarker | None = None
    sync_physical_attack: Pair | NullMarker | None = None
    sync_rating: Pair | NullMarker | None = None
    temper: Temper | None = None


class Artifacts(Model):
    """Artifact capacity and catalog keyed by data ID."""

    capacity: Id
    artifacts: dict[IdKey, Artifact]
