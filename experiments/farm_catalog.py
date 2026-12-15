"""Compare local recipe and quest requirements with authored reward lists."""

import argparse
import csv
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

from farm_cost import batch_cost, distribution, effort
from global_combat import VictoryDropPool
from prepare_loot import shared_pools


def compound_costs(recipes, drops):
    """Expand deterministic single-material chains until no cheaper path remains.

    Args:
        recipes: Compound formulas with material IDs and their quantities.
        drops: Item IDs available directly from the estimated lists.

    Returns:
        Mapping from (output, base material) to (minimum base cost, formula ID)
        under the scenario of one successful output per operation.
    """
    costs = {item: {item: (1, None)} for item in drops}
    changed = True
    while changed:
        changed = False
        for key, row in recipes.items():
            inputs = [(item, amount) for item, amount in zip(row["m_Stuff"], row["m_StuffCount"], strict=True)
                      if item > 0]
            if len(inputs) != 1 or inputs[0][1] <= 0:
                continue
            item, amount = inputs[0]
            for base, (cost, _) in costs.get(item, {}).items():
                output = costs.setdefault(row["m_ProductId"], {})
                if base not in output or output[base][0] > amount * cost:
                    output[base] = (amount * cost, key)
                    changed = True
    return {(item, base): record for item, paths in costs.items() for base, record in paths.items() if record[1]}


def catalog_rows(table, missions, text, rules, gather_yield):
    """Produce numerical scenarios without treating client hints as server support."""
    gathers = {g["m_Produce"]: g for g in table("Gather").values()}
    for key, recipe in sorted(table("LifeSkillMaking").items()):
        material = recipe["m_MaterialID"]
        gather = gathers.get(material)
        if not gather:
            continue
        quantity = recipe["m_MaterialNum"]
        actions, vigor = batch_cost(quantity, gather_yield, gather["m_CostActiveValue"], recipe["m_CostActiveValue"])
        yield ("craft", key, material, quantity, "", actions, actions, actions, vigor, gather["m_LifeSkillType"])

    loot = table("MisLootItem")
    for key, mission in sorted(missions.items()):
        if mission["LogicType"] != "6":
            continue
        for slot in range(3):
            logic = int(mission[f"LogicID{slot}"])
            if logic < 0:
                continue
            progress = text.get(key, {}).get(f"ProgressText{slot}", "")
            match = re.search(r"/\s*(\d+)\s*$", progress)
            if match:
                count = int(match[1])
                npc = loot.get(logic, {}).get("m_NpcDateID")
                yield ("quest", key, npc, count, "", count, count, count, "", slot)

    pools = {int(key): VictoryDropPool.parse(raw) for key, raw in shared_pools(rules).items()}
    sources = {}
    for key, pool in pools.items():
        for _, drop in pool.entries:
            sources.setdefault(drop.item_id, {}).setdefault(pool, []).append(key)
    paths = compound_costs(table("CompoundFormula"), sources)
    for (product, base), (amount, formula) in sorted(paths.items()):
        for pool, ids in sources[base].items():
            stats = effort(distribution(pool, base), amount)
            if stats:
                mean, median, high = stats
                for key in sorted(set(ids)):
                    yield ("combine", product, base, amount, key, round(mean, 3), median, high, "", formula)


def main():
    """Write scenario costs to stdout for local review alongside farm_cost.py."""
    import UnityPy
    from inspect_dungeon_catalog import read_table
    from probe_resources import BUNDLE_PATH, cache_table

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("schema", type=Path)
    parser.add_argument("tables", type=Path)
    parser.add_argument("--gather-yield", type=int, required=True, help="Assumed material units per gathering action")
    parser.add_argument("--rules", type=Path, default=Path(__file__).resolve().parents[1] / "config/loot/estimated.json")
    args = parser.parse_args()
    with ZipFile(args.apk) as archive:
        data = UnityPy.load(archive.read(BUNDLE_PATH))
    schema = args.schema.read_text(encoding="utf-8-sig")

    def table(name):
        return read_table(data, schema, name, "JD")[0]

    missions = cache_table(args.tables / "MisBase_JD.txt")[0]
    text = cache_table(args.tables / "MisDictionary_JD.txt")[0]
    rules = json.loads(args.rules.read_text(encoding="utf-8"))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("scenario", "id", "material_or_npc", "units", "pool", "mean_actions",
                     "p50", "p90", "vigor", "skill_or_slot_or_formula"))
    writer.writerows(catalog_rows(table, missions, text, rules, args.gather_yield))


if __name__ == "__main__":
    main()
