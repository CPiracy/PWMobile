#!/usr/bin/env python3
"""Export selected Combine recipes as local server profiles."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from inspect_dungeon_catalog import read_table
from pwm.game.global_inventory import positive_item_integer


def _recipe(row, *, include_two_materials):
    """Return a runtime-supported recipe from one Global CompoundFormula row.

    Args:
        row: Decoded product ID and the parallel material and quantity arrays.
        include_two_materials: Whether to export recipes with both material fields.

    Returns:
        The server recipe fields, or None for a formula outside its scope.

    Raises:
        ValueError: Material and quantity arrays have different lengths.
    """
    materials = [(item, count) for item, count in zip(row["m_Stuff"], row["m_StuffCount"], strict=True)
                 if (item, count) != (-1, -1)]
    product = row["m_ProductId"]
    if not materials or len(materials) > (2 if include_two_materials else 1):
        return None
    if not positive_item_integer(product) or not all(
        positive_item_integer(item) and positive_item_integer(quantity) for item, quantity in materials
    ):
        return None
    if len({product, *(item for item, _ in materials)}) != len(materials) + 1:
        return None
    material, quantity = materials[0]
    recipe = {"material": material, "quantity": quantity, "product": product}
    if len(materials) == 2:
        recipe["second_material"], recipe["second_quantity"] = materials[1]
    return recipe


def item_combine_profile(formulas, formula_ids, *, include_two_materials=False):
    """Export a specified sequence of runtime-supported Global recipes.

    Args:
        formulas: Decoded Global CompoundFormula rows keyed by numeric ID.
        formula_ids: The required formula IDs in output order.
        include_two_materials: Whether to export recipes with two required materials.

    Returns:
        Server recipes keyed by the string form of each recipe ID.

    Raises:
        ValueError: An ID is unknown or its recipe cannot run on the server.
    """
    profile = {}
    for formula_id in formula_ids:
        row = formulas.get(formula_id)
        if row is None:
            raise ValueError(f"Unknown CompoundFormula ID {formula_id}")
        if (recipe := _recipe(row, include_two_materials=include_two_materials)) is None:
            supported = "one or two materials" if include_two_materials else "one material by default"
            raise ValueError(f"CompoundFormula {formula_id} requires {supported}, positive quantities and distinct IDs")
        profile[str(formula_id)] = recipe
    return profile


def combine_chains(formulas, base_items, *, include_two_materials=False):
    """Export structural recipe candidates from explicitly selected base items.

    Keep alternative recipes and require both inputs before following a
    two-material recipe. The graph tracks item IDs, without modeling available
    quantities or backpack capacity.

    Args:
        formulas: Decoded Global CompoundFormula rows keyed by numeric ID.
        base_items: IDs to use as starting materials in the dependency graph.
        include_two_materials: Whether to follow recipes once both material IDs are known.

    Returns:
        Server recipes keyed by string ID, sorted numerically by formula ID.

    Raises:
        ValueError: A base ID is invalid or a row has misaligned material data.
    """
    pending = list(base_items)
    if not all(map(positive_item_integer, pending)):
        raise ValueError("Combine requires positive base item IDs")
    by_material = defaultdict(dict)
    for key, row in formulas.items():
        if (recipe := _recipe(row, include_two_materials=include_two_materials)) is not None:
            by_material[recipe["material"]][key] = recipe
            if "second_material" in recipe:
                by_material[recipe["second_material"]][key] = recipe
    selected = {}
    visited = set()
    while pending:
        item = pending.pop()
        if item in visited:
            continue
        visited.add(item)
        for key, recipe in by_material.get(item, {}).items():
            if key in selected:
                continue
            if "second_material" in recipe and not {recipe["material"], recipe["second_material"]} <= visited:
                continue
            selected[key] = recipe
            pending.append(recipe["product"])
    return {str(key): selected[key] for key in sorted(selected)}


def main():
    """Read the selected recipes from a local APK and write a server profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--dump", type=Path, required=True, help="Matching IL2CPP dump.cs")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--formula", type=int, action="append", help="CompoundFormula ID to import")
    selection.add_argument("--base-item", type=int, action="append", help="Base item whose Combine recipes to import")
    parser.add_argument("--include-two-materials", action="store_true",
                        help="Export two required inputs using the local server's Combine rules")
    parser.add_argument("--output", type=Path, required=True, help="Destination recipe JSON")
    args = parser.parse_args()

    import UnityPy
    from probe_resources import BUNDLE_PATH

    try:
        with ZipFile(args.apk) as archive:
            tables = UnityPy.load(archive.read(BUNDLE_PATH))
        schema = args.dump.read_text(encoding="utf-8-sig")
        formulas, _ = read_table(tables, schema, "CompoundFormula", "JD")
        if args.formula is not None:
            profile = item_combine_profile(formulas, args.formula, include_two_materials=args.include_two_materials)
        else:
            profile = combine_chains(formulas, args.base_item, include_two_materials=args.include_two_materials)
        args.output.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
