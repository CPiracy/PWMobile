"""Authored paginated system market, independent of player listings."""

from dataclasses import dataclass

from pwm.config.trade import MountedSystemMarket, SystemMarket
from pwm.protocol.catalog import command_type

FIRM_LIST_REQUEST = 10750
FIRM_LIST_RESPONSE = 12940
FIRM_CATEGORY_CAPACITY = 64


@dataclass(frozen=True)
class MarketPage:
    """One page of references into the backpack catalogue."""

    page_count: int
    items: tuple[int, ...]


@dataclass(frozen=True)
class SystemMarketCatalog:
    """Keep the configured presentation order for each system market category."""

    page_size: int
    categories: dict[str, tuple[int, ...]]
    firm_packet: bytes | None = None

    def page(self, category, number):
        """Return a page using one-based numbering and the configured capacity.

        Args:
            category: Configured category name.
            number: Requested page number, starting at one.

        Returns:
            Ordered item references and total count of real pages. An empty category
            accepts page one and reports zero real pages.

        Raises:
            ValueError: Category or page number is invalid.
        """
        if not isinstance(category, str) or category not in self.categories:
            raise ValueError(f"Unknown system market category: {category}")
        items = self.categories[category]
        count = (len(items) + self.page_size - 1) // self.page_size
        if type(number) is not int or not 1 <= number <= max(count, 1):
            raise ValueError(f"Invalid system market page: {number}")
        start = (number - 1) * self.page_size
        return MarketPage(count, items[start : start + self.page_size])


def firm_list_packet(groups, prices):
    """Encode the complete display-only Firm catalog in category and item order.

    Args:
        groups: Selected item IDs for each supported native category.
        prices: Explicit positive display prices keyed by selected item ID.

    Returns:
        The packaged response, including an empty message for empty stock.

    Raises:
        ValueError: Prices do not exactly cover the stock or a category exceeds
            the native grid capacity.
    """
    rows = [(item_id, int(category)) for category, items in groups.items() for item_id in items]
    items = [item_id for item_id, _ in rows]
    if prices.keys() != {str(item_id) for item_id in items}:
        raise ValueError("Native Firm prices must cover exactly the selected items")
    if any(len(group) > FIRM_CATEGORY_CAPACITY for group in groups.values()):
        raise ValueError(f"Native Firm categories hold at most {FIRM_CATEGORY_CAPACITY} items")
    return command_type(FIRM_LIST_RESPONSE)(
        f1=items,
        f2=items,
        f3=[0] * len(items),
        f4=[prices[str(item_id)] for item_id in items],
        f5=[category for _, category in rows],
        f6=[0] * len(items),
        f7=[False] * len(items),
    ).SerializeToString()


def parse_system_market(config, bag):
    """Validate system market references against the loaded item catalogue.

    Args:
        config: Optional authored system market settings.
        bag: Backpack profile defining the referenced items.

    Returns:
        The validated system catalogue, or None when omitted.

    Raises:
        ValueError: The profile or its references are invalid.
    """
    if config is None:
        return None
    if bag is None:
        raise ValueError("System market requires a backpack catalogue")
    firm_packet = None
    if isinstance(config, MountedSystemMarket) or isinstance(config, dict) and "firm_items" in config:
        selection = MountedSystemMarket.model_validate(config)
        groups = {key: [] for key in ("1", "2", "3", "4")}
        for item_id in selection.firm_items:
            item = bag.items.get(item_id)
            if item is None or item.firm_buy_type not in groups:
                raise ValueError(f"Missing or unsupported CommonItem.FirmBuyType for item {item_id}")
            groups[item.firm_buy_type].append(item_id)
        if selection.native_prices is not None:
            firm_packet = firm_list_packet(groups, selection.native_prices)
        config = {"page_size": selection.page_size, "categories": groups}
    profile = SystemMarket.model_validate(config)
    categories = {}
    for name, items in profile.categories.items():
        if len(set(items)) != len(items) or any(item not in bag.items for item in items):
            raise ValueError(f"Invalid item references in system market category {name}")
        categories[name] = tuple(items)
    return SystemMarketCatalog(profile.page_size, categories, firm_packet)
