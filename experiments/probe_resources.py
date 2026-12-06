import argparse
import collections
import hashlib
import json
import pathlib
import re
import zipfile

import UnityPy
from UnityPy.streams import EndianBinaryReader


BUNDLE_PATH = "assets/ResData/common/table.data"
CHANNELS = {
    "Global": ("Global-AppGallery-C102114333.apk", "Global_com.pwrd.pwm_1.799.0_ASTC_3715",
               "dump-global-current", "ResData/EN/Table"),
    "RU": ("RU-INFIPLAY-pwm-v1.781.3-C1010-20260915114436.apk", "RU_com.pwrd.pwmru_1.781.3_ASTC_3561",
           "dump-ru-current", "ResData/Table"),
}
CACHE_TABLES = ("MisBase", "MisDialog", "MisDictionary", "NpcAttr", "NpcDialog", "SceneClass")
KNOWN_TABLES = ("MisLimit", "MisBonus", "MisKillMonster", "SceneNpc", "SceneMonster",
                "WorldMonster", "WorldMonsterPos", "SceneResource", "MisEventTrigger",
                "GuildCaptureMonsterNpc", "GuildCaptureMonsterPos")
IDENTIFIER_COLUMNS = ("m_Id", "m_SceneID")
SCRIPT_MEMBER = re.compile(r"(?:\.lua(?:c|\.txt|\.bytes)?$|/(?:lua|missionscript|questscript)/)", re.I)
SCENE_MEMBER = re.compile(r"^assets/ResData/(?:sub_ResData/)?scene/", re.I)
SCENE_MANIFEST = "assets/ResData/ResData"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def scene_bundles(apk, cache_path):
    payload = apk.read(SCENE_MANIFEST)
    archive = UnityPy.load(payload)
    manifest = next(obj.read() for obj in archive.objects if obj.type.name == "AssetBundleManifest")
    names = {path.lower() for _, path in manifest.AssetBundleNames}
    scenes = {path for path in names if path.startswith(("scene/single/", "scene/block/"))}
    apk_paths = {path.lower() for path in apk.namelist()}
    cache_paths = [path.relative_to(cache_path).as_posix().lower()
                   for path in (cache_path / "ResData").rglob("*") if path.is_file()]
    present_in_apk = {
        path for path in scenes
        if "assets/resdata/" + path in apk_paths or "assets/resdata/sub_resdata/" + path in apk_paths
    }
    present_in_cache = {
        path for path in scenes if any(cached.endswith("/" + path) for cached in cache_paths)
    }
    scene_resource_23 = ("scene/single/cj_3jie_yy_single.data", "scene/block/cj_3jie_yy_block.data")
    return {
        "sha256": sha256(payload),
        "all": len(names),
        "single": sum(path.startswith("scene/single/") for path in scenes),
        "block": sum(path.startswith("scene/block/") for path in scenes),
        "present_in_apk": len(present_in_apk),
        "present_in_cache": len(present_in_cache),
        "scene_resource_23": {
            path: {"declared": path in scenes, "apk": path in present_in_apk,
                   "cache": path in present_in_cache} for path in scene_resource_23
        },
    }


def positive(text):
    return int(text) if re.fullmatch(r"[1-9]\d*", text) else 0


def cache_table(path):
    payload = path.read_bytes()
    header, *lines = payload.decode("utf-8-sig").splitlines()
    fields = header.split("\t")
    rows = {}
    metadata = []
    for line in lines:
        cells = line.split("\t")
        assert len(cells) == len(fields), path.name
        row = dict(zip(fields, cells, strict=True))
        number = positive(cells[0])
        if number:
            assert number not in rows, path.name
            rows[number] = row
        else:
            metadata.append(row)
    result = {"sha256": sha256(payload), "bytes": len(payload), "fields": fields, "positive_ids": len(rows)}
    return rows, metadata, result


def cache_summary(path):
    manifest = json.loads((path / "manifest/Update.info").read_bytes())
    summary = collections.Counter()
    for entry in (path / "ResData").rglob("*"):
        if not entry.is_file():
            continue
        content = entry.read_bytes()
        record = manifest.get(entry.relative_to(path).as_posix())
        summary["files"] += 1
        summary["bytes"] += len(content)
        if record:
            summary["manifest_keys"] += 1
            if len(content) == record["size"] and hashlib.md5(content).hexdigest() == record["md5"].lower():
                summary["manifest_size_and_md5"] += 1
    return dict(summary, manifest_entries=len(manifest))


def object_header(archive, table, variant="JD"):
    path = f"assets/game/bundle/table/tab_{table.lower()}{variant.lower()}_data.asset"
    obj = archive.container[path].deref()
    data = obj.get_raw_data()
    reader = EndianBinaryReader(data, endian=obj.reader.endian)
    reader.Position = 28
    assert reader.read_aligned_string() == f"Tab_{table}{variant}_Data", table
    ids = reader.read_int_array()
    assert reader.read_int() == len(ids), table
    meta = {"path": path, "path_id": obj.path_id, "bytes": len(data), "sha256": sha256(data), "rows": len(ids)}
    return reader, ids, meta


def schema_fields(schema, table):
    start = schema.index(f"public class Tab_{table} //")
    end = schema.index("\n}", start)
    return re.findall(r"\[SerializeField\]\s+(?:private|public) (\S+) (m_\w+);", schema[start:end])


def decoded_table(archive, schema, table, variant="JD"):
    fields = schema_fields(schema, table)
    reader, ids, meta = object_header(archive, table, variant)
    functions = {"int": reader.read_int, "float": reader.read_float,
                 "string": reader.read_aligned_string, "int[]": reader.read_int_array,
                 "string[]": lambda: [reader.read_aligned_string() for _ in range(reader.read_int())]}
    row_readers = [(name, functions[kind]) for kind, name in fields]
    rows = {index: {name: read() for name, read in row_readers} for index in ids}
    assert len(rows) == len(ids), table
    assert reader.Position == meta["bytes"], table
    field_names = [name for _, name in fields]
    identifier = next(name for name in IDENTIFIER_COLUMNS if name in field_names)
    assert [row[identifier] for row in rows.values()] == list(ids), table
    return rows, dict(meta, fields=field_names, fully_decoded=True)


def placement_summary(tables, cache, bundled_ids):
    positions, monsters = (tables[name] for name in ("WorldMonsterPos", "WorldMonster"))
    npc_locations, objectives = (tables[name] for name in ("SceneNpc", "MisKillMonster"))
    npc_ids = set(cache["NpcAttr"]) if "NpcAttr" in cache else set(bundled_ids["NpcAttr"])
    scene_ids = set(cache["SceneClass"]) if "SceneClass" in cache else set(bundled_ids["SceneClass"])
    output = {"scene_npc_distinct_scenes": len({row["m_SceneID"] for row in npc_locations.values()}),
              "world_monster_exact_id_joins": len(set(positions) & set(monsters)),
              "world_monster_position_scenes": len({row["m_SceneId"] for row in positions.values()})}
    if joins := sorted(set(positions) & set(monsters)):
        first = joins[0]
        npc = monsters[first]["m_NpcDataId"]
        output["world_monster_example"] = {
            "id": first, "npc_data_id": npc, "scene_id": positions[first]["m_SceneId"],
            "npc_exists": npc in npc_ids, "scene_exists": positions[first]["m_SceneId"] in scene_ids,
        }
    if "GuildCaptureMonsterNpc" in tables and "GuildCaptureMonsterPos" in tables:
        guild_npcs, guild_pos = (tables[name] for name in ("GuildCaptureMonsterNpc", "GuildCaptureMonsterPos"))
        guild_join = sorted(set(guild_npcs) & set(guild_pos))
        output["guild_monster_exact_id_joins"] = len(guild_join)
        if guild_join:
            row_id = guild_join[0]
            output["guild_monster_example"] = {
                "id": row_id, "npc_data_id": guild_npcs[row_id]["m_NpcDataId"],
                "scene_id": guild_pos[row_id]["m_DestSceneID"],
            }
    objective_ids = collections.defaultdict(list)
    for index, row in objectives.items():
        objective_ids[row["m_MonsterDataID"]].append(index)
    matching = [(index, row) for index, row in npc_locations.items() if row["m_DataID"] in objective_ids]
    output["scene_npc_rows_with_miskill_target_id"] = len(matching)
    output["scene_npc_distinct_miskill_target_ids"] = len({row["m_DataID"] for _, row in matching})
    with_scene = [(index, row) for index, row in matching
                  if row["m_SceneID"] > 0 and row["m_SceneID"] in scene_ids and row["m_DataID"] in npc_ids]
    output["scene_npc_miskill_rows_with_verified_scene_and_actor"] = len(with_scene)
    if with_scene:
        index, row = with_scene[0]
        output["miskill_target_placement_example"] = {
            "objective_id": objective_ids[row["m_DataID"]][0], "npc_data_id": row["m_DataID"],
            "scene_npc_id": index, "scene_id": row["m_SceneID"],
        }
    return output


def condition_evidence(mid, bonus_id, typed):
    limits = typed["MisLimit"][mid]
    bonus = typed["MisBonus"][bonus_id]
    return {
        "limit_id": mid,
        "positive_condition_fields": [name for name, value in limits.items() if name != "m_Id"
                                      and isinstance(value, int) and value > 0],
        "predecessor_ids": {name: [value for value in values if value > 0] for name, values in limits.items()
                            if name.startswith("m_PreMisID")},
        "bonus_id": bonus_id,
        "positive_reward_fields": [name for name, value in bonus.items() if name != "m_Id"
                                   and isinstance(value, int) and value > 0],
        "reward_array_nonzero_counts": {name: sum(value > 0 for value in values)
                                        for name, values in bonus.items() if isinstance(values, list)},
    }


def mission_summary(cache, headers, typed, bundled_ids):
    base, dictionary = cache["MisBase"], cache["MisDictionary"]
    technical_labels = []
    for record in headers:
        label = record.get("MisType", "")
        for match in re.finditer(r"(?<!\d)(\d{1,2})[\s:：=\-、.()（）]{0,5}(?:主线|主綫)", label):
            technical_labels.append({"value": int(match[1]), "schema_field_sha256": sha256(label.encode("utf-8"))})
    scripted = {mid: positive(row["ScriptID"]) for mid, row in base.items() if positive(row["ScriptID"])}
    example = min(scripted)
    summary = {"dictionary_id_matches": len(set(base) & set(dictionary)),
               "positive_script_ids": len(scripted),
               "script_id_example": {"mission_id": example, "script_id": scripted[example]},
               "main_type_in_table_schema": technical_labels,
               "packaged_ids_match_cache_ids": {name: set(bundled_ids[name]) == set(rows)
                                                for name, rows in cache.items()},
               "packaged_id_delta": {name: {"cache_only": len(set(rows) - set(bundled_ids[name])),
                                            "bundle_only": len(set(bundled_ids[name]) - set(rows))}
                                     for name, rows in cache.items()}}
    if not set(CACHE_TABLES) <= set(cache):
        summary["quest_470_reference_agreement"] = {
            field: (base[470].get(field) if field in base[470] else dictionary[470].get(field))
            for field in ("MisType", "LogicID1", "LimitID", "BonusID", "AceptNpcDataID", "AceptNpcSceneID")
        }
        summary["quest_470_dialog_and_npc_ids_present_in_bundle"] = {
            name: value in bundled_ids[name]
            for name, value in {"MisDialog": 47010, "NpcAttr": 5419, "NpcDialog": 101, "SceneClass": 93}.items()
        }
        summary["quest_7515_reference_agreement"] = {
            field: (base[7515].get(field) if field in base[7515] else dictionary[7515].get(field))
            for field in ("MisType", "LogicID1", "LimitID", "BonusID", "AceptNpcDataID", "AceptNpcSceneID",
                          "ComitNpcDataID", "ComitNpcSceneID", "NextMisID0")
        }
        summary["quest_7515_dialog_and_npc_ids_present_in_bundle"] = {
            name: value in bundled_ids[name]
            for name, value in {"MisDialog": 751510, "NpcAttr": 3446, "NpcDialog": 623, "SceneClass": 38}.items()
        }
        summary["quest_7515_placement_id_present"] = any(
            row["m_SceneID"] == 38 and row["m_DataID"] == 3446 for row in typed["SceneNpc"].values()
        )
        summary["quest_7515_conditions_and_rewards"] = condition_evidence(7515, 7515, typed)
        summary["quest_7516_or_predecessor_7515"] = 7515 in typed["MisLimit"][7516]["m_PreMisIDOr"]
        return summary

    dialogs, npcs, npc_dialogs, scenes = (cache[name] for name in ("MisDialog", "NpcAttr", "NpcDialog", "SceneClass"))
    place_index = collections.defaultdict(list)
    for row_id, row in typed["SceneNpc"].items():
        place_index[(row["m_SceneID"], row["m_DataID"])].append(row_id)
    groups = collections.defaultdict(list)
    for index, row in dialogs.items():
        groups[positive(row["GroupID"])].append((index, row))
    matches = collections.Counter()
    candidates = []
    for mid in sorted(set(base) & set(dictionary)):
        mission, loc = base[mid], dictionary[mid]
        npc, scene = positive(loc["AceptNpcDataID"]), positive(loc["AceptNpcSceneID"])
        if npc not in npcs or scene not in scenes:
            continue
        matches["accept_npc_and_scene"] += 1
        npc_dialog_id = positive(npcs[npc]["DialogID"])
        npc_dialog = npc_dialogs.get(npc_dialog_id, {})
        direct = [key for key, value in npc_dialog.items() if key.startswith("MisID") and positive(value) == mid]
        if direct:
            matches["accept_npc_dialog_lists_quest"] += 1
        if (scene, npc) in place_index:
            matches["accept_pair_in_scene_npc"] += 1
        if not direct or (scene, npc) not in place_index:
            continue
        limit_id, bonus_id = positive(mission["LimitID"]), positive(mission["BonusID"])
        if limit_id not in typed["MisLimit"] or bonus_id not in typed["MisBonus"]:
            continue
        matches["accept_pair_npc_dialog_limit_bonus"] += 1
        next_ids = {name: positive(value) for name, value in mission.items()
                    if name.startswith("Next") and positive(value) in base and positive(value) != mid}
        if not next_ids:
            continue
        next_requires_this = {}
        for field, successor in next_ids.items():
            successor_limit_id = positive(base[successor]["LimitID"])
            successor_limit = typed["MisLimit"].get(successor_limit_id, {})
            for requirement in ("m_PreMisIDAnd", "m_PreMisIDOr"):
                if mid in successor_limit.get(requirement, []):
                    next_requires_this[field] = {"successor_id": successor, "limit_id": successor_limit_id,
                                                 "predecessor_field": requirement}
        commit = positive(loc["ComitNpcSceneID"]), positive(loc["ComitNpcDataID"])
        for field in ("LogicID0", "LogicID1", "LogicID2"):
            group_id = positive(mission[field])
            for dialog_id, dialog in groups.get(group_id, ()):
                if positive(dialog["SpeakerID"]) != npc or not dialog["Content"].strip():
                    continue
                rank = (100 * (mission["MisType"] == "2") + 30 * bool(next_requires_this)
                        + 20 * (commit in place_index) + 10 * bool(positive(mission["ScriptID"])))
                scene_resource_id = positive(scenes[scene]["SceneResource"])
                scene_resource = typed["SceneResource"].get(scene_resource_id, {})
                evidence = {
                    "mission_id": mid, "mission_type": positive(mission["MisType"]),
                    "accept_npc_id": npc, "accept_scene_id": scene, "scene_npc_ids": place_index[(scene, npc)],
                    "npc_dialog_id": npc_dialog_id, "npc_dialog_quest_slots": direct,
                    "mission_dialog_group_field": field, "mission_dialog_group_id": group_id,
                    "mission_dialog_line_id": dialog_id, "dialog_value_sha256": sha256(dialog["Content"].encode("utf-8")),
                    "script_id": positive(mission["ScriptID"]), "next_missions": next_ids,
                    "successor_predecessor_corroboration": next_requires_this,
                    "commit_npc_id": commit[1], "commit_scene_id": commit[0],
                    "commit_scene_npc_ids": place_index.get(commit, []),
                    "scene_resource_id": scene_resource_id,
                    "scene_resource_name_sha256": sha256(scene_resource["m_ResName"].encode("utf-8"))
                                                  if scene_resource else None,
                    "conditions_and_rewards": condition_evidence(limit_id, bonus_id, typed),
                }
                candidates.append((rank, -mid, evidence))
    summary["join_counts"] = dict(matches)
    summary["full_route_candidates"] = len(candidates)
    if candidates:
        summary["verified_sample"] = max(candidates, key=lambda match: match[:2])[2]
    return summary


def inspect(channel, work):
    apk_name, cache_name, dump_name, table_directory = CHANNELS[channel]
    cache_path = work / "mobile-caches" / cache_name
    schema = (work / f"pwm-research/verify/work/{dump_name}/out/dump.cs").read_text(encoding="utf-8-sig")
    cache, header_rows, cache_evidence = {}, {}, {}
    for table in CACHE_TABLES:
        path = cache_path / table_directory / f"{table}_JD.txt"
        if path.is_file():
            cache[table], header_rows[table], cache_evidence[table] = cache_table(path)
    with zipfile.ZipFile(work / "mobile-sources" / apk_name) as apk:
        bundle_data = apk.read(BUNDLE_PATH)
        metadata = apk.read("assets/bin/Data/Managed/Metadata/global-metadata.dat")
        dump_metadata = work / f"pwm-research/verify/work/{dump_name}/global-metadata.dat"
        assert sha256(metadata) == sha256(dump_metadata.read_bytes()), dump_name
        archive = UnityPy.load(bundle_data)
        member_names = apk.namelist()
        source = {
            "apk": apk_name, "cache": cache_name, "bundle_path": BUNDLE_PATH,
            "bundle_sha256": sha256(bundle_data), "bundle_bytes": len(bundle_data),
            "scene_manifest": scene_bundles(apk, cache_path),
            "schema_dump_metadata_sha256": sha256(metadata),
            "unity_objects": dict(collections.Counter(obj.type.name for obj in archive.objects)),
            "explicit_scene_members": sum(bool(SCENE_MEMBER.search(name)) for name in member_names),
            "map_poles_members": sum(name.startswith("assets/Map/") and name.endswith(".poles") for name in member_names),
            "explicit_lua_or_mission_script_members": sum(bool(SCRIPT_MEMBER.search(name)) for name in member_names),
            "explicit_lua_or_mission_script_cache_files": sum(
                bool(SCRIPT_MEMBER.search(path.relative_to(cache_path).as_posix()))
                for path in (cache_path / "ResData").rglob("*") if path.is_file()),
        }
        typed, evidence, packaged_ids = {}, {}, {}
        for table in KNOWN_TABLES:
            try:
                typed[table], evidence[table] = decoded_table(archive, schema, table)
            except (KeyError, ValueError, AssertionError) as error:
                _, _, metadata = object_header(archive, table)
                evidence[table] = dict(metadata, fully_decoded=False, error=type(error).__name__)
        for table in CACHE_TABLES:
            _, packaged_ids[table], evidence[table] = object_header(archive, table)
        _, evidence["SceneMonster_HJ"] = decoded_table(archive, schema, "SceneMonster", "HJ")
        source["binary_tables"] = evidence
        source["placement"] = placement_summary(typed, cache, packaged_ids)
        source["missions"] = mission_summary(cache, header_rows["MisBase"], typed, packaged_ids)
    source["cache_manifest"] = cache_summary(cache_path)
    source["cache_tables"] = cache_evidence
    return source


def old_schema_summary(work):
    dump_root = work / "pwm-research/verify/work"
    old_path = dump_root / "dump-global/out/dump.cs"
    if not old_path.is_file():
        return None
    old = old_path.read_text(encoding="utf-8-sig")
    current = (dump_root / "dump-global-current/out/dump.cs").read_text(encoding="utf-8-sig")
    result = {}
    for table in ("MisBase", "MisLimit", "MisBonus", "MisKillMonster", "SceneNpc", "SceneMonster",
                  "WorldMonster", "WorldMonsterPos", "SceneResource"):
        previous = schema_fields(old, table) if f"public class Tab_{table} //" in old else None
        latest = schema_fields(current, table)
        result[table] = {"old_explicit_serialize_field_markers": len(previous) if previous is not None else None,
                         "current_explicit_serialize_field_markers": len(latest),
                         "explicit_fields_in_same_order": previous == latest}
    return result


def main():
    parser = argparse.ArgumentParser(description="Inspect PWMobile APKs and extracted resource caches")
    parser.add_argument("work", type=pathlib.Path, help="directory containing mobile-sources, mobile-caches and pwm-research")
    work = parser.parse_args().work
    report = {channel: inspect(channel, work) for channel in CHANNELS}
    report["UnityPy"] = UnityPy.__version__
    report["old_global_type_schema_comparison"] = old_schema_summary(work)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
