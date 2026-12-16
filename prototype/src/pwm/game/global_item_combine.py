"""One-cycle recipes for the Global bag Combine window."""

from dataclasses import dataclass

from pwm.game.global_inventory import add_items, consume_item_stack, load_bag, positive_item_integer
from pwm.protocol.global_wire import scalar_fields

ITEM_COMBINE = 12104


@dataclass(frozen=True)
class CombineRecipe:
    material: int
    quantity: int
    product: int
    second_material: int | None = None
    second_quantity: int | None = None


def parse_item_combine(config, bag):
    if config is None:
        return {}
    if bag is None or not isinstance(config, dict) or not config:
        raise ValueError("Item Combine requires a backpack and a recipe profile")
    recipes = {}
    required = {"material", "quantity", "product"}
    with_second = required | {"second_material", "second_quantity"}
    for key, row in config.items():
        if not isinstance(key, str) or not key.isascii() or not key.isdecimal() or len(key) > 10:
            raise ValueError("Invalid Item Combine recipe ID")
        recipe_id = int(key)
        if not positive_item_integer(recipe_id) or recipe_id in recipes:
            raise ValueError("Invalid or duplicated Item Combine recipe ID")
        if (
            not isinstance(row, dict)
            or row.keys() not in (required, with_second)
            or not all(map(positive_item_integer, row.values()))
        ):
            raise ValueError("Item Combine requires a material, quantity and product, with both second fields if used")
        recipe = CombineRecipe(**row)
        items = [recipe.material, recipe.product]
        if recipe.second_material is not None:
            items.append(recipe.second_material)
        if len(set(items)) != len(items) or not bag.items.keys() >= set(items):
            raise ValueError("Item Combine requires different configured backpack items")
        recipes[recipe_id] = recipe
    return recipes


def item_combine_request(payload):
    """Read one Combine cycle and its explicit binding mode.

    Args:
        payload: Encoded request containing a recipe ID, cycle count and binding mode.

    Returns:
        The recipe ID and non-bound-only flag, or None for an unsupported request.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == len(values) == 3 and values[2] == 1 and values[3] in (0, 1) and positive_item_integer(values[1]):
        return values[1], bool(values[3])
    return None


def combine_items(database, role_id, bag, recipe, *, non_bound_only, force_bound=False, grant=add_items):
    """Spend the eligible materials and grant one product.

    Ordinary Combine spends bound stacks first. The stable sort preserves
    backpack slot order for stacks with the same binding.

    Args:
        database: Connection in the caller's write transaction.
        role_id: Character who owns the backpack.
        bag: Profile defining the backpack capacity and its configured items.
        recipe: Required materials, their amounts and the product for one cycle.
        non_bound_only: Whether to spend only unbound stacks.
        force_bound: Whether the product is always bound.
        grant: Transactional delivery operation that preserves the computed binding.

    Returns:
        Changed backpack slots, or None if materials are insufficient or the
        product does not fit. The caller must roll back a refused cycle.

    Raises:
        sqlite3.IntegrityError: A validated material or product write failed.
    """
    remaining = {recipe.material: recipe.quantity}
    if recipe.second_material is not None:
        remaining[recipe.second_material] = recipe.second_quantity
    materials = sorted(
        (
            (slot, stack)
            for slot, stack in load_bag(database, role_id).items()
            if stack.item_id in remaining and (not non_bound_only or not stack.bound)
        ),
        key=lambda entry: not entry[1].bound,
    )
    planned = []
    for slot, stack in materials:
        if needed := remaining[stack.item_id]:
            consumed = min(stack.quantity, needed)
            planned.append((slot, stack, consumed))
            remaining[stack.item_id] -= consumed
    if any(remaining.values()):
        return None
    changes = {}
    bound = force_bound
    for slot, stack, consumed in planned:
        changes.update(consume_item_stack(database, role_id, slot, stack, consumed))
        bound = bound or stack.bound
    products = grant(database, role_id, bag, recipe.product, 1, bound=bound)
    return None if products is None else changes | products
