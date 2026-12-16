#!/usr/bin/env python3
"""Import fixed Global JD rewards or a grounded quest copy-scene entry."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from inspect_dungeon_catalog import poles_reference, read_table
from inspect_map_destinations import table_xyz
from prepare_global_scenes import TABLE_SHA256, poles_catalog, read_catalog_pole
from pwm.game.global_missions import parse_mission, parse_missions
from verify_cdn_cache import CATALOGS, check_file

COPY_SCENE_TABLES = (
    "MisBase", "MisLimit", "MisCopyScene", "ProfessionConfigCom", "SceneNpc", "NpcAttr",
    "NpcDialog", "MisEventTrigger", "SceneClass", "SceneResource", "SceneBlockInfo", "CopyScene", "CopySceneRule",
)


def fixed_rewards(bonus_id, bonus):
    """Convert fixed rewards from a Global MisBonus row.

    Import positive Spirit values alongside silver and experience. Require
    paired item IDs and quantities to avoid importing incomplete rewards.

    Args:
        bonus_id: MisBonus ID used in validation messages.
        bonus: Decoded row with the reward fields.

    Returns:
        Fixed rewards in the server's mission profile format.

    Raises:
        ValueError: The row has conditional or inconsistent item rewards.
    """
    label = f"MisBonus[{bonus_id}]"
    if (bonus["m_ChoosedID"] > 0 or bonus["m_GoldIssueRandomId"] > 0
            or any(item > 0 for item in bonus["m_ProItemID"])
            or any(count > 0 for count in bonus["m_ProNum"])):
        raise ValueError(f"{label} has conditional rewards")

    items = []
    for ids, counts in (("m_ItemID", "m_ItemNum"), ("m_ToolID", "m_ToolNum")):
        if len(bonus[ids]) != len(bonus[counts]):
            raise ValueError(f"{label} has mismatched {ids}/{counts} arrays")
        for item, quantity in zip(bonus[ids], bonus[counts]):
            if (item > 0) != (quantity > 0):
                raise ValueError(f"{label} has an incomplete {ids}/{counts} pair")
            if item > 0:
                items.append({"item_id": item, "quantity": quantity})
    rewards = {"experience": bonus["m_Exp"], "silver": bonus["m_Money"], "items": items}
    if (skill_soul := bonus.get("m_SkillSoul", 0)) > 0:
        rewards["skill_soul"] = skill_soul
    return rewards


def quest_profile_with_rewards(profile, missions, bonuses, *, system_titles=None):
    """Populate fixed rewards in an authored mission route.

    Use MisBase.BonusID to resolve the reward row and validate the resulting
    profile so the generator and runtime enforce the same limits.

    Args:
        profile: A mission object or a list of linked mission objects.
        missions: Decoded MisBase rows by mission ID.
        bonuses: Decoded MisBonus rows by reward ID.
        system_titles: Optional TitleData rows for permanent system titles.

    Returns:
        The mission object or list with its fixed rewards populated.

    Raises:
        ValueError: The route or referenced reward data is inconsistent.
    """
    if profile is None:
        raise ValueError("A quest profile requires a mission object or array")
    parse_missions(profile)
    entries = profile if isinstance(profile, list) else [profile]
    generated = []
    for entry in entries:
        mission_id = entry["mission_id"]
        if entry.keys() & {"experience", "silver", "skill_soul", "items", "title_id"}:
            raise ValueError(f"Remove authored rewards from mission {mission_id} before importing")
        mission = missions.get(mission_id)
        if mission is None:
            raise ValueError(f"MisBase has no mission {mission_id}")
        bonus_id = mission["m_BonusID"]
        bonus = bonuses.get(bonus_id)
        if bonus is None:
            raise ValueError(f"MisBase[{mission_id}] references missing MisBonus[{bonus_id}]")
        rewards = fixed_rewards(bonus_id, bonus)
        if system_titles is not None and (title_id := bonus.get("m_TitleID", -1)) > 0:
            title = system_titles.get(title_id, {})
            require_fields(title, f"TitleData[{title_id}]", {"Class": 0, "OwnerTime": -1})
            rewards["title_id"] = title_id
        generated.append(entry | rewards)

    result = generated if isinstance(profile, list) else generated[0]
    parse_missions(result)
    return result


def required_row(tables, name, row_id):
    try:
        return tables[name][row_id]
    except KeyError as error:
        raise ValueError(f"{name}[{row_id}] is missing") from error


def require_fields(row, label, expected):
    for field, value in expected.items():
        if row.get(f"m_{field}") != value:
            raise ValueError(f"{label} has unsupported {field}")


def copy_scene_references(tables, mission_id):
    base = required_row(tables, "MisBase", mission_id)
    label = f"MisBase[{mission_id}]"
    require_fields(base, label, {"LogicType": 7, "IsClientMis": 0, "AutoAccept": 0})
    logic_ids = [value for value in base["m_LogicID"] if value > 0]
    if len(logic_ids) != 1 or base["m_LogicID"][0] != logic_ids[0]:
        raise ValueError(f"{label} requires a single MisCopyScene reference")
    cdn = required_row(tables, "CDN MisBase", mission_id)
    references = {field: base[f"m_{field}"] for field in ("LogicType", "LimitID", "EventTriggerID",
                                                        "IsClientMis", "AutoAccept")}
    references.update({f"LogicID{index}": value for index, value in enumerate(base["m_LogicID"])})
    if any(cdn.get(field) != str(value) for field, value in references.items()):
        raise ValueError(f"CDN {label} disagrees with the APK references")
    return base, cdn, required_row(tables, "MisCopyScene", logic_ids[0])


def original_copy_scene(tables, mission_id):
    base, cdn, copy = copy_scene_references(tables, mission_id)
    if base["m_EventTriggerID"] in tables["MisEventTrigger"]:
        raise ValueError(f"MisBase[{mission_id}] references a client event outside the entry profile")
    label = f"MisBase[{mission_id}]"
    script = cdn.get("ScriptID")
    if script not in ("-1", "0"):
        raise ValueError(f"CDN {label} has unsupported ScriptID {script}")
    expected = {"IsFriendMis": "0", "AutoComit": "0", "AutoSendMailWriterName": "", "AutoSendMailContent": "",
                "AddSpeedBuff": "0"}
    for field, value in expected.items():
        if cdn.get(field) != value:
            raise ValueError(f"CDN {label} has unsupported {field}")
    return copy, base["m_LimitID"]


def copy_scene_admission(tables, limit_id, scene_id):
    limit = required_row(tables, "MisLimit", limit_id)
    require_fields(limit, f"MisLimit[{limit_id}]", {
        "LowXiuZhenLevel": -1, "ServerStartTime": -1, "SeasonLimit": -1, "UnlockNewFunId": -1,
        "Camp": -1, "RechargeCase": -1, "IsLoop": 0,
    })
    prerequisites = [value for field in ("m_PreMisIDOr", "m_PreMisIDAnd") for value in limit[field] if value > 0]
    if len(prerequisites) > 1:
        raise ValueError(f"MisLimit[{limit_id}] has multiple prerequisite conditions")
    profession, race = limit["m_ProfessionID"], limit["m_RaceID"]
    if profession <= 0:
        raise ValueError(f"MisLimit[{limit_id}] requires a specific supported profession")
    profession_race = required_row(tables, "ProfessionConfigCom", profession)["m_Race"]
    if race >= 0 and profession_race != race:
        raise ValueError(f"MisLimit[{limit_id}] race disagrees with ProfessionConfigCom[{profession}]")
    minimum = limit["m_LowLevel"]
    scene = required_row(tables, "SceneClass", scene_id)
    copy_id = scene["m_CopySceneID"]
    copy = required_row(tables, "CopyScene", copy_id)
    require_fields(copy, f"CopyScene[{copy_id}]", {
        "IsOpen": 1, "EnterMode": 1, "OpenID": -1, "ResetID": -1, "EnterSubMod": -1,
        "UnlockFunctionID": -1, "CopySceneEnterCountId": -1, "IsMarryAutoConfirmEnter": -1,
        "DifficultySelect": -1,
    })
    rule_id = copy["m_RuleID"]
    rule = required_row(tables, "CopySceneRule", rule_id)
    require_fields(rule, f"CopySceneRule[{rule_id}]", {"MythActivityId": -1, "MythSeasonStageGroupID": -1})
    if rule["m_MinLv"] > minimum:
        raise ValueError(f"CopySceneRule[{rule_id}] imposes a separate level limit")
    return next(iter(prerequisites), None), {
        "scene_class": scene_id, "min_level": minimum, "profession": profession,
        "excluded_missions": [value for value in limit["m_PreMisIDNot"] if value > 0],
    }


def copy_scene_npc(tables, mission_id, copy):
    source, data_id = copy["m_EnterSceneID"], copy["m_EnterNpcDataID"]
    if copy["m_EnterNpcIsFly"] != 0:
        raise ValueError(f"Mission {mission_id} has an airborne copy-scene entrance")
    dictionary = required_row(tables, "MisDictionary", mission_id)
    if any((dictionary[f"{field}NpcSceneID"], dictionary[f"{field}NpcDataID"]) != (source, data_id)
           for field in ("Acept", "Comit")):
        raise ValueError(f"MisDictionary[{mission_id}] must match the entrance NPC for acceptance and turn-in")
    position = table_xyz(copy, "EnterPos")
    candidates = [row_id for row_id, row in tables["SceneNpc"].items()
                  if (row["m_SceneID"], row["m_DataID"]) == (source, data_id) and table_xyz(row, "Pos") == position]
    if len(candidates) != 1:
        raise ValueError(f"Mission {mission_id} requires a unique SceneNpc at the entrance")
    npc = required_row(tables, "NpcAttr", data_id)
    dialog_id = npc["m_DialogID"]
    if mission_id not in required_row(tables, "NpcDialog", dialog_id)["m_MisID"]:
        raise ValueError(f"NpcDialog[{dialog_id}] does not list mission {mission_id}")
    return {"data_id": data_id, "position": list(position), "radius": npc["m_DialogRadius"]}, {
        "scene_npc_id": candidates[0], "data_id": data_id, "position": list(position),
        "level": npc["m_Level"], "force": npc["m_ForceId"],
    }


def copy_scene_ground(tables, resources, mission_id, scenes):
    scene_rows = [required_row(tables, "SceneClass", scene_id) for scene_id in scenes]
    poles = []
    for scene in scene_rows:
        resource = required_row(tables, "SceneResource", scene["m_SceneResource"])
        name, _, _ = poles_reference(scene, resource, tables["SceneBlockInfo"].get(scene["m_BlockID"]))
        if not name:
            raise ValueError(f"Mission {mission_id} has no POLE reference at one end")
        poles.append(name)
    root = resources.resolve(strict=True)
    catalogue = poles_catalog(root, set(poles))
    if missing := set(poles) - catalogue.keys():
        raise ValueError(f"POLE missing from the resource catalogue: {', '.join(sorted(missing))}")
    grids = {name: read_catalog_pole(root, *entry) for name, entry in catalogue.items()}
    return [(scene, name, *grids[name]) for scene, name in zip(scene_rows, poles, strict=True)]


def copy_scene_profile(mission_id, tables, resources):
    """Derive a mission entry and its verified ground and NPC profile inputs."""
    copy, limit_id = original_copy_scene(tables, mission_id)
    source, destination = copy["m_EnterSceneID"], copy["m_SceneID"]
    npc, placement = copy_scene_npc(tables, mission_id, copy)
    prerequisite, admission = copy_scene_admission(tables, limit_id, destination)
    if prerequisite == mission_id:
        raise ValueError(f"MisLimit[{limit_id}] refers to its own mission as a prerequisite")
    if prerequisite is not None:
        required_row(tables, "MisBase", prerequisite)
    mission = {"scene_class": source, "mission_id": mission_id, "prerequisite_id": prerequisite, "npc": npc,
               "action": {"copy_scene": admission}}
    parse_mission(mission, None)

    grounds = copy_scene_ground(tables, resources, mission_id, (source, destination))
    arrival = table_xyz(grounds[1][0], "Entry")
    scene_profiles = []
    for scene_id, (_, _, path, grid), point in zip(
        (source, destination), grounds, (npc["position"], arrival), strict=True
    ):
        grid.resolve_entry(point)
        scene_profiles.append({"class_id": scene_id, "ground_poles": path.as_posix(), "require_ground_contact": True})
    return {"mission": mission, "source_npc": placement, "source_scene": scene_profiles[0],
            "destination_scene": {**scene_profiles[1], "spawn": list(arrival)}}


def describe_copy_ground(resource, grid, position):
    result = {
        "poles": resource,
        "table_position": list(position),
        "base_surfaces": list(grid.surfaces_at(position[0], position[2])),
        "on_surface": grid.on_surface(position),
    }
    try:
        result["resolved_position"] = list(grid.resolve_entry(position))
    except ValueError as error:
        result["reason"] = str(error)
    return result


def inspect_copy_scene_entry(mission_id, tables, resources):
    """Report placement and ground evidence without generating runtime settings."""
    base, cdn, copy = copy_scene_references(tables, mission_id)
    source, destination, entry_npc = copy["m_EnterSceneID"], copy["m_SceneID"], copy["m_EnterNpcDataID"]
    (_, source_poles, _, source_grid), (destination_row, destination_poles, _, destination_grid) = (
        copy_scene_ground(tables, resources, mission_id, (source, destination))
    )
    position = table_xyz(copy, "EnterPos")
    npc = required_row(tables, "NpcAttr", entry_npc)
    dialog = required_row(tables, "NpcDialog", npc["m_DialogID"])
    source_evidence = {}
    for table, field in (("SceneNpc", "static_npc_ids"), ("ClientNpc", "client_npc_ids")):
        source_evidence[field] = sorted(key for key, row in tables[table].items()
                                        if (row["m_SceneID"], row["m_DataID"]) == (source, entry_npc)
                                        and table_xyz(row, "Pos") == position)
    return {
        "mission_id": mission_id,
        "copy_logic_id": base["m_LogicID"][0],
        "limit_id": base["m_LimitID"],
        "server_script_id": int(cdn["ScriptID"]),
        "source": {
            "scene_class": source,
            "npc_data_id": entry_npc,
            "dialog_id": npc["m_DialogID"],
            "dialog_lists_mission": mission_id in dialog["m_MisID"],
            "ground": describe_copy_ground(source_poles, source_grid, position),
            **source_evidence,
        },
        "destination": {
            "scene_class": destination,
            "static_npc_ids": sorted(key for key, row in tables["SceneNpc"].items() if row["m_SceneID"] == destination),
            "mission_client_npc_ids": sorted(
                key for key, row in tables["ClientNpc"].items()
                if row["m_SceneID"] == destination and (row["m_CreateMisId"], row["m_CreateMisState"]) == (mission_id, 1)
            ),
            "ground": describe_copy_ground(destination_poles, destination_grid, table_xyz(destination_row, "Entry")),
        },
    }


def read_copy_scene_tables(archive, schema, resources, *, inspect=False):
    from audit_quest_catalog import dictionary_placements
    from probe_resources import cache_table

    package_name, manifest_name = CATALOGS[0]
    package = resources / package_name
    table_path = Path("ResData/GER/Table/MisBase_JD.txt")
    manifest = json.loads((package / manifest_name).read_bytes())
    record = manifest.get(table_path.as_posix())
    source = (package / table_path).resolve(strict=True)
    if (record is None or not source.is_relative_to(resources.resolve(strict=True))
            or check_file(source, record["size"], record["md5"])):
        raise ValueError(f"CDN {table_path.as_posix()} does not match the resource catalogue")
    names = (*COPY_SCENE_TABLES, "ClientNpc") if inspect else COPY_SCENE_TABLES
    result = {name: read_table(archive, schema, name, "JD")[0] for name in names}
    result["MisDictionary"] = dictionary_placements(archive, schema, "JD")
    result["CDN MisBase"] = cache_table(source)[0]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--schema", type=Path, required=True, help="Matching IL2CPP dump.cs")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--quest-profile", type=Path, help="Authored quest JSON without rewards")
    mode.add_argument("--copy-scene-mission", type=int, help="Import the grounded copy-scene entry for this mission ID")
    mode.add_argument("--inspect-copy-scene-mission", type=int, help="Report copy entry evidence for this mission ID")
    parser.add_argument("--scene-resources", type=Path, help="Global ASTC CDN snapshot for a copy-scene operation")
    parser.add_argument("--include-system-titles", action="store_true",
                        help="include permanent system titles in --quest-profile rewards")
    args = parser.parse_args()
    copy_operation = args.quest_profile is None
    if copy_operation != (args.scene_resources is not None):
        parser.error("--scene-resources is required for copy-scene operations only")
    if args.include_system_titles and args.quest_profile is None:
        parser.error("--include-system-titles requires --quest-profile")

    import UnityPy
    from probe_resources import BUNDLE_PATH, sha256

    try:
        schema = args.schema.read_text(encoding="utf-8-sig")
        with ZipFile(args.apk) as apk:
            table_data = apk.read(BUNDLE_PATH)
        if copy_operation and sha256(table_data) != TABLE_SHA256:
            raise ValueError("The APK table bundle does not match Global AppGallery 17990")
        archive = UnityPy.load(table_data)
        if not copy_operation:
            profile = json.loads(args.quest_profile.read_text(encoding="utf-8"))
            missions, _ = read_table(archive, schema, "MisBase", "JD")
            bonuses, _ = read_table(archive, schema, "MisBonus", "JD")
            titles = read_table(archive, schema, "TitleData", "JD")[0] if args.include_system_titles else None
            result = quest_profile_with_rewards(profile, missions, bonuses, system_titles=titles)
        else:
            inspect = args.inspect_copy_scene_mission is not None
            tables = read_copy_scene_tables(archive, schema, args.scene_resources, inspect=inspect)
            if inspect:
                result = inspect_copy_scene_entry(args.inspect_copy_scene_mission, tables, args.scene_resources)
            else:
                result = copy_scene_profile(args.copy_scene_mission, tables, args.scene_resources)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
