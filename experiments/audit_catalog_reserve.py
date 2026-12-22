"""Audit an optional rotating catalog against one continuous farm and sale route."""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from itertools import pairwise
from pathlib import Path

from audit_loot import _start_targets, _walk_positions
from pwm.game.global_combat import parse_combat
from pwm.game.global_common_limit_shop import (
    PAVILION_SHOP_TYPE,
    PURCHASE_SCHEMA,
    SYNC_COMMON_LIMIT_SHOP,
    WEEKLY_PURCHASE_SCHEMA,
    parse_common_limit_shop,
)
from pwm.game.global_game import load_scene
from pwm.game.global_inventory import BACKPACK, BAG_SCHEMA, add_items, load_bag
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_shop import (
    BUYBACK_SCHEMA,
    SILVER_COIN,
    WALLET_SCHEMA,
    parse_shop,
    wallet_balance,
)
from pwm.protocol.catalog import command_type


def _farm(scene, combat, manifest, bag, vendor, item):
    """Check that the level-one role can walk, fight, pick up and return."""
    routes = len(manifest.get("walk_routes", [])) + bool(manifest.get("walk_waypoints"))
    if routes != 1 or manifest.get("level", 1) != 1 or vendor.shop_id not in manifest["available_shops"]:
        raise ValueError("Expected one starter route to the selected vendor")
    positions = _walk_positions(scene, manifest)
    if not vendor.nearby(scene, positions[-1]) or not all(
        scene.accepts_move(b, a) for a, b in pairwise(positions)
    ):
        raise ValueError("Expected a reversible route to the vendor")
    currency, price = vendor.resale.get(item, (None, 0))
    if currency != SILVER_COIN or price <= 0 or vendor.starting_balances[currency]:
        raise ValueError("Expected a silver sale starting from zero")
    active, _ = _start_targets(scene, combat, manifest, bag, {}, positions)
    _, targets, _ = parse_combat(combat, {scene.class_id: scene}, {})
    for key in sorted(active):
        target = targets[key]
        if (
            target.shared_respawn_ms
            and target.min_solo_drop_level <= 1
            and any(drop.item_id == item and drop.quantity == 1 for drop in target.victory_drop_options())
        ):
            return key, price
    raise ValueError("No accessible repeatable unit drop")


def _fund(db, bag, vendor, material, amount):
    """Repeat complete, capacity-bounded sales from an empty bag."""
    trips = 0
    while amount:
        batch = min(amount, bag.slots * bag.items[material].max_stack)
        stacks = add_items(db, 1, bag, material, batch, bound=bag.items[material].pickup_bound)
        if not stacks or not all(vendor.sell(db, 1, BACKPACK, stack.guid) for stack in stacks.values()):
            raise ValueError("The starter role cannot sell the collected stacks")
        amount -= batch
        trips += 1
    return trips


def displayed_items(payload):
    """Match each displayed offer index to its item in transmission order.

    Args:
        payload: Serialized common shop snapshot.

    Returns:
        Item IDs keyed by unique offer index.

    Raises:
        ValueError: The parallel lists differ in length or reuse an index.
    """
    snapshot = command_type(SYNC_COMMON_LIMIT_SHOP).FromString(payload)
    offers = dict(zip(snapshot.f7, snapshot.f2, strict=True))
    if len(offers) != len(snapshot.f7):
        raise ValueError("Duplicate displayed offer index")
    return offers


def replay(scene, combat, manifest, bag, vendor, shop, material):
    """Exercise each independent purchase from a verified zero-balance route.

    Args:
        scene: Loaded starting scene with the vendor and target.
        combat: Repeatable combat profile.
        manifest: Starter profession and ordered walk.
        bag: Expanded inventory profile.
        vendor: Merchant who accepts the farmed item.
        shop: Rotating Pavilion profile.
        material: Unit drop sold for silver.

    Yields:
        One audit row per proposed purchase, including refusal evidence.

    Raises:
        ValueError: The supplied profiles cannot prove the farming route.
    """
    rotation = shop.rotation
    if not rotation or shop.starting_silver:
        raise ValueError("Expected a rotating shop without free silver")
    key, rate = _farm(scene, combat, manifest, bag, vendor, material)
    role = {"id": 1, "level": 1, "profession": manifest["profession"]}
    prices = defaultdict(list)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO global_roles VALUES (1)")
        for schema in (BAG_SCHEMA, WALLET_SCHEMA, BUYBACK_SCHEMA, PURCHASE_SCHEMA, WEEKLY_PURCHASE_SCHEMA):
            db.execute(schema)
        db.commit()
        for offset, (index, offer) in enumerate(sorted(shop.offers.items())):
            if offer.shop_type != PAVILION_SHOP_TYPE or index != offer.item_id:
                raise ValueError("Expected Pavilion offers indexed by item ID")
            page = offset // rotation.page_size
            now = rotation.starts_at + page * rotation.period_seconds
            if offset % rotation.page_size == 0:
                shown = displayed_items(shop.snapshot(db, role, PAVILION_SHOP_TYPE, now))
            if shown.get(index) != index:
                yield {"item_id": index, "source_type": "reserve", "status": "missing", "reason": "Offer not displayed"}
            elif offer.currency != SILVER_COIN:
                yield {
                    "item_id": index,
                    "source_type": "reserve",
                    "status": "missing",
                    "reason": f"Silver sale does not fund currency {offer.currency}",
                }
            else:
                prices[offer.price].append((index, page, now))
        for price, candidates in prices.items():
            db.rollback()
            db.execute("BEGIN")
            amount = (price + rate - 1) // rate
            trips = _fund(db, bag, vendor, material, amount)
            evidence = f"Target {key[0]}/{key[1]} -> sell {amount} x {material} ({trips} trips)"
            for index, page, now in candidates:
                db.execute("SAVEPOINT candidate")
                trade = shop.buy(db, role, bag, index, 1, price, now=now)
                stacks = list(load_bag(db, 1).values())
                paid = wallet_balance(db, 1, SILVER_COIN, 0) == amount * rate - price
                ok = bool(trade and paid and len(stacks) == 1 and stacks[0].item_id == index and stacks[0].quantity == 1)
                db.execute("ROLLBACK TO candidate")
                db.execute("RELEASE candidate")
                yield {"item_id": index, "source_type": "reserve", "status": "reachable" if ok else "missing",
                       "reason": f"{evidence} -> Pavilion page {page + 1}, item {index}, price {price}" if ok
                                 else "Purchase, debit or inventory check failed"}


def main():
    """Write a per-item report from local server profiles."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("scene", "combat", "manifest", "bag", "shop", "reserve", "tables", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--material", type=int, required=True)
    args = parser.parse_args()
    bag = backpack_from_tables(args.tables, json.loads(args.bag.read_bytes()))
    vendor = parse_shop(json.loads(args.shop.read_bytes()), bag)
    shop = parse_common_limit_shop(json.loads(args.reserve.read_bytes()), bag)
    rows = list(replay(load_scene(args.scene), json.loads(args.combat.read_bytes()),
                       json.loads(args.manifest.read_bytes()), bag, vendor, shop, args.material))
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(rows, out, sort_keys=True, separators=(",", ":"))
        out.write("\n")
    return int(any(row["status"] != "reachable" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
