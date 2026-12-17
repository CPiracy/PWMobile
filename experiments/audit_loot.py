"""Write item acquisition evidence and fail when any explanation is missing."""

import argparse
import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from graphlib import TopologicalSorter
from heapq import heappop, heappush
from itertools import product
from math import dist
from pathlib import Path
from struct import Struct

from loot_reachability import audit, recipe_routes

from pwm.game.global_activeness import ACTIVENESS_SCHEMA, ADDITIONAL_ACTIVENESS_CLAIMS_SCHEMA, parse_activeness
from pwm.game.global_combat import VictoryDropPool, parse_combat
from pwm.game.global_craft import COOKING, make_recipe, parse_craft
from pwm.game.global_daily_sign_in import parse_daily_sign_in
from pwm.game.global_delivery import exchange_festival_item
from pwm.game.global_exchange import HERO_OFFER, parse_exchange
from pwm.game.global_experience import shares
from pwm.game.global_game import AutomaticProgression, grow_role, load_scene, parse_starting_stats, valid_position
from pwm.game.global_ground_items import PICKUP_RADIUS
from pwm.game.global_inventory import (
    BACKPACK,
    BAG_SCHEMA,
    FESTIVAL_SCHEMA,
    add_items,
    consume_item_stack,
    item_for_use,
    load_bag,
    parse_bag,
    positive_item_integer,
    redeem_reward_box,
)
from pwm.game.global_item_combine import combine_items, parse_item_combine
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_missions import parse_missions
from pwm.game.global_new_server_gift import SCHEMA as GIFT_SCHEMA
from pwm.game.global_new_server_gift import NewServerGift
from pwm.game.global_shop import (
    ACCOUNT_DAILY_PURCHASE_SCHEMA,
    BUYBACK_SCHEMA,
    CURRENCY_BALANCE_LIMITS,
    DAILY_PURCHASE_SCHEMA,
    GLORY_COIN,
    GOLD_COIN,
    MAX_BALANCE,
    SILVER_COIN,
    WALLET_SCHEMA,
    parse_shop,
    save_wallet_balance,
    wallet_balance,
)
from pwm.game.global_token_shop import TOKEN_COUNT_SCHEMA, TOKEN_WALLET_SCHEMA, parse_token_shop


def _craft_sources(manifest, profile, bag, scene, positions):
    """Replay gathering and crafting with the initial vigor and an empty backpack."""
    point, recipe = profile.source, profile.recipe
    key = [point.scene_class, point.pos_id, point.index]
    nearby = scene is None or (scene.class_id == point.scene_class
                               and any(dist(p, point.position) <= point.radius for p in positions))
    can_gather = (nearby and key in manifest.get("available_gather_points", [])
                  and manifest.get("level", 1) >= profile.min_role_level
                  and profile.gather_level >= point.skill_level and profile.starting_vigor >= point.vigor)
    gathers = (recipe.material_quantity + point.quantity - 1) // point.quantity
    level = profile.cooking_level if recipe.skill_type == COOKING else profile.potion_level
    can_make = (can_gather and level >= recipe.skill_level
                and (gathers == 1 or point.respawn_seconds is not None)
                and (profile.gather_limit is None or gathers <= profile.gather_limit)
                and profile.starting_vigor >= gathers * point.vigor + recipe.vigor)
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute(BAG_SCHEMA)
        if can_gather:
            can_gather = add_items(database, 1, bag, point.item_id, point.quantity) is not None
            database.rollback()
        name = f"Gather {point.scene_class}/{point.pos_id}/{point.index}"
        yield {"name": name if nearby else name + " (out of reach)", "item_id": point.item_id, "available": can_gather}
        can_make = can_make and can_gather
        if can_make:
            material = add_items(database, 1, bag, point.item_id, gathers * point.quantity)
            can_make = material is not None and make_recipe(
                database, 1, bag, replace(recipe, byproduct=None),
            ) is not None
        can_bonus = can_make
        if can_bonus and recipe.byproduct and recipe.byproduct.chance > 0:
            bonus = recipe.byproduct
            can_bonus = add_items(database, 1, bag, bonus.item_id, bonus.quantity) is not None
            if bonus.chance == 1:
                can_make = can_bonus
    source = {"name": f"Craft {recipe.item_id}", "item_id": recipe.item_id,
              "requires": [point.item_id], "available": can_make}
    yield source
    if recipe.byproduct:
        yield source | {"name": f"Byproduct of {recipe.item_id}", "item_id": recipe.byproduct.item_id,
                        "weight": recipe.byproduct.chance, "available": can_bonus}


def _exchange_sources(daily, bag, quantities, level):
    """Fund a purchase from one inventory or one unlimited repeatable source."""
    if not daily:
        return
    for key, offer in daily.offers.items():
        initial = daily.starting_glory_coins if offer.currency == GLORY_COIN else 0
        if level < offer.min_level or initial >= offer.price:
            continue
        balance = initial
        spent = {}
        for item, quantity in sorted(quantities.items()):
            reward = bag.items.get(item)
            if not reward or not reward.wallet_credit or not reward.min_level <= level <= reward.max_level:
                continue
            currency, amount = reward.wallet_credit
            if currency != offer.currency or amount <= 0:
                continue
            required = (offer.price - balance + amount - 1) // amount
            units = required if quantity is None else min(required, quantity)
            if balance + units * amount > CURRENCY_BALANCE_LIMITS[currency]:
                continue
            spent[item] = units
            balance += units * amount
            if balance >= offer.price:
                funding = " + ".join(f"{count} x {source}" for source, count in spent.items())
                if initial:
                    funding += f" plus {initial} starting GloryCoins"
                yield {"name": f"Exchange {key} via {funding}", "item_id": offer.item_id, "requires": list(spent)}
                break


def _event_offer(database, shop, bag, visits, level):
    """Check a single event purchase with the server's admission and settlement rules."""
    offer = shop.offer
    source = {"name": f"Event {shop.version} offer {offer.goods_id}", "item_id": offer.item_id}
    if not any(shop.open(level, now) for now in visits):
        reason = "closed, level locked or not visited"
    elif level < offer.min_level:
        reason = "offer level locked"
    else:
        database.execute(TOKEN_COUNT_SCHEMA)
        database.execute(TOKEN_WALLET_SCHEMA)
        with database:
            if shop.buy_coins(database, 3, offer.price) is None:
                reason = "insufficient starting balance or token limit"
            elif shop.buy_offer(database, {"id": 3, "level": level}, bag, offer.goods_id, 1, offer.price) is None:
                reason = "bundle does not fit"
            else:
                return source
    return source | {"available": False, "name": f"{source['name']} ({reason})"}


def _festival_sources(database, bag, visits, drops):
    """Check whether repeatable pickups can fund a festival exchange into the bag.

    The audit replays the backpack route on an isolated database. A full bag
    can block this route even when a server also supports delivery by mail.

    Args:
        database: Temporary store with an empty inventory for the audit role.
        bag: Item definitions and the festival to inspect.
        visits: Candidate visit times in Unix seconds.
        drops: Repeatable pickup sources by item ID and stack size.

    Yields:
        One result per offer with the reward ID, route and availability.
    """
    run = bag.festival
    now = next((t for t in visits if run.starts_at <= t < run.ends_at), None)
    database.execute(FESTIVAL_SCHEMA)
    for reward, (_, materials) in run.offers.items():
        name = f"Festival {run.run_id} offer {reward}"
        if now is None:
            yield {"name": name + " (no active visit)", "item_id": reward, "available": False}
            continue
        steps = []
        available = False
        for item, cost in materials.items():
            entry = bag.items[item]
            options = drops.get(item, {})
            units = min(
                (q for q in options if 0 < q <= entry.max_stack),
                key=lambda q: ((cost + q - 1) // q * q, -q),
                default=None,
            )
            if units is None or entry.pickup_bound is None:
                steps.append(f"no repeatable pickup for {item}")
                break
            count = (cost + units - 1) // units
            steps.append(f"{options[units]} ({count} pickups of {item})")
            if add_items(database, 4, bag, item, count * units, bound=entry.pickup_bound) is None:
                steps.append("materials do not fit")
                break
        else:
            changes, _ = exchange_festival_item(
                database, 4, bag, now, run.run_id, reward, runs={run.run_id: run}, delivery="bag"
            )
            available = changes is not None
            if not available:
                steps.append("reward does not fit")
        database.rollback()
        yield {"name": " -> ".join([*steps, name]), "item_id": reward, "available": available}


def _redeem_coins(database, role, bag, currency, initial):
    """Use eligible coin stacks in the temporary purchase transaction."""
    balance = wallet_balance(database, role["id"], currency, initial)
    spent = Counter()
    for slot, stack in load_bag(database, role["id"]).items():
        credit = bag.items[stack.item_id].wallet_credit
        if not credit or credit[0] != currency or credit[1] <= 0:
            continue
        if not item_for_use(database, role, bag, stack.guid, 1):
            continue
        units = min(stack.quantity, (MAX_BALANCE - balance) // credit[1])
        if units:
            consume_item_stack(database, role["id"], slot, stack, units)
            spent[stack.item_id] += units
            balance += units * credit[1]
    if spent:
        save_wallet_balance(database, role["id"], currency, balance)
    return spent


def _reward_purchases(database, vendor, manifest, bag, role_id, now, source, *, redeem=True, training=None):
    """Try one independent purchase after a committed award, retaining the actual bag."""
    role = {"id": role_id, "level": manifest.get("level", 1), "profession": manifest.get("profession")}
    for shop_id, offers in vendor.catalogs.items():
        if shop_id not in manifest.get("available_shops", []):
            continue
        for index, offer in offers.items():
            prefix = training.get(offer.min_level, "") if training else ""
            role["level"] = offer.min_level if prefix else manifest.get("level", 1)
            currency = offer.buy_currency
            initial = vendor.starting_balances[currency]
            if currency not in (SILVER_COIN, GOLD_COIN) or offer.buy_price <= initial:
                continue
            database.execute("SAVEPOINT try_offer")
            spent = _redeem_coins(database, role, bag, currency, initial) if redeem else {}
            trade = vendor.buy(database, role, bag, shop_id, index, 1, account_id="audit", clock=lambda: now)
            database.execute("ROLLBACK TO try_offer")
            database.execute("RELEASE try_offer")
            if trade:
                payments = [f"{amount} x {item}" for item, amount in spent.items()]
                route = prefix + " -> ".join([source, *payments, f"Shop {shop_id}/{index}"])
                yield {"name": route, "item_id": offer.item_id}


def _calendar_sources(manifest, bag, calendar, gift, daily, event, drops, vendor, training):
    """Replay independent timed rewards with fresh bags and no catch-up claims."""
    visits = manifest.get("visit_times", [])
    if (not isinstance(visits, list) or any(type(t) is not int or not 0 <= t < 2**53 for t in visits)
            or visits != sorted(visits)):
        raise ValueError("visit_times must contain chronological Unix timestamps in seconds")
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY)")
        database.execute("INSERT INTO global_roles VALUES (1), (2), (3), (4)")
        database.execute(BAG_SCHEMA)
        database.execute(WALLET_SCHEMA)
        starting = vendor.starting_balances.get(SILVER_COIN, 0) if vendor else 0
        if vendor:
            database.execute(DAILY_PURCHASE_SCHEMA)
            database.execute(ACCOUNT_DAILY_PURCHASE_SCHEMA)
        database.commit()
        if bag and bag.festival:
            yield from _festival_sources(database, bag, visits, drops)
        if calendar:
            calendar.create_schema(database)
            for now in visits:
                day = calendar.day(now)
                if calendar.can_claim(day, day, calendar.claims(database, 1), 0):
                    with database:
                        grant = calendar.grant(database, 1, bag, day, claimed_on=day, starting_silver=starting)
                    if vendor and grant:
                        yield from _reward_purchases(database, vendor, manifest, bag, 1, now, f"Sign-in day {day}",
                                                     training=training)
            claimed = calendar.claims(database, 1)
            for day, reward in enumerate(calendar.rewards, 1):
                if reward.item_id:
                    yield {"name": f"Sign-in day {day}", "item_id": reward.item_id, "available": day in claimed}
        if gift:
            database.execute(GIFT_SCHEMA)
            count = 0
            for now in visits:
                with database:
                    grant = gift.claim(database, 2, gift.day(now), bag, starting)
                if grant is not None:
                    count += 1
                    if vendor:
                        yield from _reward_purchases(database, vendor, manifest, bag, 2, now, f"Gift {count}")
            for index, bundle in enumerate(gift.rewards, 1):
                for item, _ in bundle:
                    if item != SILVER_COIN:
                        yield {"name": f"Gift {index}", "item_id": item, "available": index <= count}
        if event:
            yield _event_offer(database, event, bag, visits, manifest.get("level", 1))
        if daily:
            for role_id, track in ((1, "Sign-in"), (2, "Gift")):
                quantities = Counter()
                for stack in load_bag(database, role_id).values():
                    quantities[stack.item_id] += stack.quantity
                for route in _exchange_sources(daily, bag, quantities, manifest.get("level", 1)):
                    yield {"name": f"{track} inventory: {route['name']}", "item_id": route["item_id"]}


def _training_levels(combat, active, manifest, progression, starting_stats):
    """Count complete solo defeats per level on a single reachable, respawning target."""
    if progression is None and starting_stats is None:
        return {}
    if not progression or not starting_stats or manifest.get("level", 1) != 1:
        raise ValueError("Training requires progression and starting stats from level one")
    automatic = AutomaticProgression.parse(progression["automatic"])
    profession = manifest["profession"]
    stats = parse_starting_stats(starting_stats)[profession, manifest.get("sex", 0)]
    role = dict(stats, level=1, experience=0)
    if not stats.get("hp", stats["max_hp"]) or len(combat["targets"]) != 1:
        return {}
    target = combat["targets"][0]
    key = target["scene_class"], target["server_id"]
    if key not in active or not target.get("shared_respawn_ms") or target.get("requires_mission"):
        return {}
    hp = target["hp"]
    xp = shares(target.get("experience", 0), hp, [(1, None, hp)], {1: (None, 1)}).get(1, 0)
    costs = {}
    kills = 0
    rules = automatic.rules.get(profession, {})
    while xp and role["level"] in rules and role["level"] < automatic.max_auto_level:
        rule = rules[role["level"]]
        count = max(0, (rule[0] - role["experience"] + xp - 1) // xp)
        role["experience"] += count * xp
        role = grow_role(role, rule)
        if role is None:
            break
        kills += count
        costs[role["level"]] = f"{kills} victories over {key[1]} at {xp} XP -> level {role['level']} -> "
    return costs


def _resale_sources(vendor, manifest, bag, drops, training):
    """Fund one purchase at a time by selling repeatable pickups from one walk."""
    role = {"id": 1, "level": manifest.get("level", 1), "profession": manifest.get("profession")}
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY)")
        database.execute("INSERT INTO global_roles VALUES (1)")
        for schema in (BAG_SCHEMA, WALLET_SCHEMA, DAILY_PURCHASE_SCHEMA, ACCOUNT_DAILY_PURCHASE_SCHEMA, BUYBACK_SCHEMA):
            database.execute(schema)
        database.commit()
        for shop_id, offers in vendor.catalogs.items():
            if shop_id not in manifest.get("available_shops", []):
                continue
            for index, offer in offers.items():
                prefix = training.get(offer.min_level, "")
                role["level"] = offer.min_level if prefix else manifest.get("level", 1)
                shortfall = offer.buy_price - vendor.starting_balances[offer.buy_currency]
                if offer.buy_currency != SILVER_COIN or shortfall <= 0:
                    continue
                for item in drops:
                    currency, price = vendor.resale.get(item, (0, 0))
                    if currency != SILVER_COIN or not price or item == offer.item_id or item not in bag.items:
                        continue
                    required = (shortfall + price - 1) // price
                    for amount, _, evidence in _pickup_batches(drops, bag, item, required):
                        database.rollback()
                        stacks = add_items(database, 1, bag, item, amount, bound=bag.items[item].pickup_bound)
                        if not stacks or not all(vendor.sell(database, 1, BACKPACK, s.guid) for s in stacks.values()):
                            continue
                        if vendor.buy(database, role, bag, shop_id, index, 1, account_id="audit", clock=lambda: 0):
                            route = f"{prefix}{evidence} -> sell {amount} x {item} -> Shop {shop_id}/{index}"
                            yield {"name": route, "item_id": offer.item_id}


def _mission_purchases(vendor, manifest, bag, balance, grants, path):
    """Try each offer from the same unspent mission history."""
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY)")
        database.execute("INSERT INTO global_roles VALUES (1)")
        for schema in (BAG_SCHEMA, WALLET_SCHEMA, DAILY_PURCHASE_SCHEMA, ACCOUNT_DAILY_PURCHASE_SCHEMA):
            database.execute(schema)
        with database:
            for item, amount in grants.items():
                if add_items(database, 1, bag, item, amount) is None:
                    return
            save_wallet_balance(database, 1, SILVER_COIN, balance)
        route = " -> ".join(map(str, path))
        yield from _reward_purchases(database, vendor, manifest, bag, 1, 0, f"Mission {route}", redeem=False)


def _box_pickup_sources(bag, level, quantity, name):
    """Try both choices from the same complete pickup, retaining unused boxes.

    Args:
        bag: Profile with a stackable reward box.
        level: Current character level used for item eligibility.
        quantity: Number of boxes from this pickup.
        name: Combat source shown in the report.

    Yields:
        Independent choice results from an otherwise empty backpack.
    """
    box = bag.reward_box
    item = bag.items[box.item_id]
    role = {"id": 1, "level": level}
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute(BAG_SCHEMA)
        selected = None
        if item.pickup_bound is not None and 0 < quantity <= item.max_stack:
            grant = add_items(database, 1, bag, box.item_id, quantity, bound=item.pickup_bound)
            if grant:
                stack = next(iter(grant.values()))
                selected = item_for_use(database, role, bag, stack.guid, 1, additional_item_ids=(box.item_id,))
        database.commit()
        for choice, reward in enumerate(box.choices):
            available = False
            if selected:
                slot, stack, _ = selected
                available = redeem_reward_box(database, 1, bag, slot, stack, choice) is not None
            database.rollback()
            yield {"name": f"{name} -> Box {box.item_id} (1 of {quantity})",
                   "item_id": reward, "available": available}


def _profile_sources(manifest, bag, missions, victories, daily, scene, positions, *, vendor=None, nearby=False):
    """Replay verified mission histories and report their affordable purchases.

    Args:
        manifest: Catalog audit inputs, including role state and accessible IDs.
        bag: Backpack profile for replaying rewards and purchases.
        missions: Parsed missions to consider in prerequisite order.
        victories: Confirmed personal victories, or None without a start scene.
        daily: Optional daily exchange profile.
        scene: Optional starting scene.
        positions: Verified positions reachable in the start scene.
        vendor: Optional shop profile.
        nearby: Whether any verified position can reach the vendor.

    Yields:
        Mission and shop sources for the catalog audit.
    """
    mission_vendor = vendor if nearby and scene is not None else None
    mission_silver = None
    if bag and bag.reward_box and not bag.reward_box.allow_stack:
        box = bag.reward_box
        for item, amount in zip(box.choices, box.quantities, strict=True):
            yield {"name": f"Box {box.item_id}", "item_id": item, "requires": [box.item_id],
                   "available": amount <= bag.slots * bag.items[item].max_stack}
    exclusions = {}
    for key, mission in missions.items():
        blocked = set(mission.excluded_missions)
        if mission.copy_scene:
            blocked.update(mission.copy_scene.excluded_missions)
        if blocked:
            exclusions[key] = blocked
    tracked = {other for others in exclusions.values() for other in others}
    conflicts = {key: {other for other in others if key in exclusions.get(other, ())}
                 for key, others in exclusions.items()}
    conflicts = {key: others for key, others in conflicts.items() if others}

    def choices(visited):
        chosen = frozenset(visited & conflicts.keys())
        return chosen, frozenset(other for key in chosen for other in conflicts[key])

    histories = {}
    starting_silver = mission_vendor.starting_balances.get(SILVER_COIN, 0) if mission_vendor else 0
    role = {"level": manifest.get("level", 1), "profession": manifest.get("profession")}
    for mission in missions.values():
        copy = mission.copy_scene
        paths = {(frozenset(), (), starting_silver): ()}
        if mission.prerequisites:
            paths = {state: path for key in mission.prerequisites for state, path in histories.get(key, {}).items()}
        name = f"Mission {mission.mission_id}"
        blocked = exclusions.get(mission.mission_id)
        if blocked and paths:
            paths = {state: path for state, path in paths.items() if state[0].isdisjoint(blocked)}
            if not paths:
                name += f" (all prerequisite paths conflict with {tuple(sorted(blocked))})"
        available = (bool(paths) and mission.mission_id in manifest.get("available_missions", [])
                     and (not mission.start_professions or role["profession"] in mission.start_professions)
                     and (not mission.client_accept or mission.client_accept.admits(role))
                     and (not copy or (role["level"] >= copy.min_level and role["profession"] == copy.profession)))
        if available and scene is not None:
            areas = [npc for npc in (mission.npc, mission.turn_in_npc) if npc is not None]
            available = all(npc.scene_class == scene.class_id and any(npc.area.contains(p) for p in positions)
                            for npc in areas)
            if mission.action and not mission.copy_scene:
                available = available and mission.scene_class == scene.class_id and any(
                    mission.action.contains(p) for p in positions)
            if not available:
                name += " (mission locations out of reach)"
        if available and mission.loot:
            if victories is None:
                available = False
                name += " (personal victories require a start scene)"
            else:
                key = mission.scene_class, mission.loot.npc_data_id
                count = victories[key, None] + victories[key, mission.mission_id]
                available = count * mission.loot.per_defeat >= mission.loot.count
        rewards = Counter()
        for item, quantity in mission.items:
            rewards[item] += quantity
        if bag:
            if unknown := rewards.keys() - bag.items.keys():
                raise ValueError(f"{name} has unknown reward items {sorted(unknown)}")
            slots = sum(1 + (amount - 1) // bag.items[item].max_stack for item, amount in rewards.items())
            if slots > bag.slots:
                available = False
                name += f" (requires {slots} bag slots, has {bag.slots})"
        if available and mission_vendor:
            paths = {state: path for state, path in paths.items() if state[2] <= MAX_BALANCE - mission.silver}
            available = bool(paths)
        routes = {choices(visited | {mission.mission_id}) for visited, _, _ in paths} if available else set()
        for item in rewards:
            yield {"name": name, "item_id": item, "available": available, "mission_routes": routes}
        if not available:
            continue
        histories[mission.mission_id] = {}
        for (visited, stored, balance), path in paths.items():
            if mission.mission_id in tracked:
                visited = visited | {mission.mission_id}
            if daily or mission_vendor:
                path = (*path, mission.mission_id)
                if stored is not None:
                    grants = Counter(dict(stored))
                    grants.update(rewards)
                    slots = sum(1 + (amount - 1) // bag.items[key].max_stack for key, amount in grants.items())
                    stored = tuple(sorted(grants.items())) if slots <= bag.slots else None
                if daily and stored is not None and rewards:
                    for source in _exchange_sources(daily, bag, grants, role["level"]):
                        route = " -> ".join(map(str, path))
                        yield {"name": f"Mission {route} -> {source['name']}", "item_id": source["item_id"],
                               "mission_routes": {choices(visited)}}
            if mission_vendor:
                balance += mission.silver
                if (stored is not None and mission.silver
                        and all(missions[key].enter_scene_on_turn_in is None for key in path)):
                    mission_silver = max(mission_silver or 0, balance)
                    for source in _mission_purchases(mission_vendor, manifest, bag, balance, grants, path):
                        yield source | {"mission_routes": {choices(visited)}}
            histories[mission.mission_id][visited, stored, balance] = path
    if vendor:
        yield from _shop_sources(manifest, vendor, nearby, mission_silver)


def _shop_sources(manifest, vendor, nearby, mission_silver):
    """Check purchased item sources and explain verified silver shortfalls.

    Args:
        manifest: Catalog audit inputs, including role state and shop IDs.
        vendor: Parsed shop and its offers.
        nearby: Whether the entry point or walking route reaches the vendor.
        mission_silver: Highest silver balance replayed along one mission path, or None.

    Yields:
        One result per offer before reward-funded purchases are considered.
    """
    for shop_id, offers in vendor.catalogs.items():
        for index, offer in offers.items():
            eligible = (nearby and shop_id in manifest.get("available_shops", [])
                        and manifest.get("level", 1) >= offer.min_level
                        and offer.profession in (-1, manifest.get("profession")))
            available = eligible and vendor.starting_balances[offer.buy_currency] >= offer.buy_price
            name = f"Shop {shop_id}/{index}"
            if not nearby:
                name += f" (NPC {vendor.npc_data_id} out of reach)"
            elif (eligible and offer.buy_currency == SILVER_COIN
                  and mission_silver is not None and mission_silver < offer.buy_price):
                name += f" (needs {offer.buy_price} silver, has {mission_silver} on a verified mission path)"
            yield {"name": name, "item_id": offer.item_id, "available": available}


_MOVEMENT = Struct("<3f")


def _wire_position(position):
    """Round three coordinates as transmitted in a game movement packet."""
    return _MOVEMENT.unpack(_MOVEMENT.pack(*position))


def _approach_step(scene, here, target, radius):
    """Check a short final step towards a target, including the edge of its interaction area.

    Args:
        scene: Scene used to validate ground contact.
        here: Accepted position within one grid step of the interaction centre.
        target: Centre that may lie outside the walkable area.
        radius: Maximum interaction distance.

    Returns:
        An accepted movement coordinate or None if the segment has no verified approach.
    """
    inside, outside = here, _wire_position(target)
    if scene.accepts_move(here, outside):
        return outside if dist(outside, target) <= radius else None
    while True:
        midpoint = _wire_position((a + b) / 2 for a, b in zip(inside, outside, strict=True))
        if midpoint in (inside, outside):
            return None
        if scene.accepts_move(here, midpoint):
            if dist(midpoint, target) <= radius:
                return midpoint
            inside = midpoint
        else:
            outside = midpoint


def _walk_to(scene, start, target, radius, *, limit=100_000):
    """Find a grounded approach to one interaction using A* on POLE cell centres.

    Args:
        scene: Starting scene with terrain contact enabled.
        start: Last confirmed position.
        target: Interaction centre in world coordinates.
        radius: Maximum three-dimensional distance from the centre.
        limit: Search budget in expanded positions for this leg.

    Returns:
        Accepted steps excluding the start, in walking order.

    Raises:
        ValueError: No verified approach was found within the search budget.
    """
    terrain = scene.ground
    queue = [(max(0, dist(start, target) - radius), 0, start)]
    costs = {start: 0}
    parents = {start: None}
    while queue:
        _, length, here = heappop(queue)
        if length != costs[here]:
            continue
        distance = dist(here, target)
        end = None
        if radius < distance <= terrain.step:
            end = _approach_step(scene, here, target, radius)
        if distance <= radius or end is not None:
            path = [] if end is None else [end]
            while here != start:
                path.append(here)
                here = parents[here]
            return path[::-1]
        if limit <= 0:
            raise ValueError(f"Walk route search budget exhausted near {target}")
        limit -= 1
        x, z = terrain.cell_at(here[0], here[2])
        for dx, dz in product((-1, 0, 1), repeat=2):
            px = (x + dx + 0.5) * terrain.step
            pz = (z + dz + 0.5) * terrain.step
            for height in terrain.surfaces_at(px, pz):
                point = _wire_position((px, height, pz))
                cost = length + dist(here, point)
                if cost < costs.get(point, float("inf")) and scene.accepts_move(here, point):
                    parents[point] = here
                    costs[point] = cost
                    heappush(queue, (cost + max(0, dist(point, target) - radius), cost, point))
    raise ValueError(f"No verified walking route to {target}")


def _walk_positions(scene, manifest):
    """Keep the reachable prefix of each independent path from the spawn point."""
    positions = [scene.spawn]
    goals = manifest.get("walk_waypoints", [])
    if not isinstance(goals, list) or (goals and not scene.require_ground_contact):
        raise ValueError("Walk waypoints require a grounded scene and an ordered list")
    for goal in goals:
        if not isinstance(goal, dict):
            raise ValueError("Invalid walk waypoint")
        target, radius = goal.get("position"), goal.get("radius")
        if not valid_position(target) or type(radius) not in (int, float) or not 0 <= radius <= 1e7:
            raise ValueError("Invalid walk waypoint")
        positions.extend(_walk_to(scene, tuple(positions[-1]), target, radius))
    for route in manifest.get("walk_routes", []):
        current = scene.spawn
        for position in route:
            if not valid_position(position):
                raise ValueError("Invalid walk route position")
            position = _wire_position(position)
            if not scene.accepts_move(current, position):
                break
            positions.append(position)
            current = position
    return positions


def _start_targets(scene, combat, manifest, bag, missions, positions):
    """Trace ordinary attack and pickup positions independently from the scene spawn."""
    if bag is None or scene.copy_deadline is not None or scene.practice_admission is not None:
        raise ValueError("A start route needs a backpack and an ordinary scene")
    if combat == {"targets": []}:
        return set(), Counter()
    attacks, targets, _ = parse_combat(combat, {scene.class_id: scene}, missions)
    attack = attacks.get(manifest["profession"])
    ready = attack and manifest.get("level", 1) >= attack.min_level
    actors = {npc.server_id: npc for npc in scene.npcs}
    prerequisites = {key: [(key[0], parent) for parent in target.requires_defeated]
                     for key, target in targets.items()}
    reachable = set()
    victories = Counter()
    for key in TopologicalSorter(prerequisites).static_order():
        target = targets[key]
        for drop in target.victory_drop_options():
            item = bag.items.get(drop.item_id)
            if item is None or item.pickup_bound is None or drop.quantity > item.max_stack:
                raise ValueError(f"Unpickable reward {drop.item_id} on target {key}")
        if not ready or not reachable.issuperset(prerequisites[key]):
            continue
        actor = actors[key[1]]
        radius = attack.effect.radius
        if target.shared_respawn_ms is not None:
            radius = min(radius, PICKUP_RADIUS)
        if any(dist(p, actor.position) <= radius for p in positions):
            reachable.add(key)
            if target.shared_respawn_ms is None:
                victories[(key[0], actor.data_id), target.requires_mission] += 1
    return reachable, victories


def _activity_sources(activity, scene, victories, bag, manifest, daily, vendor):
    """Claim each milestone independently after eligible personal victories in one day."""
    level = manifest.get("level", 1)
    npc = activity.rule.npc_data_id
    count = min(victories[(scene.class_id, npc), None], activity.rule.limit)
    role = {"id": 1, "level": level}
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY)")
        database.execute("INSERT INTO global_roles VALUES (1)")
        for schema in (BAG_SCHEMA, ACTIVENESS_SCHEMA, ADDITIONAL_ACTIVENESS_CLAIMS_SCHEMA):
            database.execute(schema)
        if vendor:
            for schema in (WALLET_SCHEMA, DAILY_PURCHASE_SCHEMA, ACCOUNT_DAILY_PURCHASE_SCHEMA):
                database.execute(schema)
        for _ in range(count):
            activity.award_defeat(database, role, 0, npc)
        points = activity.points(activity.progress(database, 1, 0)[0])
        database.commit()
        for reward in (activity.reward, *activity.additional_rewards):
            claimed = activity.claim(database, role, 0, bag, reward) is not None
            name = f"Activeness {reward.claim_id} via NPC {npc} ({points}/{reward.required_points} points)"
            yield {"name": name, "item_id": reward.item_id, "available": claimed}
            if claimed:
                for offer in _exchange_sources(daily, bag, {reward.item_id: reward.quantity}, level):
                    yield offer | {"name": f"{name} -> {offer['name']}"}
                if vendor:
                    yield from _reward_purchases(database, vendor, manifest, bag, 1, 0, name)
            database.rollback()


def _pickup_batches(drops, bag, item, required):
    """Yield the full quantity, batch size and evidence for each repeatable pickup.

    Args:
        drops: Accessible repeatable drops grouped by item and stack size.
        bag: Backpack profile with pickup binding and stack limits.
        item: Required material ID.
        required: Total units consumed by the proposed recipe sequence.

    Yields:
        The actual stock, single pickup size and source including the number of pickups.
    """
    material = bag.items[item]
    if material.pickup_bound is None:
        return
    for size, source in drops.get(item, {}).items():
        if 0 < size <= material.max_stack:
            count = (required + size - 1) // size
            yield count * size, size, f"{source} ({count} pickups of {item})"


def _replay_recipe(database, bag, recipes, route, material, amount, drops):
    """Replay all stages with full pickups, retaining leftover materials.

    Args:
        database: Isolated database rolled back after every attempt.
        bag: Profile defining pickup binding and available slots.
        recipes: Formulas by ID.
        route: Formula IDs ordered from raw material to final product.
        material: Primary resource at the start of the chain.
        amount: Full primary pickups including surplus.
        drops: Repeatable sources for secondary ingredients.

    Returns:
        A list of steps as text, or None if the recipe cannot be replayed.
    """
    cycles = []
    secondary = Counter()
    needed = 1
    for key in reversed(route):
        recipe = recipes[key]
        cycles.append((key, needed))
        if recipe.second_material is not None:
            secondary[recipe.second_material] += needed * recipe.second_quantity
        needed *= recipe.quantity
    supplies = []
    try:
        if add_items(database, 1, bag, material, amount, bound=bag.items[material].pickup_bound) is None:
            return None
        for item, required in secondary.items():
            choice = min(_pickup_batches(drops, bag, item, required), default=None)
            if choice is None:
                return None
            total, _, source = choice
            if add_items(database, 1, bag, item, total, bound=bag.items[item].pickup_bound) is None:
                return None
            supplies.append(source)
        for key, count in reversed(cycles):
            for _ in range(count):
                if combine_items(database, 1, bag, recipes[key], non_bound_only=False) is None:
                    return None
        return " -> ".join([*supplies, *(f"Combine {key} x{count}" for key, count in reversed(cycles))])
    finally:
        database.rollback()


def _staged_recipe(database, bag, recipes, route, pickup):
    """Check one exact batch per stage with space reserved for unfinished higher stages.

    Before the final input of a recipe, at most quantity minus one units are
    waiting for it. Earlier iterations need no more space. All input comes
    from one repeatable source with a single binding, without leftovers.
    """
    base = recipes[route[0]].material
    if len(route) < 2 or recipes[route[0]].quantity % pickup or any(recipes[k].second_material for k in route):
        return None
    if len({base, *(recipes[key].product for key in route)}) != len(route) + 1:
        return None
    slots = bag.slots
    count = 1
    steps = []
    for key in reversed(route):
        recipe = recipes[key]
        capacity = bag.items[recipe.material].max_stack
        if recipe.quantity > slots * capacity:
            return None
        try:
            profile = replace(bag, slots=slots)
            bound = bag.items[base].pickup_bound
            if add_items(database, 1, profile, recipe.material, recipe.quantity, bound=bound) is None:
                return None
            if combine_items(database, 1, profile, recipe, non_bound_only=False) is None:
                return None
        finally:
            database.rollback()
        steps.append(f"Combine {key} x{count}")
        count *= recipe.quantity
        waiting = recipe.quantity - 1
        slots -= (waiting + capacity - 1) // capacity
    return "staged: " + " -> ".join(reversed(steps))


def _combine_sources(recipes, drops, bag):
    """Check each final formula using the cheapest material route per repeatable base."""
    if not recipes:
        return
    routes = recipe_routes({k: (r.material, r.quantity, r.product) for k, r in recipes.items()
                            if r.second_material is None or r.second_material in drops}, drops)

    def candidates(recipe):
        for base, (cost, path) in routes.get(recipe.material, {}).items():
            for batch in _pickup_batches(drops, bag, base, recipe.quantity * cost):
                yield path, base, *batch

    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY)")
        database.execute("INSERT INTO global_roles VALUES (1)")
        database.execute(BAG_SCHEMA)
        database.commit()
        for key, recipe in recipes.items():
            for path, base, amount, pickup, source in candidates(recipe):
                if key in path:
                    continue
                route = (*path, key)
                steps = _replay_recipe(database, bag, recipes, route, base, amount, drops)
                if not steps:
                    steps = _staged_recipe(database, bag, recipes, route, pickup)
                if steps:
                    yield {"name": f"{source} -> {steps}", "item_id": recipe.product}
                    break
            else:
                yield {"name": f"Combine {key} (no fitting repeatable drop)",
                       "item_id": recipe.product, "available": False}


def _cover_catalog(rows, table, excluded):
    """Include client IDs outside the active profile without claiming they are obtainable."""
    indexed = {row["item_id"]: row for row in rows}
    seen = set()
    with table.open(encoding="utf-8-sig", newline="") as stream:
        records = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        fields = records.fieldnames or ()
        if len(set(fields)) != len(fields) or not {"Id", "ClassID", "SubClassID", "Name"} <= set(fields):
            raise ValueError("Invalid item catalog columns")
        for record in records:
            key = record["Id"]
            if key == "INT" or key.startswith("#"):
                continue
            if not key.isascii() or not key.isdecimal() or int(key) in seen:
                raise ValueError(f"Invalid or duplicate item ID {key}")
            item = int(key)
            seen.add(item)
            if item not in indexed:
                reason = excluded.get(item, "").strip()
                indexed[item] = {"item_id": item, "name": record["Name"],
                                 "status": "excluded" if reason else "unreviewed",
                                 "reason": reason or "Not included in the audited profile"}
            indexed[item].update(class_id=int(record["ClassID"]), subclass_id=int(record["SubClassID"]))
    if missing := (indexed.keys() | excluded.keys()) - seen:
        raise ValueError(f"Profile items absent from client catalog: {sorted(missing)}")
    return [indexed[item] for item in sorted(indexed)]


def report(combat, manifest, output, *, bag=None, missions=None, shop=None, craft=None, exchange=None,
           start_scene=None, daily_sign_in=False, new_server_gift=None, token_shop=None, common_items=None,
           item_combine=None, activeness=None, progression=None, starting_stats=None):
    """Check declared noncombat routes and rewards of explicitly accessible targets.

    Returns:
        Exit status 1 for any unexplained item, otherwise 0.
    """
    catalog = {int(key): name for key, name in manifest["catalog"].items()}
    if not catalog:
        raise ValueError("An item catalog is required")
    excluded = {int(key): reason for key, reason in manifest.get("excluded", {}).items()}
    sources = list(manifest.get("sources", []))
    bag = parse_bag(bag)
    missions = parse_missions(missions)
    activity = parse_activeness(activeness, bag)
    if activity and (start_scene is None or activity.rule.npc_data_id is None):
        raise ValueError("Activeness requires a start scene and a defeat objective")
    if start_scene is None and "walk_waypoints" in manifest:
        raise ValueError("Walk waypoints require a start scene")
    positions = _walk_positions(start_scene, manifest) if start_scene else []
    if start_scene is None:
        active, victories = {tuple(key) for key in manifest["available_targets"]}, None
    else:
        active, victories = _start_targets(start_scene, combat, manifest, bag, missions, positions)
    if bag and (difference := catalog.keys() ^ bag.items.keys()):
        raise ValueError(f"Catalog differs from bag for items {sorted(difference)}")
    daily = parse_exchange(exchange, bag)
    calendar = parse_daily_sign_in(daily_sign_in, bag)
    gift = NewServerGift.parse(new_server_gift, bag) if new_server_gift is not None else None
    event = parse_token_shop(token_shop, bag)
    vendor = parse_shop(shop, bag) if shop is not None else None
    nearby = vendor is not None and (start_scene is None or any(vendor.nearby(start_scene, p) for p in positions))
    sources.extend(_profile_sources(manifest, bag, missions, victories, daily, start_scene, positions,
                                    vendor=vendor, nearby=nearby))
    if not nearby:
        vendor = None
    if activity:
        sources.extend(_activity_sources(activity, start_scene, victories, bag, manifest, daily, vendor))
    if craft is not None:
        sources.extend(_craft_sources(manifest, parse_craft(craft, bag), bag, start_scene, positions))
    if daily:
        offer = daily.offers[HERO_OFFER]
        sources.append({"name": "Hero's Order", "item_id": offer.item_id,
                        "available": (manifest.get("level", 1) >= offer.min_level
                                      and daily.starting_glory_coins >= offer.price)})
    recipes = parse_item_combine(item_combine, bag)
    drops = {}
    for target in combat["targets"]:
        key = target["scene_class"], target["server_id"]
        name = f"Target {key[0]}/{key[1]}"
        pool = target.get("victory_drop_pool")
        if "victory_drop_pool_id" in target:
            pool_id = str(target["victory_drop_pool_id"])
            name += f" pool {pool_id}"
            pool = combat["victory_drop_pools"][pool_id]
        if pool is not None:
            rewards = [(item.item_id, item.quantity) for _, item in VictoryDropPool.parse(pool).entries]
        elif "victory_drop" in target:
            rewards = [(target["victory_drop"]["item_id"], target["victory_drop"]["quantity"])]
        else:
            continue
        level = manifest.get("level", 1)
        available = key in active and level >= target.get("min_solo_drop_level", 0)
        for item, quantity in rewards:
            sources.append({"item_id": item, "name": name, "available": available})
            if available and bag and bag.reward_box and item == bag.reward_box.item_id and bag.reward_box.allow_stack:
                sources.extend(_box_pickup_sources(bag, level, quantity, name))
            if available and positive_item_integer(target.get("shared_respawn_ms")):
                drops.setdefault(item, {}).setdefault(quantity, name)
                sources.extend(_exchange_sources(daily, bag, {item: None}, level))
    walks = len(manifest.get("walk_routes", [])) + bool(manifest.get("walk_waypoints"))
    training = {}
    if vendor and start_scene and bag and walks <= 1 and vendor.nearby(start_scene, positions[-1]):
        training = _training_levels(combat, active, manifest, progression, starting_stats)
        if drops:
            sources.extend(_resale_sources(vendor, manifest, bag, drops, training))
    if calendar or gift or event or (bag and bag.festival):
        sources.extend(_calendar_sources(manifest, bag, calendar, gift, daily, event, drops, vendor, training))
    sources.extend(_combine_sources(recipes, drops, bag))
    referenced = set(excluded) if common_items is None else set()
    for source in sources:
        referenced.add(source["item_id"])
        referenced.update(source.get("requires", []))
    if unknown := referenced - catalog.keys():
        raise ValueError(f"Unknown item IDs {sorted(unknown)}")
    rows = audit(catalog, sources, excluded)
    if common_items is not None:
        rows = _cover_catalog(rows, common_items, excluded)
    output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return int(any(row["status"] in ("missing", "unreviewed") for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("combat", "manifest", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    optional = ("bag", "missions", "shop", "craft", "exchange", "daily_sign_in",
                "new_server_gift", "token_shop", "item_combine", "activeness", "progression", "starting_stats")
    for name in optional:
        parser.add_argument("--" + name.replace("_", "-"), type=Path)
    parser.add_argument("--start-scene", type=Path)
    parser.add_argument("--common-items", type=Path, help="Require coverage of every ID in CommonItem_JD.txt")
    parser.add_argument("--item-tables", type=Path)
    args = parser.parse_args()
    if args.item_tables and not args.bag:
        parser.error("--item-tables requires --bag")
    profiles = {name: getattr(args, name) for name in optional if getattr(args, name)}
    inputs = (args.manifest, args.combat, args.start_scene, args.common_items, *profiles.values())
    output = args.output.resolve()
    if output in {path.resolve() for path in inputs if path} or (
            args.item_tables and output.is_relative_to(args.item_tables.resolve())):
        parser.error("Choose a separate report path")
    settings = {name: json.loads(path.read_text(encoding="utf-8")) for name, path in profiles.items()}
    if args.item_tables:
        settings["bag"] = backpack_from_tables(args.item_tables, settings["bag"])
    if args.start_scene:
        settings["start_scene"] = load_scene(args.start_scene)
    return report(json.loads(args.combat.read_text(encoding="utf-8")),
                  json.loads(args.manifest.read_text(encoding="utf-8")), args.output,
                  common_items=args.common_items, **settings)


if __name__ == "__main__":
    raise SystemExit(main())
