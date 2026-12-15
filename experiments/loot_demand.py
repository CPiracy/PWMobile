"""Group demanded items without an acquisition path in an audit report."""

import argparse
import csv
from contextlib import nullcontext
from collections import defaultdict
import json
from pathlib import Path


def forge_materials(stream):
    """Yield material references for ordinary and enhanced forge operations."""
    slots = [("Forge", f"StuffId{i}", f"StuffCount{i}") for i in range(1, 5)]
    slots.append(("Enhance", "EnhanceStuffId", "EnhanceStuffCount"))
    records = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
    fields = records.fieldnames or ()
    required = {"Id", "ShowItemId"} | {key for _, item, count in slots for key in (item, count)}
    if len(set(fields)) != len(fields) or not required.issubset(fields):
        raise ValueError("Invalid forge columns")
    seen = set()
    for row in records:
        key = row["Id"]
        if key == "INT" or key.startswith("#"):
            continue
        if not key.isdecimal() or int(key) <= 0 or int(key) in seen:
            raise ValueError(f"Invalid or duplicate forge recipe {key}")
        seen.add(int(key))
        preview = row["ShowItemId"]
        if not preview or not preview.isdecimal() or int(preview) <= 0:
            raise ValueError(f"Invalid preview for forge recipe {key}")
        materials = []
        for mode, field, quantity in slots:
            item, count = row[field], row[quantity]
            if item == count == "-1":
                continue
            if not all(v and v.isdecimal() and int(v) > 0 for v in (item, count)):
                raise ValueError(f"Invalid {field} or {quantity} for forge recipe {key}")
            materials.append((int(item), mode))
        yield int(key), int(preview), materials
    if not seen:
        raise ValueError("Empty forge table")


def group_demand(rows, manifest, combine, craft=None, *, forge=()):
    """Group unresolved prerequisites and materials by the recipes that require them.

    Demand means a configured consumer references the item. It does not imply
    that the consumer itself is reachable. Keep the audit reason for review.
    """
    def item_id(value):
        if type(value) is not int or value <= 0:
            raise ValueError(f"Invalid item ID {value!r}")
        return value

    indexed = {item_id(row["item_id"]): row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("Duplicate item IDs in audit report")
    demand = defaultdict(set)
    for source in manifest.get("sources", []):
        for item in source.get("requires", []):
            demand[item_id(item)].add(source["name"])
    for key, recipe in combine.items():
        demand[item_id(recipe["material"])].add(f"Combine {key}")
    if craft:
        recipe = craft["recipe"]
        demand[item_id(recipe["material_id"])].add(f"Craft {recipe['item_id']}")
    previews = defaultdict(list)
    forge_inputs = set()
    for recipe_id, preview, materials in forge:
        for item, mode in materials:
            demand[item_id(item)].add(f"{mode} {recipe_id}")
            forge_inputs.add(item)
        if materials and (preview, "Forge") not in materials:
            previews[preview].append(recipe_id)
    if unknown := demand.keys() - indexed.keys():
        raise ValueError(f"Unknown demanded items: {sorted(unknown)}")

    groups = defaultdict(list)
    for item in sorted(demand):
        row = indexed[item]
        status, reason = row["status"], row["reason"]
        if status == "reachable":
            continue
        if status == "excluded":
            category = "excluded"
        elif status == "unreviewed":
            category = "unreviewed"
        elif status != "missing":
            raise ValueError(f"Unknown audit status {status}")
        elif "incompatible mission paths" in reason:
            category = "incompatible"
        elif "unreachable prerequisites" in reason:
            category = "prerequisite"
        elif "non-positive weight" in reason:
            category = "zero_weight"
        elif "source unavailable" in reason:
            category = "unavailable"
        else:
            category = "no_source"
        entry = row | {"demand": sorted(demand[item])}
        if item in forge_inputs:
            entry["forge_previews"] = sorted(previews[item])
        groups[category].append(entry)
    return dict(sorted(groups.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="audit_loot JSON report")
    parser.add_argument("--manifest", type=Path, help="Audit manifest with named sources and requires")
    parser.add_argument("--item-combine", type=Path, help="Item Combine recipe profile")
    parser.add_argument("--craft", type=Path, help="Craft profile with a material and product")
    parser.add_argument("--forge", type=Path,
                        help="CraftsmanForgeFormula table with ordinary and enhancement materials")
    args = parser.parse_args()
    if not any((args.manifest, args.item_combine, args.craft, args.forge)):
        parser.error("Provide --manifest, --item-combine, --craft or --forge")

    def read(path, default):
        return json.loads(path.read_text(encoding="utf-8-sig")) if path else default

    try:
        with args.forge.open(encoding="utf-8-sig", newline="") if args.forge else nullcontext() as table:
            groups = group_demand(read(args.report, []), read(args.manifest, {}),
                                  read(args.item_combine, {}), read(args.craft, None),
                                  forge=forge_materials(table) if table else ())
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(groups, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
