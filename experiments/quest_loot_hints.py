"""Report quest item leads without adding them to the reachability graph."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import re
from zipfile import ZipFile


def hints(base, text, loot, names, notes):
    """Match localized objectives to quest items and cross-check target NPCs.

    Args:
        base: Missions indexed by ID.
        text: Localized mission dictionary indexed by ID.
        loot: Loot objectives indexed by logic ID.
        names: Case-folded quest item names mapped to all matching IDs.
        notes: Nonempty item annotations mapped to candidate IDs.

    Yields:
        One diagnostic record per loot objective, including unresolved matches.
    """
    for quest, mission in sorted(base.items()):
        if mission["LogicType"] != "6":
            continue
        row = text.get(quest, {})
        for slot in range(3):
            key = int(mission[f"LogicID{slot}"])
            if key < 0:
                continue
            npc = loot.get(key, {}).get("m_NpcDateID")
            target = int(row.get(f"TarNpcDataID{slot}") or -1)
            match = "unknown" if not npc or target <= 0 else "match" if npc == target else "conflict"
            progress = re.search(r"/\s*(\d+)\s*$", row.get(f"ProgressText{slot}", ""))
            objective = row.get(f"TraceText{slot}", "").strip().casefold()
            candidates = names.get(objective, [])
            evidence = "objective"
            if not candidates:
                description = objective + " " + row.get("MainUIDec", "").casefold()
                candidates = [item for name, ids in names.items()
                              if len(name) > 3 and re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", description)
                              for item in ids]
                evidence = "mention" if candidates else "none"
            yield {"quest": quest, "objective": slot, "npc": npc, "target": match,
                   "note_candidates": sorted(notes.get(mission.get("Desc"), [])),
                   "count": int(progress[1]) if progress else None,
                   "candidates": sorted(candidates), "evidence": evidence}


def main():
    """Print a local JSON report for the JD quest and item tables."""
    import UnityPy
    from inspect_dungeon_catalog import read_table
    from probe_resources import BUNDLE_PATH, cache_table

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("schema", type=Path)
    parser.add_argument("tables", type=Path)
    args = parser.parse_args()
    with ZipFile(args.apk) as archive:
        data = UnityPy.load(archive.read(BUNDLE_PATH))
    loot = read_table(data, args.schema.read_text(encoding="utf-8-sig"), "MisLootItem", "JD")[0]
    base = cache_table(args.tables / "MisBase_JD.txt")[0]
    text = cache_table(args.tables / "MisDictionary_JD.txt")[0]
    names = defaultdict(list)
    notes = defaultdict(list)
    with (args.tables / "CommonItem_JD.txt").open(encoding="utf-8-sig", newline="") as stream:
        for item in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            if item["ClassID"] == "6" and item["Name"].strip() and item["Id"].isdigit():
                names[item["Name"].strip().casefold()].append(int(item["Id"]))
                if item["Desc"]:
                    notes[item["Desc"]].append(int(item["Id"]))
    print(json.dumps(list(hints(base, text, loot, names, notes)), indent=2))


if __name__ == "__main__":
    main()
