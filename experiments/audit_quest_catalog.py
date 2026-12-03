#!/usr/bin/env python3
"""Audit quest references in the APK tables and saved localized overlays."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import zipfile

import UnityPy

from probe_resources import cache_table, decoded_table, object_header, schema_fields


PLACEMENT_FIELDS = ("AceptNpcDataID", "AceptNpcSceneID", "ComitNpcDataID", "ComitNpcSceneID",
                    "TarNpcDataID", "TarNpcSceneID")
MISSION_FIELDS = ("MisType", "LimitID", "BonusID", "EventTriggerID", "ScriptID", "IsClientMis", "LogicType")
OBSERVED_CLIENT_EVENTS = {1, 2, 3, 4, 5, 6, 7, 9, 12, 13}


def numeric(value):
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and re.fullmatch(r"-?\d+", value) else 0


def positive(values):
    return {parsed for value in values if (parsed := numeric(value)) > 0}


def base_rows(archive, schema, variant, cn_layout):
    """Decode MisBase, accounting for the additional CN TravellerId field."""
    if not cn_layout:
        return decoded_table(archive, schema, "MisBase", variant)[0]
    reader, ids, metadata = object_header(archive, "MisBase", variant)
    fields = schema_fields(schema, "MisBase")
    if ([kind for kind, _ in fields[:15]] != ["int"] * 15
            or any(kind != "int[]" for kind, _ in fields[15:])):
        raise ValueError("CN layout expects the observed Global field order")
    result = {}
    for row_id in ids:
        row = {name: reader.read_int() for _, name in fields[:15]}
        if row["m_Id"] != row_id:
            raise ValueError("CN MisBase entry disagrees with its ID index")
        reader.read_int()
        row.update({name: reader.read_int_array() for _, name in fields[15:]})
        result[row_id] = row
    if len(result) != len(ids) or reader.Position != metadata["bytes"]:
        raise ValueError("CN MisBase is not fully decoded")
    return result


def dictionary_placements(archive, schema, variant):
    reader, ids, metadata = object_header(archive, "MisDictionary", variant)
    fields = schema_fields(schema, "MisDictionary")
    readers = {"sbyte": reader.read_byte, "short": reader.read_short, "int": reader.read_int,
               "float": reader.read_float, "string": reader.read_aligned_string}
    rows = {}
    for row_id in ids:
        row = {}
        for kind, name in fields:
            base_kind = kind.removesuffix("[]")
            read = readers[base_kind]
            if kind.endswith("[]"):
                length = reader.read_int()
                if not 0 <= length <= metadata["bytes"] - reader.Position:
                    raise ValueError("Invalid count in MisDictionary")
                value = [read() for _ in range(length)]
            else:
                value = read()
            if base_kind in ("sbyte", "short"):
                reader.align_stream()
            if name == "m_Id" and value != row_id:
                raise ValueError("MisDictionary ID disagrees with the entry index")
            if (field := name.removeprefix("m_")) in PLACEMENT_FIELDS:
                row[field] = value
        rows[row_id] = row
    if len(rows) != len(ids) or reader.Position != metadata["bytes"]:
        raise ValueError("MisDictionary is not fully decoded")
    return rows


def normalize_base(row):
    fields = {name.removeprefix("m_"): value for name, value in row.items()}
    next_values = []
    for name, value in fields.items():
        if re.fullmatch(r"Next(?:[A-Za-z]*)MisID\d*", name):
            next_values.extend(value if isinstance(value, (tuple, list)) else (value,))
    return {**{field: numeric(fields.get(field)) for field in MISSION_FIELDS},
            "next": positive(next_values)}


def normalize_placements(row):
    result = {}
    for field in PLACEMENT_FIELDS:
        if field in row:
            result[field] = numeric(row[field])
        else:
            result[field] = tuple(numeric(value) for name, value in row.items()
                                  if name.startswith(field) and name.removeprefix(field).isdigit())
    return result


def snapshot(archive, schema, variant, cn_layout, overlay=None):
    def ids(name):
        return set(object_header(archive, name, variant)[1])

    mission_rows = base_rows(archive, schema, variant, cn_layout)
    npc_ids, scene_ids = ids("NpcAttr"), ids("SceneClass")
    read_tables = ("MisLimit", "MisEventTrigger", "MisBehavior")
    table_rows = {name: decoded_table(archive, schema, name, variant)[0] for name in read_tables}
    limit_rows, triggers, behaviors = (table_rows[name] for name in read_tables)
    placements = dictionary_placements(archive, schema, variant)
    if overlay:
        def overlay_rows(name):
            path = overlay / f"{name}_{variant}.txt"
            return cache_table(path)[0] if path.is_file() else None

        localized = overlay_rows("MisBase")
        if localized is not None:
            mission_rows = localized
        localized = overlay_rows("MisDictionary")
        if localized is not None:
            placements = {row_id: normalize_placements(row) for row_id, row in localized.items()}
        localized = overlay_rows("NpcAttr")
        if localized is not None:
            npc_ids = set(localized)
        localized = overlay_rows("SceneClass")
        if localized is not None:
            scene_ids = set(localized)

    result = {"missions": {row_id: normalize_base(row) for row_id, row in mission_rows.items()},
              "published_script_id_field": any("ScriptID" in row for row in mission_rows.values()),
              "dictionary": placements,
              "limits": limit_rows, "bonuses": ids("MisBonus"), "triggers": triggers,
              "behaviors": behaviors, "cutscene": ids("Cutscene"), "story": ids("StoryPlay"),
              "npc": npc_ids, "scene": scene_ids}
    return result


def reachable(starts, neighbours):
    seen = set(starts)
    remaining = list(seen)
    while remaining:
        unseen = neighbours[remaining.pop()] - seen
        seen.update(unseen)
        remaining.extend(unseen)
    return seen


def describe_next_graph(selected, existing, links):
    incoming = {mission: set() for mission in selected}
    outgoing = {mission: set() for mission in selected}
    outside = missing = 0
    for source, target in links:
        if target in selected:
            outgoing[source].add(target)
            incoming[target].add(source)
        elif target in existing:
            outside += 1
        else:
            missing += 1

    roots = {mission for mission, predecessors in incoming.items() if not predecessors}
    connected = {mission: incoming[mission] | outgoing[mission] for mission in selected}
    uncounted = set(selected)
    components = largest = 0
    while uncounted:
        group = reachable([next(iter(uncounted))], connected)
        uncounted.difference_update(group)
        components += 1
        largest = max(largest, len(group))
    return {
        "internal_links": sum(map(len, outgoing.values())),
        "existing_targets_outside_scope": outside,
        "missing_targets": missing,
        "branches": sum(len(values) > 1 for values in outgoing.values()),
        "merges": sum(len(values) > 1 for values in incoming.values()),
        "without_incoming": len(roots),
        "without_outgoing": sum(not values for values in outgoing.values()),
        "weak_components": components,
        "largest_component": largest,
        "not_reached_from_roots": len(selected) - len(reachable(roots, outgoing)),
    }


def audit(tables, main_only):
    missions = tables["missions"]
    edges = defaultdict(set)
    types = defaultdict(set)
    scripts = set()
    missing_trigger_ids = set()
    missing_trigger_by_client_flag = Counter()
    missing_trigger_by_logic_type = Counter()
    missing_trigger_with_script = []
    client_slots = Counter()
    outside_client_dispatch = Counter()
    unresolved_client_slots = []
    selected = set()
    for mission, row in missions.items():
        if main_only and row["MisType"] != 2:
            continue
        selected.add(mission)
        edges["dictionary"].add((mission, mission))
        if row["ScriptID"] > 0:
            scripts.add((mission, row["ScriptID"]))
        for field, target in (("LimitID", "limits"), ("BonusID", "bonuses"), ("EventTriggerID", "triggers")):
            if row[field] > 0:
                edges[target].add((mission, row[field]))
        edges["next"].update((mission, value) for value in row["next"])
        for name, values in tables["limits"].get(row["LimitID"], {}).items():
            if name.startswith("m_PreMisID"):
                refs = {(mission, value) for value in positive(values)}
                edges["prerequisite"].update(refs)
                edges[f"prerequisite_{name.removeprefix('m_PreMisID').lower()}"].update(refs)
        trigger = tables["triggers"].get(row["EventTriggerID"], {})
        if row["EventTriggerID"] > 0 and not trigger:
            missing_trigger_ids.add(row["EventTriggerID"])
            missing_trigger_by_client_flag[row["IsClientMis"]] += 1
            missing_trigger_by_logic_type[row["LogicType"]] += 1
            if row["ScriptID"] > 0:
                missing_trigger_with_script.append((mission, row["EventTriggerID"], row["ScriptID"]))
        for event, behavior in zip(trigger.get("m_EventType", ()), trigger.get("m_BehaviorID", ())):
            if event not in OBSERVED_CLIENT_EVENTS or behavior <= 0:
                continue
            record = tables["behaviors"].get(behavior)
            if record is None:
                unresolved_client_slots.append((mission, event, behavior, "behavior", behavior))
                continue
            kind = record["m_Type"]
            if not 1 <= kind <= 12:
                outside_client_dispatch[kind] += 1
                continue
            client_slots[kind] += 1
            if kind in (1, 2):
                family = "cutscene" if kind == 1 else "story"
                target = next(iter(record["m_Param"]), None)
                if target not in tables[family]:
                    unresolved_client_slots.append((mission, event, behavior, family, target))
        for behavior in positive(trigger.get("m_BehaviorID", ())):
            edges["behaviors"].add((mission, behavior))
            record = tables["behaviors"].get(behavior)
            if record and record["m_Param"]:
                kind = record["m_Type"]
                value = record["m_Param"][0]
                types[kind].add((mission, behavior, value))
                if kind in (1, 2) and value > 0:
                    edges[{1: "cutscene", 2: "story"}[kind]].add((mission, value))
        location = tables["dictionary"].get(mission, {})
        for field, value in location.items():
            category = "scene" if field.endswith("SceneID") else "npc"
            values = value if isinstance(value, (list, tuple)) else (value,)
            edges[category].update((mission, item) for item in positive(values))
    result = {}
    for kind, links in sorted(edges.items()):
        ids = missions if kind == "next" or kind.startswith("prerequisite") else tables[kind]
        missing = sorted((source, target) for source, target in links if target not in ids)
        result[kind] = {"references": len(links), "missing": len(missing),
                        "missing_missions": len({source for source, _ in missing}), "examples": missing[:12]}
    canonical = [sorted((name, sorted(links)) for name, links in edges.items()),
                 sorted((kind, sorted(values)) for kind, values in types.items()), sorted(scripts)]
    digest = hashlib.sha256(json.dumps(canonical, separators=(",", ":")).encode()).hexdigest()
    return {"missions": len(selected), "reference_sha256": digest,
            "next_graph": describe_next_graph(selected, missions, edges.get("next", ())),
            "positive_script_ids_in_overlay": len(scripts), "links": result,
            "published_script_id_field": tables["published_script_id_field"],
            "client_event_audit": {
                "missing_trigger_targets": len(missing_trigger_ids),
                "missing_trigger_quests_by_is_client_mis": dict(sorted(missing_trigger_by_client_flag.items())),
                "missing_trigger_quests_by_logic_type": dict(sorted(missing_trigger_by_logic_type.items())),
                "missing_trigger_with_published_script_id": sorted(missing_trigger_with_script)
                if tables["published_script_id_field"] else None,
                "slots_by_client_behavior_type_on_observed_event_codes": dict(sorted(client_slots.items())),
                "slots_outside_client_dispatch_on_observed_event_codes": dict(sorted(outside_client_dispatch.items())),
                "unresolved_slots_on_observed_event_codes": sorted(unresolved_client_slots),
            },
            "quest_behaviors": {kind: len(values) for kind, values in sorted(types.items())},
            "instance_entry_examples": sorted(types[100])[:12]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("schema", type=Path, help="IL2CPP dump with table fields for this edition")
    parser.add_argument("--cn-layout", action="store_true", help="read the additional CN 1.818.0 TravellerId field")
    parser.add_argument("--overlay", type=Path, action="append", default=[], help="directory of verified Update TSV files")
    args = parser.parse_args()
    schema = args.schema.read_text(encoding="utf-8-sig")
    with zipfile.ZipFile(args.apk) as apk:
        archive = UnityPy.load(apk.read("assets/ResData/common/table.data"))
    cases = [("APK JD", "JD", None), ("APK HJ", "HJ", None)]
    cases.extend((str(path), "JD", path) for path in args.overlay)
    result = {}
    for name, variant, overlay in cases:
        tables = snapshot(archive, schema, variant, args.cn_layout, overlay)
        result[name] = {"all": audit(tables, False), "main": audit(tables, True)}
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
