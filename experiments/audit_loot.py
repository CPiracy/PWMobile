"""Write item acquisition evidence and fail when any explanation is missing."""

import argparse
import json
from pathlib import Path

from global_combat import VictoryDropPool
from global_craft import COOKING, parse_craft
from global_exchange import parse_exchange
from global_inventory import parse_bag
from global_missions import parse_missions
from global_shop import parse_shop
from loot_reachability import audit


def _craft_sources(manifest, profile):
    """Check a complete gather-to-recipe route using only the initial vigor budget."""
    point, recipe = profile.source, profile.recipe
    key = [point.scene_class, point.pos_id, point.index]
    can_gather = (key in manifest.get("available_gather_points", [])
                  and manifest.get("level", 1) >= profile.min_role_level
                  and profile.gather_level >= point.skill_level and profile.starting_vigor >= point.vigor)
    yield {"name": f"Gather {point.scene_class}/{point.pos_id}/{point.index}",
           "item_id": point.item_id, "available": can_gather}
    gathers = (recipe.material_quantity + point.quantity - 1) // point.quantity
    level = profile.cooking_level if recipe.skill_type == COOKING else profile.potion_level
    can_make = (can_gather and level >= recipe.skill_level
                and (gathers == 1 or point.respawn_seconds is not None)
                and (profile.gather_limit is None or gathers <= profile.gather_limit)
                and profile.starting_vigor >= gathers * point.vigor + recipe.vigor)
    source = {"name": f"Craft {recipe.item_id}", "item_id": recipe.item_id,
              "requires": [point.item_id], "available": can_make}
    yield source
    if recipe.byproduct:
        yield source | {"name": f"Byproduct of {recipe.item_id}", "item_id": recipe.byproduct.item_id,
                        "weight": recipe.byproduct.chance}


def _profile_sources(manifest, bag, missions, shop):
    if bag and bag.reward_box:
        box = bag.reward_box
        for item in box.choices:
            yield {"name": f"Box {box.item_id}", "item_id": item, "requires": [box.item_id]}
    unlocked = set()
    for mission in parse_missions(missions).values():
        available = mission.mission_id in manifest.get("available_missions", []) and (
            not mission.prerequisites or not unlocked.isdisjoint(mission.prerequisites))
        if available:
            unlocked.add(mission.mission_id)
        for item, _ in mission.items:
            yield {"name": f"Mission {mission.mission_id}", "item_id": item, "available": available}
    if shop is None:
        return
    vendor = parse_shop(shop, bag)
    for shop_id, offers in vendor.catalogs.items():
        for index, offer in offers.items():
            available = (shop_id in manifest.get("available_shops", [])
                         and vendor.starting_balances[offer.buy_currency] >= offer.buy_price
                         and manifest.get("level", 1) >= offer.min_level
                         and offer.profession in (-1, manifest.get("profession")))
            yield {"name": f"Shop {shop_id}/{index}", "item_id": offer.item_id, "available": available}


def report(combat, manifest, output, *, bag=None, missions=None, shop=None, craft=None, exchange=None):
    """Check declared noncombat routes and rewards of explicitly accessible targets.

    Returns:
        Exit status 1 for any unexplained item, otherwise 0.
    """
    catalog = {int(key): name for key, name in manifest["catalog"].items()}
    if not catalog:
        raise ValueError("An item catalog is required")
    excluded = {int(key): reason for key, reason in manifest.get("excluded", {}).items()}
    active = {tuple(key) for key in manifest["available_targets"]}
    sources = list(manifest.get("sources", []))
    bag = parse_bag(bag)
    if bag and (difference := catalog.keys() ^ bag.items.keys()):
        raise ValueError(f"Catalog differs from bag for items {sorted(difference)}")
    sources.extend(_profile_sources(manifest, bag, missions, shop))
    if craft is not None:
        sources.extend(_craft_sources(manifest, parse_craft(craft, bag)))
    if exchange is not None:
        offer = parse_exchange(exchange, bag)
        sources.append({"name": "Hero's Order", "item_id": offer.item_id,
                        "available": (manifest.get("level", 1) >= offer.min_level
                                      and offer.starting_glory_coins >= offer.price)})
    for target in combat["targets"]:
        key = target["scene_class"], target["server_id"]
        name = f"Target {key[0]}/{key[1]}"
        pool = target.get("victory_drop_pool")
        if "victory_drop_pool_id" in target:
            pool_id = str(target["victory_drop_pool_id"])
            name += f" pool {pool_id}"
            pool = combat["victory_drop_pools"][pool_id]
        if pool is not None:
            rewards = [item.item_id for _, item in VictoryDropPool.parse(pool).entries]
        elif "victory_drop" in target:
            rewards = [target["victory_drop"]["item_id"]]
        else:
            continue
        sources.extend({"item_id": item, "name": name, "available": key in active} for item in rewards)
    referenced = set(excluded)
    for source in sources:
        referenced.add(source["item_id"])
        referenced.update(source.get("requires", []))
    if unknown := referenced - catalog.keys():
        raise ValueError(f"Unknown item IDs {sorted(unknown)}")
    rows = audit(catalog, sources, excluded)
    output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return int(any(row["status"] == "missing" for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("combat", "manifest", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    optional = ("bag", "missions", "shop", "craft", "exchange")
    for name in optional:
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    profiles = {name: getattr(args, name) for name in optional if getattr(args, name)}
    if args.output.resolve() in {path.resolve() for path in (args.manifest, args.combat, *profiles.values())}:
        parser.error("Choose a separate report path")
    return report(json.loads(args.combat.read_text(encoding="utf-8")),
                  json.loads(args.manifest.read_text(encoding="utf-8")), args.output,
                  **{name: json.loads(path.read_text(encoding="utf-8")) for name, path in profiles.items()})


if __name__ == "__main__":
    raise SystemExit(main())
