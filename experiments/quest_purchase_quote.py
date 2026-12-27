"""Quote ordinary NPC purchases without replaying them as quest events."""

from dataclasses import dataclass

from pwm.game.global_game import Scene, valid_position
from pwm.game.global_shop import MAX_PURCHASE_QUANTITY, SILVER_COIN, Shop


@dataclass(frozen=True)
class PurchaseContext:
    """Supply the mounted ordinary NPC shop and its configured delivery policy."""

    shop: Shop
    scenes: dict[int, Scene]
    delivery: str = "bag"


def _nearby_at_snapshot(shop, scene, snapshot):
    """Check the official vendor radius when a position in its scene is given."""
    origin = snapshot.get("scene_class")
    position = snapshot.get("position")
    if origin is not None and origin != shop.scene_class:
        return False
    if origin is not None and valid_position(position):
        return shop.nearby(scene, position)
    return None


def quote_purchase(context, bag, deficit, profession, snapshot, silver):
    """Price a manual bag purchase against one ordinary delivery deficit.

    Args:
        context: Loaded shop, its scene roster and the purchase delivery policy.
        bag: Profile that determines the binding of the purchased stack.
        deficit: Item units required and available at the first modeled shortfall.
        profession: Profession of the creation model being evaluated.
        snapshot: Supplied starting state. Absent wallet and position are unknown.
        silver: Modeled silver left after earlier obligations, or None if unknown.

    Returns:
        A fixed-price offer with separate evidence fields, or None when unsupported.
    """
    key = deficit["item_id"]
    if context.delivery != "bag" or bag is None or key not in bag.items:
        return None
    shop = context.shop
    scene = context.scenes.get(shop.scene_class)
    if scene is None or scene.personal_copy:
        return None
    positions = [npc.position for npc in scene.npcs if npc.data_id == shop.npc_data_id]
    if not positions:
        return None

    shortage = deficit["need"] - deficit["available"]
    supplier = next(((index, offer) for index, offer in shop.catalogs[shop.shop_id].items() if offer.item_id == key), None)
    if supplier is None:
        return None
    index, offer = supplier
    lots = (shortage + offer.quantity - 1) // offer.quantity
    if (
        offer.buy_currency != SILVER_COIN
        or offer.daily_limit is not None
        or offer.profession not in (-1, profession)
        or not 1 <= lots <= MAX_PURCHASE_QUANTITY
    ):
        return None
    price = lots * offer.buy_price
    level = snapshot.get("level")
    starting_silver = snapshot.get("purchase_starting_silver", snapshot.get("silver"))
    if starting_silver is None:
        silver = None
    return {
        "mission_id": deficit["mission_id"],
        "item_id": key,
        "shortage": shortage,
        "lots": lots,
        "units_per_lot": offer.quantity,
        "units_received": lots * offer.quantity,
        "currency_id": SILVER_COIN,
        "price_per_lot": offer.buy_price,
        "total_price": price,
        "bound": bag.items[key].bound,
        "vendor": {
            "shop_id": shop.shop_id, "offer_index": index, "scene_class": shop.scene_class,
            "npc_data_id": shop.npc_data_id, "radius": shop.radius, "positions": positions,
        },
        "wallet": {
            "at_snapshot": starting_silver,
            "at_modeled_shortfall": silver,
            "covers_price": silver >= price if silver is not None else None,
        },
        "eligibility": {
            "minimum_level": offer.min_level,
            "required_profession": offer.profession if offer.profession != -1 else None,
            "level_at_snapshot_meets_minimum": level >= offer.min_level if level is not None else None,
            "scene_acknowledged_at_snapshot": snapshot.get("scene_acknowledged"),
            "near_vendor_at_snapshot": _nearby_at_snapshot(shop, scene, snapshot),
        },
    }
