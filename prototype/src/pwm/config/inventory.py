"""Inventory fixture layouts, separating table selections from authored item data."""

from typing import Annotated

from pydantic import Field, model_validator

from pwm.config.base import Model
from pwm.config.profile_fields import Balance, Count, Id, IdKey, IndexKey, Pair

FASHION_COLOR_SLOTS = 50


class TimedMount(Model):
    """Timed mount appearance attached to a usable item."""

    fashion_id: Id
    color_id: Count
    duration_seconds: Id
    mount_id: Id | None = None
    color_count: Annotated[int, Field(gt=0, le=FASHION_COLOR_SLOTS)] | None = None


class Item(Model):
    """Item grant flags shared by authored items and table selections."""

    bound: bool
    discardable: bool | None = None


class SelectedItem(Item):
    """Server decisions for an item whose metadata is supplied by the CDN."""

    costume_visual: Id | None = None
    equipment_slot: Count | None = None
    strength_bonus: Id | None = None
    physical_attack_bonus: Pair | None = None


class AuthoredItem(Item):
    """Self-contained item definition in an offline exercise."""

    max_stack: Id
    min_level: Count | None = None
    max_level: Id | None = None
    restore_hp: Id | None = None
    restore_mp: Id | None = None
    restore_vigor: Id | None = None
    grant_contribution: Id | None = None
    mount_skin: TimedMount | None = None
    costume: Id | None = None
    costume_visual: Id | None = None
    cooldown_id: Id | None = None
    cooldown_ms: Id | None = None
    can_batch_use: bool | None = None


class EquipmentSet(Model):
    """Equipment membership threshold and bonuses."""

    item_ids: list[Id]
    pieces: Id
    strength_bonus: Id | None = None
    physical_critical_rate_bonus_bp: Id | None = None


class RefinementStep(Model):
    """Material requirement at one refinement level."""

    material_quantity: Id
    min_level: Id


class Refinement(RefinementStep):
    """Backpack refinement costs and optional NPC requirements."""

    item_id: Id | None = None
    item_ids: Annotated[list[Id], Field(min_length=1)] | None = None
    material_id: Id
    npc_data_id: Id | None = None
    npc_radius: Id | None = None
    ladder: list[RefinementStep] | None = None
    extra_ladder_by_item: dict[IdKey, Annotated[list[RefinementStep], Field(min_length=1)]] | None = None
    allow_transfer: bool | None = None
    allow_auto: bool | None = None
    physical_attack_bonus_by_rank: list[Count] | None = None

    @model_validator(mode="after")
    def distinct_targets(self):
        """Require one singular or grouped target selection.

        Returns:
            The validated refinement profile.

        Raises:
            ValueError: Target declarations are missing, ambiguous or repeated.
        """
        if (self.item_id is None) == (self.item_ids is None):
            raise ValueError("Refinement requires exactly one target selection")
        if self.item_ids is not None and len(set(self.item_ids)) != len(self.item_ids):
            raise ValueError("Refinement targets must be distinct")
        return self


class GemSocket(Model):
    """Equipment or role gem slot and applicable bonuses."""

    item_id: Id
    gem_id: Id
    strength_bonus: Count
    min_level: Count | None = None
    physical_attack_bonus: Count | None = None
    native_role_slot: bool | None = None


class SocketLoadout(Model):
    """Bound weapon and compatible role-slot gem for one profession."""

    item_id: Id
    gem_id: Id
    physical_attack_bonus: Count = 0


class TrainingSocket(Model):
    """Reusable native weapon slot with its workshop loadouts."""

    min_level: Id
    loadouts: Annotated[dict[IndexKey, SocketLoadout], Field(min_length=1)]


class Container(Model):
    """Equipped bag capacity and optional client display choices."""

    item_id: Id
    slots: Id
    advertise_kitpack: bool | None = None
    native_sack_slot: bool | None = None


class AutoPrice(Model):
    """Net sale price and minimum role level."""

    price: Id
    min_level: Id


class AutoSell(Model):
    """Per-destination selling conditions."""

    market: dict[IdKey, AutoPrice] | None = None
    pavilion: dict[IdKey, AutoPrice] | None = None


class FestivalOffer(Model):
    """Per-exchange input amounts and an optional limit."""

    materials: dict[IdKey, Id]
    limit: Id | None = None


class Festival(Model):
    """Legacy timed festival profile for an isolated exercise."""

    run_id: Id
    starts_at: Balance
    ends_at: Balance
    offers: dict[IdKey, FestivalOffer]
    limit: Id | None = None


Choices = Annotated[list[Id], Field(min_length=2, max_length=2)]


class RewardBox(Model):
    """Two ordered grants for a player-selected reward."""

    item_id: Id
    choices: Choices
    quantities: Choices | None = None
    allow_stack: bool | None = None


class Backpack(Model):
    """Backpack settings independent of the catalog source."""

    slots: Id
    refinement: Refinement | None = None
    chat_frame: bool | None = None
    gem_socket: GemSocket | None = None
    training_socket: TrainingSocket | None = None
    reward_box: RewardBox | None = None
    auto_sell: AutoSell | None = None


class AuthoredBag(Backpack):
    """Local exercise with a complete item catalog."""

    items: dict[IdKey, AuthoredItem]
    container: Container | None = None
    festival: Festival | None = None


class CatalogBag(Backpack):
    """Selection of external table rows, without duplicated stack counts or level limits."""

    items: dict[IdKey, SelectedItem]
    equipment_set: EquipmentSet | None = None
    physical_attack_base: Pair | None = None
    paperclip_book_silver: Id | None = None


Bag = AuthoredBag | CatalogBag
