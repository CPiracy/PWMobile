"""Bound-material recipes for the Global bag Combine window."""

from dataclasses import dataclass

from global_inventory import add_items, consume_item_stack, load_bag, positive_item_integer
from global_wire import scalar_fields


ITEM_COMBINE = 12104


@dataclass(frozen=True)
class CombineRecipe:
    material: int
    quantity: int
    product: int


def parse_item_combine(config, bag):
    if config is None:
        return {}
    if bag is None or not isinstance(config, dict) or not config:
        raise ValueError("Item Combine requires a backpack and a recipe profile")
    recipes = {}
    for key, row in config.items():
        if not isinstance(key, str) or not key.isascii() or not key.isdecimal() or len(key) > 10:
            raise ValueError("Invalid Item Combine recipe ID")
        recipe_id = int(key)
        if not positive_item_integer(recipe_id) or recipe_id in recipes:
            raise ValueError("Invalid or duplicated Item Combine recipe ID")
        if (not isinstance(row, dict) or row.keys() != {"material", "quantity", "product"}
                or not all(map(positive_item_integer, row.values()))):
            raise ValueError("An Item Combine recipe requires a material, quantity and product")
        recipe = CombineRecipe(**row)
        if recipe.material == recipe.product or not {recipe.material, recipe.product} <= bag.items.keys():
            raise ValueError("Item Combine requires two different configured backpack items")
        recipes[recipe_id] = recipe
    return recipes


def item_combine_recipe_id(payload):
    """Read one ordinary Combine cycle with the non-bound-only option unchecked."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == len(values) == 3 and values[2] == 1 and values[3] == 0 and positive_item_integer(values[1]):
        return values[1]
    return None


def combine_bound_items(database, role_id, bag, recipe):
    """Spend bound stacks and grant one product, with caller rollback on refusal."""
    materials = [(slot, stack) for slot, stack in load_bag(database, role_id).items()
                 if stack.item_id == recipe.material and stack.bound]
    needed = recipe.quantity
    if sum(stack.quantity for _, stack in materials) < needed:
        return None
    changes = {}
    for slot, stack in materials:
        consumed = min(stack.quantity, needed)
        changes.update(consume_item_stack(database, role_id, slot, stack, consumed))
        needed -= consumed
        if not needed:
            break
    products = add_items(database, role_id, bag, recipe.product, 1, bound=True)
    return None if products is None else changes | products
