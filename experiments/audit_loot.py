"""Write item acquisition evidence and fail when any explanation is missing."""

import argparse
import json
from pathlib import Path

from global_combat import VictoryDropPool
from loot_reachability import audit


def report(combat, manifest, output):
    """Check declared noncombat routes and rewards of explicitly accessible targets.

    Returns:
        Exit status 1 for any unexplained item, otherwise 0.
    """
    catalog = {int(key): name for key, name in manifest["catalog"].items()}
    if not catalog:
        raise ValueError("An item catalog is required")
    excluded = {int(key): reason for key, reason in manifest.get("excluded", {}).items()}
    active = {tuple(key) for key in manifest["available_targets"]}
    sources = list(manifest.get("sources", []))
    for target in combat["targets"]:
        key = target["scene_class"], target["server_id"]
        name = f"Target {key[0]}/{key[1]}"
        pool = target.get("victory_drop_pool")
        if "victory_drop_pool_id" in target:
            pool_id = str(target["victory_drop_pool_id"])
            name += f" pool {pool_id}"
            pool = combat["victory_drop_pools"][pool_id]
        if pool is not None:
            rewards = [item.item_id for _, item in VictoryDropPool.parse(pool).entries]
        elif "victory_drop" in target:
            rewards = [target["victory_drop"]["item_id"]]
        else:
            continue
        sources.extend({"item_id": item, "name": name, "available": key in active} for item in rewards)
    referenced = set(excluded)
    for source in sources:
        referenced.add(source["item_id"])
        referenced.update(source.get("requires", []))
    if unknown := referenced - catalog.keys():
        raise ValueError(f"Unknown item IDs {sorted(unknown)}")
    rows = audit(catalog, sources, excluded)
    output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return int(any(row["status"] == "missing" for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("combat", "manifest", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() in (args.manifest.resolve(), args.combat.resolve()):
        parser.error("Choose a separate report path")
    return report(json.loads(args.combat.read_text(encoding="utf-8")),
                  json.loads(args.manifest.read_text(encoding="utf-8")), args.output)


if __name__ == "__main__":
    raise SystemExit(main())
