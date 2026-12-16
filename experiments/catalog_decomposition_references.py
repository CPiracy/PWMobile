"""Extract item references from the Global XinFa insight dismantling tables."""

from collections import defaultdict

from pwm.game.global_inventory import positive_item_integer

_QUALITIES = ("HuLun", "XiaoCheng", "DaCheng", "WanMei")
_EMPTY_PAIRS = {(-1, -1), (-1, 0)}


def xinfa_resolve_references(items, bases, recipes):
    """Index explicit XinFa insight dismantling outputs by catalog item ID.

    Args:
        items: Catalog keyed by item ID.
        bases: Decoded XinFaBase rows keyed by row ID.
        recipes: Decoded XinFaXinDeResolve rows keyed by row ID.

    Returns:
        References with the input item, recipe, level, quality and quantity.
        Unknown items and invalid reward lists contribute no references.

    Raises:
        ValueError: More than one recipe declares the same group and level.
    """
    groups = defaultdict(dict)
    for recipe_id, row in sorted(recipes.items()):
        group, level = row["m_GroupId"], row["m_Level"]
        if not (positive_item_integer(group) and positive_item_integer(level)):
            continue
        if level in groups[group]:
            raise ValueError(f"Duplicate XinFa resolve recipe for group {group}, level {level}")
        groups[group][level] = recipe_id, row

    references = defaultdict(list)
    for base_id, base in sorted(bases.items()):
        group = base["m_ResolveGroupId"]
        for quality in _QUALITIES:
            source = base[f"m_{quality}XinDeItemId"]
            if not positive_item_integer(source) or source not in items:
                continue
            for level, (recipe_id, row) in groups.get(group, {}).items():
                item_ids, counts = row[f"m_{quality}ItemId"], row[f"m_{quality}ItemCount"]
                if len(item_ids) != len(counts):
                    continue
                outputs = [pair for pair in zip(item_ids, counts, strict=True) if pair not in _EMPTY_PAIRS]
                if any(not (positive_item_integer(item) and positive_item_integer(amount))
                       or item not in items for item, amount in outputs):
                    continue
                for item, amount in outputs:
                    references[item].append({
                        "kind": "xinfa_resolve",
                        "input_item_id": source,
                        "xinfa_id": base_id,
                        "resolve_group_id": group,
                        "resolve_row_id": recipe_id,
                        "level": level,
                        "quality": quality,
                        "quantity": amount,
                    })
    return dict(references)
