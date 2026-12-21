"""Authored paginated system market, independent of player listings."""

from dataclasses import dataclass

from pwm.config.trade import SystemMarket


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
    profile = SystemMarket.model_validate(config)
    categories = {}
    for name, items in profile.categories.items():
        if len(set(items)) != len(items) or any(item not in bag.items for item in items):
            raise ValueError(f"Invalid item references in system market category {name}")
        categories[name] = tuple(items)
    return SystemMarketCatalog(profile.page_size, categories)
