#!/usr/bin/env python3
"""Export selected single-material Combine recipes from a local Global APK."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from pwm.game.global_inventory import positive_item_integer
from inspect_dungeon_catalog import read_table


def item_combine_profile(formulas, formula_ids):
    profile = {}
    for formula_id in formula_ids:
        row = formulas.get(formula_id)
        if row is None:
            raise ValueError(f"Unknown CompoundFormula ID {formula_id}")
        materials = [(item, count) for item, count in zip(row["m_Stuff"], row["m_StuffCount"], strict=True)
                     if (item, count) != (-1, -1)]
        product = row["m_ProductId"]
        if (len(materials) != 1 or not all(map(positive_item_integer, (*materials[0], product)))
                or product == materials[0][0]):
            raise ValueError(f"CompoundFormula {formula_id} requires one valid material and a different product")
        material, quantity = materials[0]
        profile[str(formula_id)] = {"material": material, "quantity": quantity, "product": product}
    return profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--dump", type=Path, required=True, help="Matching IL2CPP dump.cs")
    parser.add_argument("--formula", type=int, required=True, action="append", help="CompoundFormula ID to import")
    parser.add_argument("--output", type=Path, required=True, help="Destination recipe JSON")
    args = parser.parse_args()

    import UnityPy

    from probe_resources import BUNDLE_PATH

    try:
        with ZipFile(args.apk) as archive:
            tables = UnityPy.load(archive.read(BUNDLE_PATH))
        schema = args.dump.read_text(encoding="utf-8-sig")
        formulas, _ = read_table(tables, schema, "CompoundFormula", "JD")
        profile = item_combine_profile(formulas, args.formula)
        args.output.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
