#!/usr/bin/env python3
"""Measure dungeon closure as Android cache catalogs are added."""

import argparse
from collections import Counter
import json
from pathlib import Path

from inspect_dungeon_catalog import audit_group, incomplete, read_apk, read_indexes


LAYERS = {
    "apk": (),
    "update": ("Update",),
    "sub": ("Update", "SubUpdate"),
    "puffer_common": ("Update", "SubUpdate", "PufUpdate"),
    "puffer": ("Update", "SubUpdate", "PufUpdate"),
}
SCOPES = ("primary", "selected_areas", "all_quality_slots")


def audit_layer(tables, graph, sources, embedded, built_in):
    rows = list(audit_group(tables, graph, sources, embedded, built_in))
    missing = Counter(path for row in rows for scene in row["scenes"] if "normal" in scene
                      for field in ("missing_roots", "missing_dependencies")
                      for path in scene["normal"]["primary"][field])
    counts = {}
    fully_covered = set()
    for scope in SCOPES:
        closed_classes = 0
        covered = set()
        for row in rows:
            scenes = row["scenes"]
            scene_statuses = [("normal" in scene and not incomplete(scene["normal"][scope]))
                              for scene in scenes]
            closed_classes += sum(scene_statuses)
            if scenes and all(scene_statuses):
                covered.add(row["copy_id"])
        counts[scope] = {"closed_classes": closed_classes, "covered_copies": len(covered)}
        if scope == "all_quality_slots":
            fully_covered = covered
    return counts, fully_covered, sorted(missing.items(), key=lambda item: (-item[1], item[0]))[:10]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--dump", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True, help="directory of a single CDN profile")
    args = parser.parse_args()
    embedded, graph, built_in, variants, _ = read_apk(args.apk, args.dump)
    sources, _, _ = read_indexes(args.cache, verify_payload_md5=False)
    report = {}
    for variant, tables in variants.items():
        counts = {}
        previous = set()
        for layer, packages in LAYERS.items():
            available = {}
            for path, records in sources.items():
                retained = [record for record in records if record[0] in packages
                            and (layer != "puffer_common" or record[0] != "PufUpdate"
                                 or path.startswith("common/"))]
                if retained:
                    available[path] = retained
            layer_counts, covered, missing = audit_layer(tables, graph, available, embedded, built_in)
            assert previous <= covered
            counts[layer] = {"scopes": layer_counts, "new_fully_covered_ids": sorted(covered - previous),
                             "most_frequent_missing_primary_paths": missing}
            previous = covered
        report[variant] = counts
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
