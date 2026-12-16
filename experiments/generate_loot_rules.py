"""Generate estimated shared loot profiles using local level and boss annotations."""

import argparse
import csv
import json
from pathlib import Path

from pwm.game.global_combat import VictoryDropPool


def _rows(stream):
    for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["Id"].isdecimal():
            yield row


def build_rules(npcs, items, policy):
    """Group normal pool IDs by the lowest eligible level and target type."""
    levels = {int(row["Id"]): int(row["MinLevelRequire"]) for row in _rows(items)}
    referenced = {item for pair in policy["supplies"] for item in pair}
    referenced.update(entry["item_id"] for entry in policy["bonuses"])
    if unknown := referenced - levels.keys():
        raise ValueError(f"Unknown loot items {sorted(unknown)}")
    supplies = sorted((max(levels[i] for i in pair), pair) for pair in policy["supplies"])
    pools = {}
    for row in _rows(npcs):
        pool = int(row["DropItemNormalId"])
        if pool <= 0:
            continue
        if row["IsBoss"] not in ("0", "1"):
            raise ValueError(f"Invalid boss marker for {pool}")
        boss = row["IsBoss"] == "1"
        level, kind = int(row["Level"]), int(row["NpcType"])
        old_level, old_kind, old_boss = pools.get(pool, (level, kind, boss))
        if old_boss != boss:
            raise ValueError(f"Mixed boss eligibility for pool {pool}")
        pools[pool] = min(old_level, level), min(old_kind, kind), boss

    groups = {}
    for pool, (level, kind, boss) in sorted(pools.items()):
        tier = next((pair for minimum, pair in reversed(supplies) if minimum <= level), None)
        if not tier:
            raise ValueError(f"Missing supplies for pool {pool} at level {level}")
        entries = [{"item_id": item, "quantity": 1, "weight": 40} for item in tier]
        for entry in policy["bonuses"]:
            item = entry["item_id"]
            if levels[item] <= level and (boss or not entry["boss_only"]):
                entries.append({"item_id": item, "quantity": 1, "weight": entry["weight"],
                                "first_roll_only": True})
        definition = policy["profiles"]["boss" if boss else str(kind)] | {"entries": entries}
        VictoryDropPool.parse(definition)
        key = json.dumps(definition, sort_keys=True)
        groups.setdefault(key, {"ids": [], "pool": definition})["ids"].append(pool)
    return {"groups": list(groups.values())}


def render(rules):
    """Return stable JSON with each shared definition on one line."""
    groups = ",\n".join("    " + json.dumps(group, sort_keys=True) for group in rules["groups"])
    return '{\n  "groups": [\n' + groups + '\n  ]\n}\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tables", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with ((args.tables / "NpcAttr_JD.txt").open(encoding="utf-8-sig", newline="") as npcs,
          (args.tables / "CommonItem_JD.txt").open(encoding="utf-8-sig", newline="") as items):
        rules = build_rules(npcs, items, json.loads(args.policy.read_text(encoding="utf-8")))
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        output.write(render(rules))


if __name__ == "__main__":
    main()
