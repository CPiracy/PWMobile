"""One-cycle recipes for the Global bag Combine window."""

from dataclasses import dataclass

from pwm.game.global_inventory import add_items, consume_item_stack, load_bag, positive_item_integer
from pwm.protocol.catalog import unsigned_arguments

ITEM_COMBINE = 12104


@dataclass(frozen=True)
class CombineRecipe:
    material: int
    quantity: int
    product: int
    second_material: int | None = None
    second_quantity: int | None = None
    extra_materials: tuple[tuple[int, int], ...] = ()

    @property
    def ingredients(self):
        """Return ordered inventory requirements for one combine cycle."""
        second = () if self.second_material is None else ((self.second_material, self.second_quantity),)
        return ((self.material, self.quantity), *second, *self.extra_materials)

    @property
    def item_ids(self):
        """Return the inputs and output that must be configured in the backpack."""
        first, *extra = self.ingredients
        return (first[0], self.product, *(item_id for item_id, _ in extra))


def parse_combine_recipe(row):
    """Validate ingredients and product for one Combine recipe.

    Args:
        row: Inline recipe with one or two materials, amounts and product.

    Returns:
        Parsed recipe with mutually distinct item IDs.

    Raises:
        ValueError: A quantity, item ID or material field is invalid.
    """
    required = {"material", "quantity", "product"}
    with_second = required | {"second_material", "second_quantity"}
    if (
        not isinstance(row, dict)
        or row.keys() not in (required, with_second)
        or not all(map(positive_item_integer, row.values()))
    ):
        raise ValueError("Item Combine requires a material, quantity and product, with both second fields if used")
    recipe = CombineRecipe(**row)
    if len(set(recipe.item_ids)) != len(recipe.item_ids):
        raise ValueError("Item Combine requires different configured backpack items")
    return recipe


def parse_item_combine(config, bag):
    """Load ordinary Combine recipes keyed by the native formula ID.

    Args:
        config: Optional catalog of recipes keyed by decimal ID.
        bag: Backpack catalog holding the recipes' input and output items.

    Returns:
        Recipes keyed by integer formula ID, or an empty mapping when disabled.

    Raises:
        ValueError: A recipe or its backpack item references are invalid.
    """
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
        recipe = parse_combine_recipe(row)
        if not bag.items.keys() >= set(recipe.item_ids):
            raise ValueError("Item Combine requires different configured backpack items")
        recipes[recipe_id] = recipe
    return recipes


def item_combine_request(payload, *, decoded=None):
    """Read one Combine cycle and its explicit binding mode.

    Args:
        payload: Encoded request containing a recipe ID, cycle count and binding mode.
        decoded: Optional request model from the dispatcher.

    Returns:
        The recipe ID and non-bound-only flag, or None for an unsupported request.
    """
    args = unsigned_arguments(ITEM_COMBINE, payload, 3, decoded=decoded)
    if args and args[1] == 1 and args[2] in (0, 1) and positive_item_integer(args[0]):
        return args[0], bool(args[2])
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
        pwm.db.errors.IntegrityError: A validated material or product write failed.
    """
    remaining = dict(recipe.ingredients)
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
