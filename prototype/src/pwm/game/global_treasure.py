"""Spend an owned treasure map only after a confirmed visit to its assigned site."""

from math import dist, isfinite
from uuid import uuid4

from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_inventory import BACKPACK, consume_item_stack, item_for_use
from pwm.game.global_missions import MissionArea, credit_item_operation
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN
from pwm.protocol.catalog import single_values

DIG = 11611
DIG_RESULT = 11488


def validate_maps(profiles, scenes, bag):
    """Index map items whose destinations are reachable in the authored public scenes."""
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


def dig_order(payload, *, decoded=None):
    """Read an owned backpack GUID and a finite advertised position."""
    values = single_values(DIG, payload, decoded=decoded)
    if values is None or values.keys() != {1, 2, 3, 4, 5} or not values[1] or values[2] != BACKPACK:
        return None
    position = tuple(values[key] for key in (3, 4, 5))
    return (values[1], position) if all(isfinite(value) for value in position) else None


def dig(database, bag, maps, missions, starting_silver, role, scene, guid, requested, position):
    """Spend one map and save its reward and quest credit in the caller's transaction."""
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
    return slots, balance, updates
