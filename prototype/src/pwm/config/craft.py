"""Complete missing deterministic outputs before validating game profiles."""


def _single_output(path, reward):
    """Return one guaranteed output for a single-result game operation."""
    if len(reward.items) != 1 or reward.items[0].chance is not None:
        raise ValueError(f"{path} requires one guaranteed output")
    return reward.items[0]


def complete_craft(rules, craft, combine):
    """Fill missing gather, production and combination results.

    Args:
        rules: Validated TOML craft additions.
        craft: Existing gathering point and production profile.
        combine: Existing recipes with material costs keyed by formula ID.

    Returns:
        Updated profiles without changing the source mappings.

    Raises:
        ValueError: A rule has no matching operation or would change known data.
    """
    for section, key, identifier in (("gather", "source", "pos_id"), ("produce", "recipe", "item_id")):
        for number, reward in getattr(rules, section).items():
            path = f"craft.{section}.{number}"
            row = craft.get(key) if isinstance(craft, dict) else None
            if not isinstance(row, dict) or row.get(identifier) != number:
                raise ValueError(f"{path} has no matching {key}")
            output = _single_output(path, reward)
            if row.get("item_id", output.id) != output.id or "quantity" in row:
                raise ValueError(f"{path} conflicts with the configured item or quantity")
            craft = {**craft, key: {**row, "item_id": output.id, "quantity": output.quantity}}
    if rules.combine:
        if not isinstance(combine, dict):
            raise ValueError("craft.combine requires a formula profile")
        combine = combine.copy()
        for number, reward in rules.combine.items():
            path = f"craft.combine.{number}"
            row = combine.get(str(number))
            output = _single_output(path, reward)
            if not isinstance(row, dict) or "product" in row or output.quantity != 1:
                raise ValueError(f"{path} needs a formula missing its single product")
            combine[str(number)] = {**row, "product": output.id}
    if rules.decompose:
        raise ValueError("craft.decompose requires a decomposition handler")
    return craft, combine
