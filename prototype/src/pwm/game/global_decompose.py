"""Enable manual backpack decomposition only for configured CommonItem rules."""

from graphlib import CycleError, TopologicalSorter

from pwm.game.global_inventory import MAX_BAG_GUID, consume_item_stack, owned_bag_stack, positive_item_integer
from pwm.protocol.catalog import single_values

ITEM_DECOMPOSE = 11256


def arguments(payload, decoded):
    """Read an unambiguous manual request with a concrete GUID and quantity."""
    fields = single_values(ITEM_DECOMPOSE, payload, decoded=decoded)
    if not fields or set(fields) not in ({1, 2}, {1, 2, 3}) or fields.get(3):
        return None
    if 0 < fields[1] <= MAX_BAG_GUID and positive_item_integer(fields[2]):
        return fields[1], fields[2]
    return None


def resolve_decomposition(bag, rules):
    """Join server outputs to explicit table references, never to matching item numbers.

    Args:
        bag: Selected catalog with CommonItem decomposition IDs.
        rules: Output definitions keyed by positive decomposition ID.

    Returns:
        Guaranteed products per unit indexed by eligible input item.

    Raises:
        ValueError: A rule lacks ordinary source items, has invalid outputs or forms a cycle.
    """
    if not rules:
        return {}
    if bag is None:
        raise ValueError("craft.decompose requires a table-backed bag")
    protected = set(bag.equipment)
    for rule in (bag.container, bag.gem_socket, bag.reward_box):
        if rule is not None:
            protected.add(rule.item_id)
    if bag.refinement is not None:
        protected.update(bag.refinement.eligible_item_ids)
    inputs = {
        item_id: item.decompose_id
        for item_id, item in bag.items.items()
        if item.decompose_id in rules
        and item_id not in protected
        and item.max_stack > 1
        and item.pneuma_card is None
        and item.mount_skin is None
        and item.costume is None
    }
    missing = rules.keys() - set(inputs.values())
    if missing:
        raise ValueError(f"craft.decompose.{min(missing)} has no eligible CommonItem.DecomposeId")
    outputs = {}
    for number, rule in rules.items():
        path = f"craft.decompose.{number}"
        amounts = {}
        for row in rule.items:
            if row.chance is not None or row.id not in bag.items:
                raise ValueError(f"{path} requires guaranteed catalog items")
            amount = amounts.get(row.id, 0) + row.quantity
            if not positive_item_integer(amount) or amount > bag.items[row.id].max_stack * bag.slots:
                raise ValueError(f"{path} exceeds backpack capacity")
            amounts[row.id] = amount
        outputs[number] = amounts
    recipes = {item: outputs[number] for item, number in inputs.items()}
    try:
        TopologicalSorter(recipes).prepare()
    except CycleError as error:
        raise ValueError(f"craft.decompose cycle: {error.args[1]}") from error
    return recipes


def decompose(database, role_id, bag, recipes, guid, count, grant):
    """Spend one ordinary stack and issue each product in the same transaction.

    Args:
        database: Current write transaction.
        role_id: Character that owns the input stack.
        bag: Active inventory catalog.
        recipes: Validated products by input item.
        guid: Selected stack identity.
        count: Number of input units.
        grant: Transactional delivery operation.

    Returns:
        Updated slots, or None when the caller must roll back.
    """
    selected = owned_bag_stack(database, role_id, guid)
    if selected is None:
        return None
    slot, stack = selected
    outputs = recipes.get(stack.item_id)
    if not outputs or not 1 <= count <= stack.quantity:
        return None
    changes = consume_item_stack(database, role_id, slot, stack, count)
    for item_id, quantity in outputs.items():
        total = count * quantity
        if not positive_item_integer(total):
            return None
        bound = stack.bound or bag.items[item_id].bound
        slots = grant(database, role_id, bag, item_id, total, bound=bound)
        if slots is None:
            return None
        changes.update(slots)
    return changes
