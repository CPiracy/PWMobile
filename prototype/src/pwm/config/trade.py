"""Typed trade and milestone inputs, before item resolution and world checks."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, NonNegativeInt, PositiveInt, field_validator

from pwm.config.base import Model, Name
from pwm.config.profile_fields import Amount, Balance, Count, Distance, Id, IdKey, IndexKey, ItemAmount, VoucherCode

Hour = Annotated[int, Field(ge=0, lt=24)]
Timestamp = Annotated[int, Field(gt=0, lt=2**53)]


class Vendor(Model):
    """Location of a shop or market NPC."""

    scene_class: Id
    npc_data_id: Id
    radius: Distance
    starting_balances: dict[IndexKey, Balance]


class ShopOffer(Model):
    """Purchase and resale terms for an authored shop slot."""

    item_id: Id
    buy_currency: Count
    buy_price: Id
    sell_currency: Count
    sell_price: Count
    min_level: Count | None = None
    profession: int | None = None
    daily_limit: Id | None = None
    daily_limit_scope: Literal["role", "account"] | None = None


class Resale(Model):
    """Price of an item accepted by the NPC."""

    currency: Count
    price: Count


class Shop(Vendor):
    """Legacy NPC shop with optional extra catalogs and buyback."""

    shop_id: Id
    offers: dict[IndexKey, ShopOffer]
    catalogs: dict[IdKey, dict[IndexKey, ShopOffer]] | None = None
    buyback: bool | None = None
    resale: dict[IdKey, Resale] | None = None


class SystemMarket(Model):
    """Authored categories of item references with a shared page capacity."""

    page_size: Id
    categories: dict[Name, list[Id]]

    @field_validator("categories")
    @classmethod
    def unique_items(cls, categories):
        """Reject repeated item references within the same category.

        Args:
            categories: Ordered references grouped by category name.

        Returns:
            The same categories and item order, including empty categories.

        Raises:
            ValueError: A category repeats an item reference.
        """
        for name, items in categories.items():
            if len(set(items)) != len(items):
                raise ValueError(f"Duplicate item references in system market category {name}")
        return categories


class MountedSystemMarket(Model):
    """Select stock in operator order using categories supplied by the item table."""

    page_size: Id
    firm_items: list[Id]
    native_prices: dict[IdKey, Id] | None = None

    @field_validator("firm_items")
    @classmethod
    def unique_stock(cls, items):
        """Keep each selected item on exactly one page.

        Args:
            items: Ordered item IDs.

        Returns:
            The original selection.

        Raises:
            ValueError: An item occurs more than once.
        """
        if len(set(items)) != len(items):
            raise ValueError("Duplicate system market item")
        return items


class PricedStack(Model):
    """One displayed price and discount for a stack of items."""

    item_id: Id
    stack: Id
    price: Id
    discount: Id


class MallOffer(PricedStack):
    """Offer with distinct availability and discount periods."""

    sell_start: int
    sell_end: int
    sale_start: int
    sale_end: int


class Mall(Model):
    """Mall catalog and starting YuanBao balance."""

    starting_yuanbao: Balance
    offers: dict[IdKey, MallOffer] = Field(min_length=1)


class DailyOffer(PricedStack):
    """Daily shop offer including its presentation order."""

    limit: Id
    expires_at: Timestamp
    starts_at: NonNegativeInt | None = None
    show_sort: Id
    shop_type: Count
    max_level: Id | None = None


class LimitShop(Model):
    """Versioned daily shop, including the zero slot."""

    version: Id
    starting_bound_ingots: Balance
    offers: dict[IndexKey, DailyOffer] = Field(min_length=1)
    enabled: bool | None = None


class ShopRotation(Model):
    """Rotation of visible pages in a limited shop."""

    starts_at: NonNegativeInt
    page_size: PositiveInt
    period_seconds: PositiveInt


class LimitOffer(Model):
    """Limited offer with an optional currency and a permanent or timed window."""

    shop_type: Id
    tab_type: Count
    item_id: Id
    price: Id
    limit: Id
    expires_at: Literal[-1] | Timestamp
    min_level: Id
    currency: Count | None = None
    include_in_rotation: bool | None = None


class CommonLimitShop(Model):
    """Common limited shop and its optional weekly schedule."""

    starting_silver: Balance
    starting_zhenbao_coin: Balance | None = None
    offers: dict[IdKey, LimitOffer] = Field(min_length=1)
    weekly_quota: bool | None = None
    rotation: ShopRotation | None = None


class TokenOffer(Model):
    """Event reward paid for in tokens."""

    goods_id: Id
    save_index: Count
    item_id: Id
    stack: Id
    count_limit: Id
    min_level: Id
    price: Id


class TokenShop(Model):
    """Timed token sale and redemption terms."""

    version: Id
    start: int
    end: int
    min_level: Id
    starting_yuanbao: Balance
    coin_price: Id
    coin_limit: Id
    token_limit: Id
    max_save_index: Count
    offer: TokenOffer
    enabled: bool | None = None


class ExchangeOffer(Model):
    """Daily redemption limit, purchase size and binding state."""

    item_id: Id
    price: Id
    daily_limit: Id
    max_purchase: Id
    min_level: Id
    bound: bool


class Exchange(Model):
    """Currency offers for Hero's Order and stone exchanges."""

    starting_glory_coins: Balance
    offers: dict[IdKey, ExchangeOffer]
    day_start_hour_utc: Hour | None = None


def stall_percent(fraction):
    """Convert the stall commission without rounding a fractional percentage.

    Args:
        fraction: Share of a sale retained by the stall.

    Returns:
        The whole percentage used by the market.

    Raises:
        ValueError: The rate cannot be represented or leaves the seller nothing.
    """
    if type(fraction) in (float, int) and 0 <= fraction < 1:
        percent = Decimal(str(fraction)) * 100
        if percent == int(percent):
            return int(percent)
    raise ValueError("economy.stall_commission must represent a whole percent below 100%")


class MarketItem(Model):
    """Player stall price and capacity limits."""

    quota: Id
    currency: Count
    price_min: Id
    price_max: Id
    price_step: int


class Market(Vendor):
    """Trading hours, fees and quotas for the market exercise."""

    seller_quotas: dict[IdKey, Amount]
    open_windows: list[Annotated[list[int], Field(min_length=2, max_length=2)]]
    offset_minutes: int
    items: dict[IdKey, MarketItem]
    slots: Id
    listing_tax: Count
    deal_tax: Annotated[Count, Field(lt=100)] | None = None
    approval_delay_seconds: NonNegativeInt | None = None
    resale_cooldown_seconds: NonNegativeInt | None = None


class Auction(Model):
    """World auction eligibility, fee and price settings."""

    max_lots: Id
    base_min: Id
    base_max: Id
    buyout_min: Id
    buyout_max: Id
    fee_rate: Count
    max_fee: Count
    step_percent: Id
    presentation_seconds: Id
    items: list[Id]
    starting_silver: Balance
    buyout_starting_balance: Balance | None = None


class Gift(Model):
    """One launch reward with items, silver or both."""

    items: list[ItemAmount] | None = None
    silver: Id | None = None


class Gifts(Model):
    """Ordered launch rewards and an optional UTC offset."""

    rewards: list[Gift]
    utc_offset_minutes: int | None = None


class Silver(Model):
    """A sign-in day granting silver."""

    silver: Id


class LateSignIn(Model):
    """Catch-up cost and maximum number of uses."""

    activity_points: Id
    limit: Id


class Calendar(Model):
    """Daily sign-in rewards in calendar order."""

    starts_at: NonNegativeInt
    rewards: list[Silver | ItemAmount]
    late_sign_in: LateSignIn | None = None
    reset_with_world: bool | None = None


class WeeklyBonus(ItemAmount):
    """Additional grant for the weekly recharge threshold."""

    tab_id: Id
    total_charge: Id
    week_charge: Id


class RechargeCatalog(Model):
    """Test products with optional first and weekly bonuses."""

    products: dict[VoucherCode, Amount]
    first_bonus: Amount | None = None
    weekly_bonus: WeeklyBonus | None = None


Recharges = RechargeCatalog | dict[VoucherCode, Amount]


class Objective(Model):
    """Daily points credited per eligible action."""

    activity_id: Id
    points: Id
    limit: Id


class Defeat(Objective):
    """Credit a matching NPC defeat."""

    npc_data_id: Id


class Completion(Objective):
    """Credit a successful instance mission."""

    mission_id: Id


class Milestone(ItemAmount):
    """Primary milestone with a client-visible award bit."""

    award_index: Count
    required_points: Id


class ExtraMilestone(Milestone):
    """Additional milestone with a separate persistent claim ID."""

    claim_id: Count


class DailyProgress(Model):
    """Shared daily activity threshold and milestones."""

    minimum_level: Id
    reward: Milestone
    additional_rewards: list[ExtraMilestone] | None = None
    day_start_hour_utc: Hour | None = None


class DailyDefeats(DailyProgress):
    """Progress measured by individual NPC defeats."""

    defeat: Defeat


class DailyCompletions(DailyProgress):
    """Progress measured by completed missions."""

    copy_completion: Completion


class SoloAdmission(Objective):
    """Credit successful admission to the selected solo entrance."""

    scene_class: Id


class DailyAdmissions(DailyProgress):
    """Progress measured by accepted solo entries."""

    solo_admission: SoloAdmission


Activeness = DailyDefeats | DailyCompletions | DailyAdmissions
