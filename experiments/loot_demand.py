"""Group demanded items without an acquisition path in an audit report."""

import argparse
from collections import defaultdict
import json
from pathlib import Path


def group_demand(rows, manifest, combine, craft=None):
    """Group unresolved items referenced as prerequisites or Combine materials.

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
        groups[category].append(row | {"demand": sorted(demand[item])})
    return dict(sorted(groups.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="audit_loot JSON report")
    parser.add_argument("--manifest", type=Path, help="Audit manifest with named sources and requires")
    parser.add_argument("--item-combine", type=Path, help="Item Combine recipe profile")
    parser.add_argument("--craft", type=Path, help="Craft profile with a material and product")
    args = parser.parse_args()
    if not args.manifest and not args.item_combine and not args.craft:
        parser.error("Provide --manifest, --item-combine or --craft")

    def read(path, default):
        return json.loads(path.read_text(encoding="utf-8-sig")) if path else default

    try:
        groups = group_demand(read(args.report, []), read(args.manifest, {}),
                              read(args.item_combine, {}), read(args.craft, None))
    except (ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(groups, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
