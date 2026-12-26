"""Spend an owned treasure map only after a confirmed visit to its assigned site."""

from math import dist, isfinite
from uuid import uuid4

from pwm.db import missions as mission_store
from pwm.db.inventory import MAX_BAG_GUID
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_inventory import BACKPACK, consume_item_stack, item_for_use
from pwm.game.global_missions import MissionArea, credit_item_operation
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN
from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import single_values

DIG = 11611
DIG_RESULT = 11488


def validate_maps(profiles, scenes, bag):
    """Index map items whose destinations are reachable in public scenes.

    Args:
        profiles: Authored maps and their confirmed sites.
        scenes: Mounted scenes indexed by class ID.
        bag: Backpack catalog containing the physical maps.

    Returns:
        Dig rules indexed by the map item used by the client.

    Raises:
        ValueError: A map lacks a valid inventory item or a reachable site.
    """
    maps = {}
    for site in profiles:
        scene = scenes.get(site.scene_class)
        area = MissionArea(tuple(site.position), site.radius)
        if (
            bag is None
            or site.item_id not in bag.items
            or site.item_id in maps
            or scene is None
            or not scene.supports_public_return
            or scene.pickup_approach(area) is None
        ):
            raise ValueError(f"Treasure map {site.item_id} requires a distinct item and a reachable public site")
        maps[site.item_id] = site
    return maps


def validate_hunts(maps, missions, scenes, mentor):
    """Resolve each map choice to a unique manual personal battle.

    Args:
        maps: Live treasure map rules indexed by item ID.
        missions: Live ordinary quest profiles indexed by mission ID.
        scenes: Mounted scenes indexed by class ID.
        mentor: Optional mentor board with its own acceptance rules.

    Returns:
        Battle profiles in the common payout pool.

    Raises:
        ValueError: A choice has an incompatible battle or appears on two maps.
    """
    hunts = {}
    mentor_ids = set(mentor.missions) if mentor is not None else set()
    for site in maps.values():
        for key in map(int, site.hunts):
            quest = missions.get(key)
            if (
                quest is None
                or not quest.repeat_daily
                or quest.copy_scene is None
                or not scenes[quest.copy_scene.scene_class].personal_copy
                or key in hunts
                or key in mentor_ids
            ):
                raise ValueError(f"Treasure hunt {key} requires a distinct daily personal battle")
            hunts[key] = quest
    return hunts


def _open_hunt(database, role, site, hunts, now):
    """Select and accept a fresh battle from an available daily pool."""
    role_id = role["id"]
    day = world_day(now)
    if not mission_store.daily_pool_available(database, role_id, tuple(hunts), day):
        return None
    choices = [
        hunt
        for key in site.hunts
        if (hunt := hunts[int(key)]).copy_scene.admits(database, role) and hunt.prerequisite_met(database, role_id)
    ]
    if not choices:
        return None
    hunt = choices[day % len(choices)]
    return hunt if hunt.accept(database, role_id, now=now) else None


def dig_order(payload, *, decoded=None):
    """Read a backpack GUID and a finite advertised position.

    Args:
        payload: Encoded native dig request.
        decoded: Request model already checked by the dispatcher.

    Returns:
        The selected stack GUID and position, or None for an invalid request.
    """
    values = single_values(DIG, payload, decoded=decoded)
    if values is None or values.keys() != {1, 2, 3, 4, 5} or not 0 < values[1] <= MAX_BAG_GUID or values[2] != BACKPACK:
        return None
    position = tuple(values[key] for key in (3, 4, 5))
    return (values[1], position) if all(isfinite(value) for value in position) else None


def dig(database, bag, maps, missions, hunts, role, scene, order, *, starting_silver, now):
    """Spend one map and save its reward and quest credit in the current transaction.

    Args:
        database: Write transaction for the authenticated role.
        bag: Backpack catalog.
        maps: Live map rules keyed by item ID.
        missions: Active objective definitions which track successful digging.
        hunts: Private battles sharing the day's admission and payout.
        role: Saved character validated by the request handler.
        scene: Live public scene containing the dig site.
        order: Client's selected stack GUID and requested position.
        starting_silver: Silver before the role's first wallet write.
        now: World time for a new daily encounter.

    Returns:
        Committed inventory, balance, quest updates and optional battle admission.
    """
    guid, requested = order
    position = tuple(role[axis] for axis in "xyz")
    selected = item_for_use(database, role, bag, guid, 1, additional_item_ids=maps)
    if selected is None or (site := maps.get(selected[1].item_id)) is None:
        return None
    area = MissionArea(tuple(site.position), site.radius)
    if (
        role["level"] < site.min_level
        or scene.class_id != site.scene_class
        or dist(position, requested) > min(site.radius, 1.0)
        or not scene.reaches_pickup(position, area)
    ):
        return None
    role_id = role["id"]
    balance = wallet_balance(database, role_id, SILVER_COIN, starting_silver) + site.silver
    if balance > MAX_BALANCE:
        return None
    hunt = None
    if site.hunts and (hunt := _open_hunt(database, role, site, hunts, now)) is None:
        return None
    action_code = site.hunts[str(hunt.mission_id)] if hunt is not None else None
    slot, stack, _ = selected
    slots = consume_item_stack(database, role_id, slot, stack, 1)
    save_wallet_balance(database, role_id, SILVER_COIN, balance)
    updates = credit_item_operation(
        database,
        missions,
        role_id,
        kind="dig_treasure",
        item_id=site.item_id,
        count=1,
        source_id=site.item_id,
        scene_class=site.scene_class,
        operation_id=uuid4().hex,
    )
    return slots, balance, updates, hunt, action_code
