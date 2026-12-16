#!/usr/bin/env python3
"""Build AirBus boarding points from Global APK and saved JD tables."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from pwm.game.global_item_data import read_selected_rows, require_rows
from pwm.game.global_missions import ACCEPTED, COMPLETED
from inspect_dungeon_catalog import read_table


STATIC_FIELDS = ("ForbidSceneType0", "ForbidSceneType1", "ForbidSceneType2", "QiYuTargetID",
                 "MinCreateDate", "MaxCreateDate", "FellowDistance", "FlyDataID")
CLIENT_NPC_FIELDS = ("DataID", "SceneID", "PosX", "PosY", "PosZ", "CreateMisId", "CreateMisState",
                     "RemoveMisId", "RemoveMisState", "CreatType", "FlyStat", *STATIC_FIELDS)


def mission_gate(npc, prefix, expected_state):
    mission_id = int(npc[f"{prefix}MisId"])
    if mission_id <= 0:
        return None
    field = f"{prefix}MisState"
    if int(npc[field]) != expected_state:
        raise ValueError(f"Unsupported ClientNpc {field}")
    return mission_id


def build_profiles(lines, table_dir, selections):
    npc_ids = {str(npc_id) for _, npc_id in selections}
    npcs = read_selected_rows(table_dir, "ClientNpc", CLIENT_NPC_FIELDS, npc_ids)
    require_rows("ClientNpc", npcs, npc_ids)
    attr_ids = {npc["DataID"] for npc in npcs.values()}
    attributes = read_selected_rows(table_dir, "NpcAttr", ("DialogRadius",), attr_ids)
    require_rows("NpcAttr", attributes, attr_ids)
    points = []
    for line_id, npc_id in selections:
        line = lines.get(line_id)
        if line is None:
            raise ValueError(f"AirLine[{line_id}] is missing")
        unlock = [mission for mission in line["m_UnlockMisID"] if mission > 0]
        if not unlock:
            raise ValueError(f"AirLine[{line_id}] has no supported unlock missions")
        npc = npcs[str(npc_id)]
        if npc["CreatType"] != "0" or npc["FlyStat"] != "0" or any(int(npc[field]) >= 0 for field in STATIC_FIELDS):
            raise ValueError(f"ClientNpc[{npc_id}] has unsupported boarding conditions")
        points.append({
            "line_id": line_id,
            "scene_class": int(npc["SceneID"]),
            "position": [float(npc[field]) for field in ("PosX", "PosY", "PosZ")],
            "radius": float(attributes[npc["DataID"]]["DialogRadius"]),
            "create_mission": mission_gate(npc, "Create", ACCEPTED),
            "remove_mission": mission_gate(npc, "Remove", COMPLETED),
            "unlock_missions": unlock,
        })
    return points


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--schema", type=Path, required=True, help="Local dump.cs for this APK")
    parser.add_argument("--tables", type=Path, required=True, help="Saved ResData/EN/Table directory")
    parser.add_argument("--boarding", nargs=2, type=int, action="append", required=True,
                        metavar=("LINE_ID", "CLIENT_NPC_ID"), help="Line and NPC linked by a verified client action")
    args = parser.parse_args()

    import UnityPy

    from probe_resources import BUNDLE_PATH

    with ZipFile(args.apk) as apk:
        source = UnityPy.load(apk.read(BUNDLE_PATH))
    lines, _ = read_table(source, args.schema.read_text(encoding="utf-8-sig"), "AirLine", "JD")
    print(json.dumps(build_profiles(lines, args.tables, args.boarding), indent=2))


if __name__ == "__main__":
    main()
