#!/usr/bin/env python3
"""Count direct client NPCs and source-scene positions for each dungeon."""

import argparse
from collections import Counter
import json
from pathlib import Path
from zipfile import ZipFile

import UnityPy

from inspect_dungeon_catalog import read_table


TABLES = ("CopyScene", "SceneClass", "ClientNpc", "SceneNpc")


def build_catalog(tables):
    """Join the two independent placement tables without exporting coordinates."""
    catalog = {copy_id: [] for copy_id in tables["CopyScene"]}
    client_npcs = Counter(row["m_SceneID"] for row in tables["ClientNpc"].values()
                          if row["m_SceneID"] > 0)
    scripted_npcs = Counter(row["m_SceneID"] for row in tables["ClientNpc"].values()
                            if row["m_SceneID"] > 0 and row["m_CreateMisId"] > 0)
    positions = Counter(row["m_SceneID"] for row in tables["SceneNpc"].values()
                        if row["m_SceneID"] > 0)
    for scene_id, scene in sorted(tables["SceneClass"].items()):
        copy_id = scene["m_CopySceneID"]
        if copy_id <= 0:
            continue
        if copy_id not in catalog:
            raise ValueError(f"scene {scene_id} references unknown CopyScene {copy_id}")
        source_id = scene["m_SourceSceneClass"]
        catalog[copy_id].append({
            "class": scene_id, "type": scene["m_Type"], "source": source_id,
            "source_scene_defined": source_id in tables["SceneClass"],
            "direct_client_npc_rows": client_npcs[scene_id],
            "client_npc_rows_with_create_quest": scripted_npcs[scene_id],
            "direct_scene_npc_rows": positions[scene_id],
            "source_scene_npc_rows": positions[source_id],
        })
    return catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="original Android APK")
    parser.add_argument("--schema", type=Path, required=True, help="IL2CPP dump.cs with table fields")
    args = parser.parse_args()
    schema = args.schema.read_text(encoding="utf-8-sig")
    with ZipFile(args.apk) as apk:
        archive = UnityPy.load(apk.read("assets/ResData/common/table.data"))
    report = {}
    for variant in ("JD", "HJ"):
        tables = {name: read_table(archive, schema, name, variant)[0] for name in TABLES}
        report[variant] = build_catalog(tables)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
