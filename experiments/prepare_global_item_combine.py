#!/usr/bin/env python3
"""Export selected single-material Combine recipes from a local Global APK."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from inspect_dungeon_catalog import read_table
from pwm.game.global_inventory import positive_item_integer


def _single_material(row):
    """Return a runtime-supported recipe from one Global CompoundFormula row.

    Args:
        row: Decoded product ID and the parallel material and quantity arrays.

    Returns:
        The server recipe fields, or None for a formula outside its scope.

    Raises:
        ValueError: Material and quantity arrays have different lengths.
    """
    materials = [(item, count) for item, count in zip(row["m_Stuff"], row["m_StuffCount"], strict=True)
                 if (item, count) != (-1, -1)]
    product = row["m_ProductId"]
    if len(materials) != 1 or not all(map(positive_item_integer, (*materials[0], product))):
        return None
    material, quantity = materials[0]
    if product == material:
        return None
    return {"material": material, "quantity": quantity, "product": product}


def item_combine_profile(formulas, formula_ids):
    """Export a specified sequence of runtime-supported Global recipes.

    Args:
        formulas: Decoded Global CompoundFormula rows keyed by numeric ID.
        formula_ids: The required formula IDs in output order.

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
        if (recipe := _single_material(row)) is None:
            raise ValueError(f"CompoundFormula {formula_id} requires one valid material and a different product")
        profile[str(formula_id)] = recipe
    return profile


def combine_chains(formulas, base_items):
    """Export candidate recipes obtainable from explicitly selected base items.

    Keep alternative recipes so the acquisition audit can check quantities,
    repeatability and backpack space. A visited item need only be expanded
    once, even when craft paths return to the same material.

    Args:
        formulas: Decoded Global CompoundFormula rows keyed by numeric ID.
        base_items: IDs to use as starting materials in the dependency graph.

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
        if (recipe := _single_material(row)) is not None:
            by_material[recipe["material"]][key] = recipe
    selected = {}
    visited = set()
    while pending:
        item = pending.pop()
        if item in visited:
            continue
        visited.add(item)
        options = by_material.get(item, {})
        selected.update(options)
        pending.extend(recipe["product"] for recipe in options.values())
    return {str(key): selected[key] for key in sorted(selected)}


def main():
    """Read the selected recipes from a local APK and write a server profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--dump", type=Path, required=True, help="Matching IL2CPP dump.cs")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--formula", type=int, action="append", help="CompoundFormula ID to import")
    selection.add_argument("--base-item", type=int, action="append", help="Base item whose Combine recipes to import")
    parser.add_argument("--output", type=Path, required=True, help="Destination recipe JSON")
    args = parser.parse_args()

    import UnityPy
    from probe_resources import BUNDLE_PATH

    try:
        with ZipFile(args.apk) as archive:
            tables = UnityPy.load(archive.read(BUNDLE_PATH))
        schema = args.dump.read_text(encoding="utf-8-sig")
        formulas, _ = read_table(tables, schema, "CompoundFormula", "JD")
        profile = (item_combine_profile(formulas, args.formula) if args.formula is not None
                   else combine_chains(formulas, args.base_item))
        args.output.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
