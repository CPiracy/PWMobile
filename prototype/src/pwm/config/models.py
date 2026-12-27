"""Typed server settings and additions to client-supplied game data."""

from collections import Counter
from collections.abc import Callable, Set
from decimal import Decimal
from math import fsum
from typing import Annotated, Literal

from pydantic import (
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    ValidationError,
    field_validator,
    model_validator,
)

from pwm.config.base import Model, Name
from pwm.config.profile_fields import Balance, Count, Distance, Id, IdKey, ItemAmount, Point
from pwm.config.scenario import Scenario
from pwm.config.skills import PneumaFormation
from pwm.config.trade import stall_percent


def _numeric_key(value):
    """Convert canonical TOML numeric keys before strict integer validation.

    Args:
        value: Mapping key read from a table or supplied by Python.

    Returns:
        An integer for a canonical decimal key, otherwise the original value.
    """
    if isinstance(value, str) and value.isascii() and value.isdecimal() and (value == "0" or not value.startswith("0")):
        return int(value)
    return value


Key = Annotated[PositiveInt, BeforeValidator(_numeric_key)]
ShopIndex = Annotated[NonNegativeInt, BeforeValidator(_numeric_key)]
Port = Annotated[int, Field(ge=0, le=65535)]
Probability = Annotated[float, Field(ge=0, le=1)]
Delivery = Literal["bag", "mail", "bag_or_mail"]


class ClientSettings(Model):
    """Enable the client API with a public name and bounded server-side policy."""

    model_config = ConfigDict(hide_input_in_errors=True)

    name: Annotated[Name, Field(max_length=80)]
    access_seconds: Annotated[PositiveInt, Field(le=86400)] = 3600
    refresh_seconds: Annotated[PositiveInt, Field(le=365 * 86400)] = 30 * 86400
    challenge_seconds: Annotated[PositiveInt, Field(le=900)] = 120
    attempt_limit: Annotated[PositiveInt, Field(le=100)] = 10
    cooldown_seconds: Annotated[PositiveInt, Field(le=86400)] = 60

    @field_validator("name")
    @classmethod
    def display_name(cls, value):
        """Require printable text without leading or trailing whitespace."""
        if not value.isprintable() or value != value.strip():
            raise ValueError("Use a printable name without leading or trailing spaces")
        return value


NoticeLocale = Annotated[str, Field(pattern=r"^[A-Z]{2,3}$")]


class NoticeText(Model):
    """Provide one plain-text translation with no record delimiters."""

    title: Name
    body: Name

    @field_validator("title", "body")
    @classmethod
    def validate_text(cls, value):
        """Reject markup, control characters, empty text, and field separators.

        Args:
            value: A translated title or body.

        Returns:
            Validated text.

        Raises:
            ValueError: The text cannot be embedded in the notice record.
        """
        if not value.strip() or not value.isprintable() or any(char in value for char in "<>&^"):
            raise ValueError("Notice text must be printable plain text without markup or delimiters")
        return value


class NoticeSettings(Model):
    """Control the generated notice represented by the public resource endpoint."""

    mode: Literal["localized", "no-content"]
    translations: dict[NoticeLocale, NoticeText] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_mode(self):
        """Require translations only for the localized response mode.

        Returns:
            The validated notice settings.

        Raises:
            ValueError: The mode and translation mapping disagree.
        """
        if (self.mode == "localized") != bool(self.translations):
            raise ValueError("Localized notices require translations; no-content accepts none")
        return self


class Server(Model):
    """Optional launch settings without runtime defaults."""

    model_config = ConfigDict(hide_input_in_errors=True)

    database: Name | None = None
    api_port: Port | None = None
    game_port: Port | None = None
    cdn_port: Port | None = None
    cdn_root: Name | None = None
    notice: NoticeSettings | None = None
    allow_registration: bool | None = None
    require_acceptance_profile: bool | None = None
    world_status: Literal["unlabeled", "smooth", "full", "offline"] | None = None
    client: ClientSettings | None = None

    @field_validator("database")
    @classmethod
    def persistent_database(cls, value):
        """Keep the reserved SQLite name from becoming a relative file path."""
        if value == ":memory:":
            raise ValueError("Use a SQLite file instead of :memory: across multiple connections")
        return value


class MentorPilot(Model):
    """Opt-in rules for authored bilateral apprenticeship offers."""

    mentor_min_level: PositiveInt
    mentor_prerequisite: PositiveInt | None = None
    missions: list[PositiveInt] = Field(min_length=1)


class TreasureMap(Model):
    """Server-authored site and reward for an owned treasure map."""

    item_id: Id
    scene_class: Id
    position: Point
    radius: Distance
    min_level: Id
    silver: Balance
    hunts: dict[IdKey, Id] = Field(default_factory=dict)


class EngravingRank(Model):
    """Cost, advancement and combat value for one engraving rank."""

    material_id: Id
    material_count: Id
    silver: Balance
    experience: Id
    gain: Id
    value: Count


class EngravingRule(Model):
    """Attach an available engraving attribute to an equipped slot."""

    equipment_slot: Count
    attribute_id: Literal[8, 9, 11, 12]
    professions: Annotated[list[Count], Field(min_length=1)]
    ranks: Annotated[list[EngravingRank], Field(min_length=1, max_length=9)]


class Engraving(Model):
    """Enable the role's equipment-slot advancement."""

    min_level: Id
    min_cultivation: Count = 0
    rules: Annotated[list[EngravingRule], Field(min_length=1)]


class RecastRule(Model):
    """Price and candidate range for a catalogued equipment template."""

    item_id: Id
    material_id: Id
    material_count: Id
    silver: Balance
    attribute: Literal[7, 10]
    min_value: Id
    max_value: Id


class Recast(Model):
    """Enable paid single-attribute equipment recasting."""

    min_level: Id
    rules: Annotated[list[RecastRule], Field(min_length=1)]


class SupplySlot(ItemAmount):
    """One stack accepted at the guild's supply desk."""

    contribution: Id


class SupplyMilestone(Model):
    """A claimable bonus for the number of different slots filled today."""

    delivered: Id
    contribution: Id


class GuildSupplies(Model):
    """Personal daily orders at an existing guild base contact."""

    npc_id: Id
    radius: Distance
    minimum_level: Id
    slots: Annotated[list[SupplySlot], Field(min_length=1, max_length=8)]
    rewards: Annotated[list[SupplyMilestone], Field(min_length=1, max_length=3)]

    @model_validator(mode="after")
    def validate_order(self):
        """Check that the last bonus requires every advertised supply.

        Returns:
            This validated daily board.

        Raises:
            ValueError: Milestones repeat, regress or end before the last item.
        """
        counts = [reward.delivered for reward in self.rewards]
        if counts != sorted(set(counts)) or counts[-1] != len(self.slots):
            raise ValueError("Guild supply milestones must increase and end at the final slot")
        return self


class Game(Model):
    """World rules independent of content records."""

    day_start: Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] | None = None
    week_start: Annotated[int, Field(ge=1, le=7)] | None = None
    world_energy: NonNegativeInt | None = None
    private_energy: NonNegativeInt | None = None
    invite_seconds: Annotated[PositiveInt, Field(le=2**31 - 1)] | None = None
    breakthrough_bonus: Annotated[float, Field(gt=0, le=1, multiple_of=0.01)] | None = None
    fate_pack: bool = False
    pneuma_formation: PneumaFormation | None = None
    discard: Literal["deny", "destroy", "drop"] | None = None
    ground_seconds: Annotated[PositiveInt, Field(le=2**31 - 1)] | None = None
    pickup_protection_seconds: Annotated[NonNegativeInt, Field(le=2**31 - 1)] | None = None
    mentor: MentorPilot | None = None
    guild_supplies: GuildSupplies | None = None
    treasure_maps: list[TreasureMap] = Field(default_factory=list)
    engraving: Engraving | None = None
    recast: Recast | None = None


class Item(Model):
    """Reference to a stack in the selected item catalog."""

    id: PositiveInt
    quantity: PositiveInt


class RewardItem(Item):
    """One draw, guaranteed if no probability is given."""

    chance: Probability | None = None


class Reward(Model):
    """Ordered draws for a single reward option."""

    roll: Literal["one", "independent"] = "independent"
    items: list[RewardItem] = Field(min_length=1)

    @model_validator(mode="after")
    def check_total(self):
        """Check the mutually exclusive probability budget.

        Returns:
            The validated reward.

        Raises:
            ValueError: If the total exceeds one.
        """
        if self.roll == "one" and fsum(row.chance or 0 for row in self.items) > 1:
            raise ValueError("Exclusive chances cannot exceed one")
        return self

    def draw(self, random: Callable[[], float]) -> dict[int, int]:
        """Draw once per row or once per exclusive group.

        Args:
            random: Source of uniform samples in [0, 1).

        Returns:
            Quantities grouped by item after all draws. Any unused probability
            leaves just the guaranteed items.
        """
        result = Counter()
        pick = random() if self.roll == "one" and any(row.chance is not None for row in self.items) else None
        threshold = 0.0
        for row in self.items:
            if row.chance is not None:
                if self.roll == "independent":
                    if random() >= row.chance:
                        continue
                else:
                    threshold += row.chance
                    if pick is None or pick >= threshold:
                        continue
                    pick = None
            result[row.id] += row.quantity
        return dict(result)


class Loot(Reward):
    """Repeat the complete drop table once per configured roll."""

    rolls: Annotated[PositiveInt, Field(le=100)] = 1

    @model_validator(mode="before")
    @classmethod
    def from_reward(cls, value):
        """Accept an existing single-draw reward from the editor."""
        return value.model_dump() if type(value) is Reward else value


class RewardOptions(Model):
    """Ordered options; a single option needs no player input."""

    choice: Literal["choose_one"] = "choose_one"
    rewards: list[Reward] = Field(min_length=1)


class Offer(Item):
    """A server-defined shop offer, optionally limited by world day or week."""

    currency: NonNegativeInt
    price: PositiveInt
    limit: PositiveInt | None = None
    period: Literal["day", "week"] | None = None

    @model_validator(mode="after")
    def check_period(self):
        """Require a purchase limit for any explicit reset period."""
        if self.period is not None and self.limit is None:
            raise ValueError("Shop period requires a limit")
        return self


class Economy(Model):
    """Server-defined offers, rates and delivery preferences."""

    shop: dict[ShopIndex, Offer] = Field(default_factory=dict)
    silver_per_ingot: Annotated[PositiveInt, Field(le=2**31 - 1)] | None = None
    auction_commission: Probability | None = None
    stall_commission: Probability | None = None
    delivery: dict[Literal["purchase", "craft", "auction", "reward", "event"], Delivery] = Field(default_factory=dict)

    @field_validator("stall_commission")
    @classmethod
    def validate_stall_precision(cls, fraction):
        """Keep the original fraction after checking it against the market percentage."""
        if fraction is not None:
            stall_percent(fraction)
        return fraction

    @field_validator("auction_commission")
    @classmethod
    def validate_auction_precision(cls, fraction):
        """Keep shared auction charges representable as exact basis points.

        Args:
            fraction: Commission as a fraction of the winning bid.

        Returns:
            Unmodified rate.

        Raises:
            ValueError: More than four fractional digits are required.
        """
        if fraction is not None:
            points = Decimal(str(fraction)) * 10000
            if points != points.to_integral_value():
                raise ValueError("auction_commission must use whole basis points (steps of 0.0001)")
        return fraction

    @property
    def auction_basis_points(self):
        """Return the configured integer rate, preserving an explicit zero."""
        if self.auction_commission is None:
            return None
        return int(Decimal(str(self.auction_commission)) * 10000)


class Craft(Model):
    """Missing yields by recipe or decomposition rule ID."""

    gather: dict[Key, Reward] = Field(default_factory=dict)
    produce: dict[Key, Reward] = Field(default_factory=dict)
    combine: dict[Key, Reward] = Field(default_factory=dict)
    decompose: dict[Key, Reward] = Field(default_factory=dict)


class Event(Model):
    """Per-run exchange settings."""

    start: Name | None = None
    end: Name | None = None
    limit: PositiveInt | None = None
    materials: list[Item] = Field(default_factory=list)
    rewards: list[Reward] = Field(default_factory=list)


class Settings(Model):
    """Combined local additions, independent of file layout and client catalogs."""

    model_config = ConfigDict(hide_input_in_errors=True)

    server: Server = Field(default_factory=Server)
    scenario: Scenario = Field(default_factory=Scenario)
    game: Game = Field(default_factory=Game)
    economy: Economy = Field(default_factory=Economy)
    craft: Craft = Field(default_factory=Craft)
    loot: dict[Key, Loot] = Field(default_factory=dict)
    events: dict[Key, Event] = Field(default_factory=dict)
    quests: dict[Key, RewardOptions] = Field(default_factory=dict)

    @model_validator(mode="after")
    def inline_outputs(self):
        """Require one source for every result omitted by an inline profile."""
        missing = []
        profile = self.scenario.profiles.craft
        if profile is not None and not isinstance(profile, str):
            source, recipe = profile.source, profile.recipe
            if (source.item_id is None or source.quantity is None) and source.pos_id not in self.craft.gather:
                missing.append((("craft", "source"), f"craft.gather.{source.pos_id}"))
            if recipe.quantity is None and recipe.item_id not in self.craft.produce:
                missing.append((("craft", "recipe"), f"craft.produce.{recipe.item_id}"))
        combine = self.scenario.profiles.item_combine
        if isinstance(combine, dict):
            for key, formula in combine.items():
                if formula.product is None and int(key) not in self.craft.combine:
                    missing.append((("item_combine", key), f"craft.combine.{key}"))
        if missing:
            raise ValidationError.from_exception_data(
                type(self).__name__,
                [
                    {
                        "type": "value_error",
                        "loc": ("scenario", "profiles", *path),
                        "ctx": {"error": ValueError(f"Missing {rule}")},
                    }
                    for path, rule in missing
                ],
            )
        return self

    def check_items(self, catalog: Set[int]):
        """Check item references independently of TOML loading.

        Args:
            catalog: Known item identifiers for this client version.

        Raises:
            ValueError: If any referenced items are unknown.
        """
        missing = [f"{path}.id: {item.id}" for path, item in _items(self, "") if item.id not in catalog]
        if missing:
            raise ValueError("Unknown catalog items: " + ", ".join(missing))


def _items(value, path):
    """Walk item references while retaining their model path.

    Args:
        value: Model or collection to inspect.
        path: Current key prefix.

    Yields:
        The fully qualified path and referenced item.
    """
    if isinstance(value, Item):
        yield path, value
        return
    if isinstance(value, Model):
        value = dict(value)
    if isinstance(value, (list, dict)):
        for key, child in enumerate(value) if isinstance(value, list) else value.items():
            yield from _items(child, f"{path}.{key}" if path else str(key))
