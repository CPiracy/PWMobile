"""Prepare an isolated read-only market profile from mounted Firm item references."""

import argparse
import json
from pathlib import Path

from attach_quest_dialogues import load_profile
from pwm.game.global_inventory import parse_bag
from pwm.game.system_market import parse_system_market

PAGE_SIZE = 8
PREVIEW_COUNTS = {"1": 17, "2": 2, "3": 0, "4": 1}


def firm_preview(options, *, http_only=False):
    """Build the small native showcase or keep the full stock for HTTP reads.

    Args:
        options: Resolved game options for the ordinary composed profile.
        http_only: Keep the full stock without exposing a native listing.

    Returns:
        Standalone settings for the explicit system market launch override.

    Raises:
        ValueError: The inputs already enable Firm quotes or recharges, or the
            mounted assortment cannot supply the preview.
    """
    if options.get("test_recharges") is not None or options.get("recharge_catalog"):
        raise ValueError("Disable recharge settings in the isolated preview inputs")
    market = options.get("system_market")
    if not isinstance(market, dict) or "firm_items" not in market or market.get("native_prices") is not None:
        raise ValueError("Choose the ordinary mounted Firm profile without native prices")

    bag = parse_bag(options.get("bag"))
    catalog = parse_system_market(market, bag)
    if http_only:
        return {"page_size": PAGE_SIZE, "firm_items": list(market["firm_items"])}
    prices = {}
    for group, count in PREVIEW_COUNTS.items():
        ids = catalog.categories[group][:count]
        if len(ids) != count:
            raise ValueError(f"Firm category {group} needs {count} mounted items for this preview")
        for index, item_id in enumerate(ids, 1):
            prices[str(item_id)] = int(group) * 100 + index
    return {"page_size": PAGE_SIZE, "firm_items": [int(item) for item in prices], "native_prices": prices}


def main():
    """Write the selected profile to a new JSON file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="Local launch TOML document")
    parser.add_argument("--output", type=Path, required=True, help="New JSON file for --game-system-market")
    parser.add_argument("--http-only", action="store_true", help="Keep all stock for eight-item HTTP pages")
    args = parser.parse_args()
    try:
        if args.output.suffix.lower() != ".json":
            raise ValueError("Choose a .json output file")
        _, _, options = load_profile(args.config)
        settings = firm_preview(options, http_only=args.http_only)
        with args.output.open("x", encoding="utf-8") as output:
            output.write(json.dumps(settings, indent=2) + "\n")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
