"""Review typed combat and copy-scene references without creating mission offers."""

import argparse
import csv
import json
import math
import struct
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from audit_mission_limits import compare_base, load_tables, mounted_rows, table_fields
from quest_batch_report import read_package
from quest_dialogue_contacts import _read_partitioned

from pwm.config.mission_catalog import localized_rows, predecessor_links, progress_counts, read_mission_links
from pwm.config.mission_destinations import mounted_ground
from pwm.config.open_defeats import CONDITIONS, CONTACTS, NPC_FIELDS, SCENE_FIELDS
from pwm.config.starter_missions import grounded_objective

DIRECT = {2: ("MisKillMonster", "m_MonsterDataID"), 6: ("MisLootItem", "m_NpcDateID")}
COPY = {7: "MisCopyScene", 15: "MisMultiCopyScene"}
TABLES = (
    "MisBase",
    "MisKillMonster",
    "MisLootItem",
    "MisCopyScene",
    "MisMultiCopyScene",
    "NpcAttr",
    "SceneClass",
    "CopyScene",
    "SceneNpc",
    "WorldMonster",
    "WorldMonsterPos",
    "MisEventTrigger",
    "MisBehavior",
)
COMBAT_KINDS = frozenset(
    {
        "defeat",
        "collect_defeat_drops",
        "defeat_all_groups",
        "paired_defeat",
        "combat_encounter",
        "clear_instance",
        "clear_instance_thresholds",
        "clear_floor",
        "defend",
        "evade",
        "capture",
        "assist_group",
        "finish_trial",
        "training_defeat",
        "survive",
    }
)
COMMON_ACTOR = ("NpcType", "ForceId", "CombatNPC", "Level", "CorpseTime", "AttackFlyDistance", "DialogRadius")
COMMON_SCENE = (
    *tuple(field for field in SCENE_FIELDS if field != "IsBanDamage"),
    "SceneResource",
    "SceneRuleID",
    "Length",
    "Width",
)
COMMON_COPY = (
    "IsOpen",
    "OpenID",
    "ResetID",
    "RuleID",
    "EnterMode",
    "EnterSubMod",
    "UnlockFunctionID",
    "DifficultySelect",
)
CONTACT_COLUMNS = (*CONTACTS, *(f"{prefix}Pos{axis}" for prefix in ("Acept", "Comit") for axis in "XYZ"))


def slot_relation(typed, mounted):
    """Compare all indexed enemy IDs, preserving absent and contradictory slots.

    Args:
        typed: Resolved enemy IDs or None for empty objective slots.
        mounted: Current dictionary target NPC IDs in the same slot order.

    Returns:
        Exact, absent, partial, missing reference, or contradictory agreement.
    """
    expected = [key if key and key > 0 else None for key in typed]
    actual = [key if key > 0 else None for key in mounted]
    if len(expected) != len(actual):
        return "conflict"
    if any(key is not None and key != other for key, other in zip(actual, expected, strict=True)):
        return "conflict"
    if not any(expected):
        return "no_reference"
    if expected == actual:
        return "exact"
    return "partial" if any(actual) else "dictionary_missing"


def quantity_evidence(tracker, authored, slots):
    """Retain display and author totals independently without inventing a quantity.

    Args:
        tracker: Consecutive positive displayed totals, or None if absent or ambiguous.
        authored: Explicit local goal totals, or None.
        slots: Indices of the resolved numeric objective slots.

    Returns:
        Source values and an agreement label.
    """
    if tracker is None:
        agreement = "tracker_absent_or_ambiguous"
    elif slots != list(range(len(tracker))) or not all(type(count) is int and count > 0 for count in tracker):
        agreement = "slot_count_mismatch"
    elif authored is None:
        agreement = "tracker_only"
    elif tracker != authored:
        agreement = "conflict"
    else:
        agreement = "exact"
    return {"display_counts": tracker, "authored_counts": authored, "agreement": agreement}


def same_float(first, second):
    """Compare finite table coordinates at the offline binary float precision."""
    try:
        first, second = float(first), float(second)
        return math.isfinite(first) and math.isfinite(second) and struct.pack("<f", first) == struct.pack("<f", second)
    except (ValueError, TypeError, OverflowError, struct.error):
        return False


def numeric_comparison(source, mounted, fields):
    """Check every selected shared numeric field before accepting another source's identity."""
    if source is None:
        return "missing_offline", []
    if mounted is None:
        return "missing_mounted", []
    changed = []
    for key in fields:
        value = source.get(f"m_{key}")
        try:
            matches = (
                same_float(value, mounted[key])
                if isinstance(value, float)
                else type(value) in (int, bool)
                and int(mounted[key]) == value
                and (not isinstance(mounted[key], float) or mounted[key].is_integer())
            )
        except (ValueError, KeyError, TypeError):
            matches = False
        if not matches:
            changed.append(key)
    return ("mismatch" if changed else "exact"), changed


def actor_evidence(source, mounted, fields=COMMON_ACTOR):
    """Distinguish verified ordinary actors from special or non-combat references.

    Args:
        source: Offline numeric actor row, or None.
        mounted: Current localized numeric attributes, or None.
        fields: Shared numeric columns that must agree.

    Returns:
        Comparison status, selected attributes and conservative actor category.
    """
    comparison, changed = numeric_comparison(source, mounted, fields)
    result = {"comparison": comparison, "mismatched_fields": changed, "kind": "unresolved"}
    if comparison != "exact":
        return result
    values = {key: int(mounted[key]) for key in (*NPC_FIELDS, "AttackFlyDistance")}
    values["DialogRadius"] = float(mounted["DialogRadius"])
    result["attributes"] = values
    if values["CombatNPC"] != 1:
        result["kind"] = "noncombat"
    elif values["NpcType"] == 2 or values["IsBoss"] == 1:
        result["kind"] = "boss"
    elif values["NpcType"] == 1:
        result["kind"] = "elite"
    elif (
        (values["NpcType"], values["ForceId"], values["IsBoss"]) == (0, 2, 0)
        and values["ScriptID"] <= 0
        and values["Level"] > 0
        and values["CombatAttrIndex"] > 0
    ):
        result["kind"] = "ordinary_neutral"
    else:
        result["kind"] = "other_combat"
    return result


def valid_point(point):
    """Require a finite, non-sentinel position rather than inventing a location."""
    return (
        len(point) == 3
        and all(math.isfinite(value) and abs(value) <= 1e7 for value in point)
        and tuple(point) not in ((-1, -1, -1), (0, 0, 0))
    )


def reference_snapshot(value):
    """Fingerprint numeric facts in their deterministic JSON representation."""
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def placement_snapshot(npc, scene, positions):
    """Fingerprint the exact source identities and coordinates, independent of geometry checks."""
    return reference_snapshot([npc, scene, [(row["placement_id"], row["position"]) for row in positions]])


def source_placements(rows, ids):
    """Index only direct offline SceneNpc ID associations by actor and exact scene.

    Args:
        rows: Decoded SceneNpc records by placement ID.
        ids: NPC template IDs referred to by reviewed missions.

    Returns:
        NPC and scene indexes with independent placements and unique coordinates.
    """
    result = defaultdict(lambda: defaultdict(list))
    for key, row in sorted(rows.items()):
        npc, scene = row["m_DataID"], row["m_SceneID"]
        point = tuple(row[f"m_Pos{axis}"] for axis in "XYZ")
        if npc in ids and scene > 0 and valid_point(point):
            result[npc][scene].append((key, point))
    result = {
        npc: {
            scene: {
                "placement_ids": [key for key, _ in entries],
                "unique_positions": len({point for _, point in entries}),
                "positions": [{"placement_id": key, "position": point} for key, point in entries],
            }
            for scene, entries in scenes.items()
        }
        for npc, scenes in result.items()
    }
    for npc, scenes in result.items():
        for scene, record in scenes.items():
            record["source_snapshot_sha256"] = placement_snapshot(npc, scene, record["positions"])
    return result


def current_fields(root, table, keys, columns):
    """Keep independently agreeing records when a localized table has a disputed row."""
    return _read_partitioned(keys, lambda selected: localized_rows(root, table, selected, columns, optional=True))


def point_fields(row, prefix, suffix=""):
    """Read one mounted contact or target slot including coordinates and flight mode."""
    npc = int(row[f"{prefix}NpcDataID{suffix}"])
    scene = int(row[f"{prefix}NpcSceneID{suffix}"])
    values = tuple(float(row[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ")
    flight_key = f"{prefix}PosIsFly{suffix}" if suffix else f"{prefix}IsFly"
    return {
        "npc_id": npc,
        "scene_id": scene,
        "position": values if valid_point(values) else None,
        "flight": int(row[flight_key]),
    }


def scene_evidence(source, mounted, fields=COMMON_SCENE):
    """Check the shared scene identity and expose its current ordinary/copy shape."""
    comparison, changed = numeric_comparison(source, mounted, fields)
    result = {"comparison": comparison, "mismatched_fields": changed}
    if comparison == "exact":
        data = {field: int(mounted[field]) for field in (*COMMON_SCENE, "IsBanDamage")}
        public = (
            data["Type"] in (0, 1)
            and data["CopySceneID"] == 0
            and data["IsOriginalWorldLoad"] == 1
            and all(data[field] == 0 for field in ("IsBigWorldLoad", "IsBattleWorldLoad", "BlockID", "IsBanDamage"))
        )
        result.update(
            attributes=data,
            kind="public" if public else "private" if data["Type"] == 2 and data["CopySceneID"] > 0 else "other",
        )
    return result


def copy_evidence(source, mounted, fields=COMMON_COPY):
    """Keep the mounted script ID separate from the comparable copy-template fields."""
    comparison, changed = numeric_comparison(source, mounted, fields)
    record = {"comparison": comparison, "mismatched_fields": changed}
    if comparison == "exact":
        record["attributes"] = {key: int(mounted[key]) for key in (*COMMON_COPY, "ScriptID")}
    return record


def world_key_candidates(world, positions, ids):
    """Report matching world-monster keys independently of direct SceneNpc placements."""
    result = defaultdict(lambda: defaultdict(list))
    for key in sorted(world.keys() & positions.keys()):
        npc, scene = world[key]["m_NpcDataId"], positions[key]["m_SceneId"]
        if npc in ids and scene > 0:
            result[npc][scene].append(key)
    return {npc: dict(scenes) for npc, scenes in result.items()}


def ground_placements(root, placements, scenes):
    """Check only offline positions on the currently mounted terrain.

    Args:
        root: Mounted resources used by the package.
        placements: Direct SceneNpc placements indexed by actor and scene.
        scenes: Current scene evidence with shared scene references checked.

    Returns:
        Nothing. Adds observed ground classifications to each placement group.

    Notes:
        A POLE surface does not prove a navigable route or an active spawn.
        Positions requiring a height correction remain separate from exact ground.
    """
    groups = defaultdict(list)
    for actors in placements.values():
        for scene, record in actors.items():
            groups[scene].append(record)
    available = {scene for scene in groups if scenes.get(scene, {}).get("comparison") == "exact"}
    poles, _ = current_fields(root, "SceneClass", available, ("ScenePolesInfo",))
    for scene, records in sorted(groups.items()):
        ground = None
        if scene in poles:
            try:
                _, ground = mounted_ground(root, poles[scene], scene)
            except (OSError, ValueError):
                pass
        for record in records:
            checked = defaultdict(set)
            for item in record["positions"]:
                point = item["position"]
                status = "unavailable"
                if ground is not None:
                    if ground.on_surface(point):
                        status = "on_surface"
                    else:
                        try:
                            grounded_objective(item["placement_id"], scene, point, ground)
                            status = "near_surface"
                        except ValueError:
                            status = "off_surface"
                item["ground"] = status
                checked[status].add(point)
            record["ground_counts"] = {status: len(points) for status, points in checked.items()}


def matching_contact(contact, actors, placements):
    """Describe a verified static contact within its mounted dialog radius if one exists."""
    npc, scene, point = contact["npc_id"], contact["scene_id"], contact["position"]
    actor = actors.get(npc, {})
    place = placements.get(npc, {}).get(scene, {})
    attrs = actor.get("attributes", {})
    result = contact | {"actor_comparison": actor.get("comparison", "unresolved"), "matching_placement": None}
    if actor.get("comparison") == "exact" and point is not None and attrs["DialogRadius"] > 0:
        matching = [(math.dist(point, row["position"]), row["placement_id"]) for row in place.get("positions", ())]
        if matching and min(matching)[0] <= attrs["DialogRadius"]:
            result["matching_placement"] = min(matching)[1]
            result["distance_to_placement"] = min(matching)[0]
    return result


def direct_slot(index, reference, source, mounted, actors, placements):
    """Bind one exact typed enemy reference to independent actor and placement evidence."""
    npc = source
    actor = actors.get(npc, {})
    places = placements.get(npc, {})
    mounted_scene = mounted["scene_id"]
    scene = mounted_scene if mounted_scene > 0 else next(iter(places)) if len(places) == 1 else None
    place = places.get(scene, {})
    result = {
        "index": index,
        "logic_id": reference,
        "typed_npc_id": npc,
        "mounted_target": mounted,
        "actor_comparison": actor.get("comparison", "unresolved"),
        "actor_kind": actor.get("kind", "unresolved"),
        "placement_scenes": sorted(places),
        "candidate_scene": scene,
        "scene_source": "dictionary" if mounted_scene > 0 else "unique_offline_placement_scene" if scene else None,
        "unique_placements": place.get("unique_positions", 0),
        "ground_counts": place.get("ground_counts"),
    }
    if mounted["position"] is not None and place:
        distance, key = min(
            (math.dist(mounted["position"], row["position"]), row["placement_id"]) for row in place["positions"]
        )
        result.update(nearest_placement=key, distance_to_mounted_target=distance)
    return result


def direct_blockers(record, scenes, actors):
    """Identify what still prevents a grounded ordinary manual objective from review."""
    slots, controls, contacts = record["slots"], record["controls"], record["contacts"]
    blockers = []
    if record["reference_agreement"] not in ("exact", "dictionary_missing"):
        blockers.append("target_reference")
    if len(slots) != 1 or slots[0]["index"] != 0:
        blockers.append("multiple_or_missing_targets")
    if record["quantity"]["agreement"] != "exact":
        blockers.append("quantity_review")
    if controls["ScriptID"] > 0 or controls["EventTriggerID"] > 0:
        blockers.append("script_or_event")
    if (controls["AutoAccept"], controls["AutoComit"]) != (0, 0) or controls["AutoAcceptTrigerType"] not in (0, 1):
        blockers.append("automatic_or_other_handoff")
    if len(slots) != 1:
        return blockers
    slot = slots[0]
    scene, npc = slot["candidate_scene"], slot["typed_npc_id"]
    if slot["actor_kind"] != "ordinary_neutral":
        blockers.append("special_or_missing_actor")
    if (
        scenes.get(scene, {}).get("kind") != "public"
        or scenes.get(scene, {}).get("attributes", {}).get("SourceSceneClass") != scene
    ):
        blockers.append("unverified_public_scene")
    if not slot["unique_placements"]:
        blockers.append("no_same_scene_placement")
    count = record["quantity"]["display_counts"]
    if count and len(count) == 1 and 0 < slot["unique_placements"] < count[0]:
        blockers.append("requires_repeatable_defeats")
    ground = slot["ground_counts"]
    if ground is None or ground.get("unavailable", 0):
        blockers.append("ground_not_checked")
    elif count and len(count) == 1 and ground.get("on_surface", 0) < count[0]:
        blockers.append("insufficient_exact_ground_placements")
    if any(contacts[name]["flight"] != 0 for name in ("giver", "recipient")) or slot["mounted_target"]["flight"] != 0:
        blockers.append("flight_or_unknown_movement")
    if any(
        contact["scene_id"] != scene
        or contact["npc_id"] == npc
        or contact["matching_placement"] is None
        or actors.get(contact["npc_id"], {}).get("attributes", {}).get("ForceId") != 1
        or actors.get(contact["npc_id"], {}).get("attributes", {}).get("CombatNPC") != 0
        for contact in contacts.values()
    ):
        blockers.append("unverified_manual_contact_route")
    return blockers


def population_review(record, scenes):
    """Classify displayed defeat capacity independently of the current admission mode."""
    slots, quantity = record["slots"], record["quantity"]
    if (
        record["reference_agreement"] not in ("exact", "dictionary_missing")
        or quantity["agreement"] not in ("exact", "tracker_only")
        or not slots
        or any(slot["actor_kind"] != "ordinary_neutral" for slot in slots)
    ):
        return "unverified_ordinary_target"
    if len({(slot["typed_npc_id"], slot["candidate_scene"]) for slot in slots}) != len(slots):
        return "overlapping_target_population"
    for slot in slots:
        scene = slot["candidate_scene"]
        definition = scenes.get(scene, {})
        if definition.get("kind") != "public" or definition.get("attributes", {}).get("SourceSceneClass") != scene:
            return "unverified_public_scene"
    if any(not slot["unique_placements"] for slot in slots):
        return "no_same_scene_static_placement"
    if any(slot["ground_counts"] is None or slot["ground_counts"].get("unavailable", 0) for slot in slots):
        return "ground_not_checked"
    counts = quantity["display_counts"]
    ground = [slot["ground_counts"].get("on_surface", 0) for slot in slots]
    if all(available >= count for available, count in zip(ground, counts, strict=True)):
        return "displayed_quota_grounded"
    if any(not available for available in ground):
        return "no_exact_ground_for_some_target"
    if any(slot["unique_placements"] < count for slot, count in zip(slots, counts, strict=True)):
        return "repeatable_defeats_required"
    return "insufficient_exact_ground_placements"


def handoff_mode(controls):
    """Group the mounted acceptance and completion flags without implementing them."""
    return {(0, 0): "manual", (1, 0): "automatic_accept", (0, 1): "automatic_commit", (1, 1): "automatic_both"}.get(
        (controls["AutoAccept"], controls["AutoComit"]), "other"
    )


def review_direct(base, point, display, authored, tables, indices):
    """Review typed defeat/loot slots without assuming a placeholder is killable."""
    logic, references = base["m_LogicType"], base["m_LogicID"]
    targets, controls, contacts = (point[name] for name in ("targets", "controls", "contacts"))
    actors, placements, scenes = (indices[name] for name in ("actors", "placements", "scenes"))
    name, field = DIRECT[logic]
    typed = [tables[name].get(ref, {}).get(field) if ref > 0 else None for ref in references]
    mounted = [target["npc_id"] for target in targets]
    missing = any(ref > 0 and (npc is None or npc <= 0) for ref, npc in zip(references, typed, strict=True))
    agreement = "missing_logic_reference" if missing else slot_relation(typed, mounted)
    slots = [
        direct_slot(index, ref, typed[index], targets[index], actors, placements)
        for index, ref in enumerate(references)
        if ref > 0
    ]
    quantity = quantity_evidence(display, authored, [slot["index"] for slot in slots])
    result = {
        "source_table": name,
        "reference_agreement": agreement,
        "quantity": quantity,
        "quantity_source": "display_and_author_only",
        "quantity_kind": "defeat_total" if logic == 2 else "loot_total_unverified_yield",
        "slots": slots,
        "contacts": contacts,
        "controls": controls,
    }
    result["population"] = population_review(result, scenes)
    result["handoff_mode"] = handoff_mode(controls)
    result["counter_hint"] = (
        any(slot["actor_kind"] == "noncombat" or slot["actor_comparison"] == "missing_offline" for slot in slots)
        and controls["ScriptID"] > 0
    )
    result["static_review_blockers"] = direct_blockers(result, scenes, actors)
    result["eligible_for_navigation_review"] = not result["static_review_blockers"]
    return result


def same_contact(first, second):
    """Check scene, NPC, flight and coordinates as one complete entry reference."""
    return (
        all(first[name] == second[name] for name in ("scene_id", "npc_id", "flight"))
        and first["position"] is not None
        and second["position"] is not None
        and all(same_float(a, b) for a, b in zip(first["position"], second["position"], strict=True))
    )


def review_copy_slot(index, reference, source, target, contacts, indices):
    """Separate a typed copy destination from an entry or an unproven enemy hint."""
    scenes, copies, actors, placements = (indices[name] for name in ("scenes", "copies", "actors", "placements"))
    result = {"index": index, "logic_id": reference, "mounted_target": target}
    if source is None or source["m_SceneID"] <= 0:
        return result | {"reason": "missing_logic_reference"}
    scene = source["m_SceneID"]
    entry_point = tuple(source[f"m_EnterPos{axis}"] for axis in "XYZ")
    entry = {
        "scene_id": source["m_EnterSceneID"],
        "npc_id": source["m_EnterNpcDataID"],
        "flight": source["m_EnterNpcIsFly"],
        "position": entry_point if valid_point(entry_point) else None,
    }
    if target["scene_id"] <= 0:
        relation = "missing"
    elif target["scene_id"] == scene:
        relation = "destination"
    elif target["scene_id"] == entry["scene_id"]:
        relation = "entry_scene"
    else:
        relation = "other_scene"
    entry_match = [name for name, contact in contacts.items() if same_contact(entry, contact)]
    if same_contact(entry, target):
        entry_match.append("target")
    destination = scenes.get(scene, {})
    template = destination.get("attributes", {}).get("CopySceneID")
    copy = copies.get(template, {})
    target_actor = actors.get(target["npc_id"], {})
    target_positions = placements.get(target["npc_id"], {}).get(scene, {})
    return result | {
        "destination_scene": scene,
        "scene_comparison": destination.get("comparison", "unresolved"),
        "copy_template_id": template,
        "copy_comparison": copy.get("comparison", "unresolved"),
        "mounted_copy_script_id": copy.get("attributes", {}).get("ScriptID"),
        "entry_scene_comparison": scenes.get(entry["scene_id"], {}).get("comparison", "unresolved"),
        "entry_actor_comparison": actors.get(entry["npc_id"], {}).get("comparison", "unresolved"),
        "entry_static_placement": matching_contact(entry, actors, placements)["matching_placement"],
        "entry": entry,
        "entry_matches": entry_match,
        "target_scene_relation": relation,
        "dictionary_actor_kind": target_actor.get("kind", "unresolved"),
        "dictionary_actor_placements_in_destination": target_positions.get("unique_positions", 0)
        if relation == "destination"
        else 0,
        "reason": "copy_reference_is_scene_not_enemy",
    }


def event_evidence(event_id, tables):
    """List the typed event and behavior identities without claiming their execution."""
    if event_id <= 0:
        return None
    event = tables["MisEventTrigger"].get(event_id)
    if event is None:
        return {"event_id": event_id, "reason": "offline_event_absent"}
    behaviors = []
    for index, (event_type, behavior_id) in enumerate(zip(event["m_EventType"], event["m_BehaviorID"], strict=True)):
        if event_type >= 0 or behavior_id > 0:
            behavior = tables["MisBehavior"].get(behavior_id, {})
            behaviors.append(
                {
                    "index": index,
                    "event_type": event_type,
                    "behavior_id": behavior_id,
                    "behavior_type": behavior.get("m_Type"),
                }
            )
    return {"event_id": event_id, "behaviors": behaviors}


def checked_reference(key, base, mounted, graph):
    """Require every common base reference and branch slot before reading derived IDs."""
    if key not in base or key not in mounted or key not in graph:
        return {"comparison": "missing", "mismatched_fields": []}
    differences = compare_base(base[key], mounted[key], graph[key][1])
    return {
        "comparison": "mismatch" if differences else "exact",
        "mismatched_fields": sorted(differences),
        "snapshot_sha256": None if differences else reference_snapshot([mounted[key], graph[key][1]]),
    }


def mission_points(root, keys):
    """Read current contact and target rows once, preserving localized conflicts."""
    rows, conflicts = current_fields(root, "MisDictionary", keys, tuple(CONTACT_COLUMNS))
    controls, control_conflicts = current_fields(root, "MisBase", keys, CONDITIONS)
    result = {}
    for key in sorted(keys):
        if key not in rows or key not in controls:
            continue
        try:
            result[key] = {
                "contacts": {"giver": point_fields(rows[key], "Acept"), "recipient": point_fields(rows[key], "Comit")},
                "targets": [point_fields(rows[key], "Tar", str(index)) for index in range(3)],
                "controls": {name: int(value) for name, value in controls[key].items()},
            }
        except (ValueError, KeyError, TypeError):
            conflicts.add(key)
    return result, conflicts | control_conflicts


def referenced_entities(points, tables):
    """Collect only entities reachable from verified numeric missions and slots."""
    actors, scenes = set(), set()
    for key, row in points.items():
        for contact in (*row["contacts"].values(), *row["targets"]):
            if contact["npc_id"] > 0:
                actors.add(contact["npc_id"])
            if contact["scene_id"] > 0:
                scenes.add(contact["scene_id"])
        base = tables["MisBase"][key]
        logic = base["m_LogicType"]
        for ref in base["m_LogicID"]:
            if ref <= 0:
                continue
            if logic in DIRECT:
                name, field = DIRECT[logic]
                npc = tables[name].get(ref, {}).get(field, -1)
                if npc > 0:
                    actors.add(npc)
            elif logic in COPY:
                source = tables[COPY[logic]].get(ref, {})
                for name in ("m_SceneID", "m_EnterSceneID"):
                    if (scene := source.get(name, -1)) > 0:
                        scenes.add(scene)
                if (npc := source.get("m_EnterNpcDataID", -1)) > 0:
                    actors.add(npc)
    return actors, scenes


def comparison_columns(root, schema, table, required):
    """Find every shared scalar numeric field and preserve required identity columns.

    Compare the union of columns present in the mounted locales so no localized
    update can silently drop a field from verification.
    """
    columns = set()
    for path in sorted((root / "UpdateResPackage/ResData").glob(f"*/Table/{table}_JD.txt")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            columns.update(next(csv.reader(stream, delimiter="\t"), ()))
    shared = [
        field[2:]
        for kind, field in table_fields(schema, table)
        if kind in ("int", "long", "short", "sbyte", "bool", "float") and field != "m_Id" and field[2:] in columns
    ]
    return tuple(dict.fromkeys((*required, *shared)))


def indexed_evidence(root, schema, points, tables, check_ground):
    """Index current confirmed attributes and offline positions without spawning actors."""
    npc_ids, scene_ids = referenced_entities(points, tables)
    placements = source_placements(tables["SceneNpc"], npc_ids)
    scene_ids.update(scene for values in placements.values() for scene in values)
    fields = {
        "NpcAttr": comparison_columns(root, schema, "NpcAttr", COMMON_ACTOR),
        "SceneClass": comparison_columns(root, schema, "SceneClass", COMMON_SCENE),
        "CopyScene": comparison_columns(root, schema, "CopyScene", COMMON_COPY),
    }
    snapshot_columns = {
        "NpcAttr": tuple(dict.fromkeys((*fields["NpcAttr"], *NPC_FIELDS, "AttackFlyDistance", "DialogRadius"))),
        "SceneClass": tuple(dict.fromkeys((*fields["SceneClass"], "IsBanDamage"))),
    }
    actor_rows, actor_conflicts = current_fields(root, "NpcAttr", npc_ids, snapshot_columns["NpcAttr"])
    scene_rows, scene_conflicts = current_fields(root, "SceneClass", scene_ids, snapshot_columns["SceneClass"])
    actors = {
        key: actor_evidence(tables["NpcAttr"].get(key), actor_rows.get(key), fields["NpcAttr"])
        for key in sorted(npc_ids)
    }
    scenes = {
        key: scene_evidence(tables["SceneClass"].get(key), scene_rows.get(key), fields["SceneClass"])
        for key in sorted(scene_ids)
    }
    for key in actor_conflicts:
        actors[key]["comparison"] = "localized_conflict"
    for key in scene_conflicts:
        scenes[key]["comparison"] = "localized_conflict"
    for evidence, rows in ((actors, actor_rows), (scenes, scene_rows)):
        for key, record in evidence.items():
            if record["comparison"] == "exact":
                record["snapshot_sha256"] = reference_snapshot(rows[key])
    templates = {
        row["attributes"]["CopySceneID"]
        for row in scenes.values()
        if row.get("attributes", {}).get("CopySceneID", 0) > 0
    }
    copy_rows, copy_conflicts = current_fields(root, "CopyScene", templates, (*fields["CopyScene"], "ScriptID"))
    copies = {
        key: copy_evidence(tables["CopyScene"].get(key), copy_rows.get(key), fields["CopyScene"])
        for key in sorted(templates)
    }
    for key in copy_conflicts:
        copies[key]["comparison"] = "localized_conflict"
    if check_ground:
        ground_placements(root, placements, scenes)
    return {
        "comparison_columns": fields,
        "snapshot_columns": snapshot_columns,
        "actors": actors,
        "scenes": scenes,
        "copies": copies,
        "placements": placements,
        "world_key_candidates": world_key_candidates(tables["WorldMonster"], tables["WorldMonsterPos"], npc_ids),
    }


def shared_copy_targets(server, client, actors, graph):
    """Group verified destination hints without claiming a spawn or a server reward.

    Args:
        server: Numeric server mission reviews.
        client: Separate reviews of client-only visits to instances.
        actors: Combat actor evidence from the matching resource build.
        graph: Mounted transition columns and client ownership by mission.

    Returns:
        Copy callback and combat actor pairs spanning multiple server missions.
        A client step must have an unambiguous ordinary server continuation.
    """
    incoming = predecessor_links(graph, graph.keys())
    groups = defaultdict(list)
    for key, row in sorted((server | client).items()):
        local, edges, _ = graph[key]
        if local != (key in client):
            raise ValueError(f"Inconsistent copy ownership for {key}")
        owner = key
        if local:
            owner = edges.get("NextMisID0")
            if len(edges) != 1 or owner not in graph or graph[owner][0] or incoming.get(owner) != {key: ["NextMisID0"]}:
                continue
        for slot in row.get("slots", []):
            if (
                slot.get("target_scene_relation") != "destination"
                or slot.get("scene_comparison") != "exact"
                or slot.get("copy_comparison") != "exact"
            ):
                continue
            script = slot["mounted_copy_script_id"]
            npc = slot["mounted_target"]["npc_id"]
            actor = actors.get(npc, {})
            if (
                not script
                or script < 1
                or actor.get("comparison") != "exact"
                or actor["attributes"].get("CombatNPC") != 1
            ):
                continue
            groups[npc, script].append(
                dict(step_id=key, scene_id=slot["destination_scene"], slot=slot["index"], server_id=owner)
            )
    return [
        dict(actor_id=npc, copy_script_id=script, members=members)
        for (npc, script), members in sorted(groups.items())
        if len({member["server_id"] for member in members}) > 1
    ]


def review_missions(ids, exact, points, conflicts, counts, package, tables, indices, geometry):
    """Review numeric targets for an authored package or a separate set of client copy steps."""
    records = {}
    for key in sorted(ids):
        goal = package.goals[key] if package is not None else None
        pending = package.pending.get(key) if package is not None else None
        record = {
            "mission_id": key,
            "goal": goal.kind if goal else None,
            "base_reference": exact[key],
            "package_status": "client_only" if package is None else "pending" if pending is not None else "configured",
        }
        records[key] = record
        if pending is not None:
            record.update(
                compiler_reason=pending["reason"],
                entry_blocked=pending["dependency"].get("blocked"),
                parents=pending["dependency"]["parents"],
                compiler_geometry=geometry.get(str(key), {}).get("reason"),
            )
        if exact[key]["comparison"] != "exact":
            record["reason"] = "base_reference_not_verified"
            continue
        base = tables["MisBase"][key]
        logic = base["m_LogicType"]
        record.update(type_pair=[base["m_MisType"], logic], limit_id=base["m_LimitID"], logic_ids=base["m_LogicID"])
        if logic not in DIRECT and logic not in COPY:
            record["reason"] = "unsupported_logic"
            continue
        if key not in points:
            record["reason"] = "localized_contact_conflict" if key in conflicts else "missing_current_contacts"
            continue
        point = points[key]
        contacts = {
            name: matching_contact(contact, indices["actors"], indices["placements"])
            for name, contact in point["contacts"].items()
        }
        controls = point["controls"]
        record["event"] = event_evidence(controls["EventTriggerID"], tables)
        if logic in DIRECT:
            if goal is None:
                raise ValueError(f"Expected a client copy step for {key}")
            record.update(
                review_direct(base, point | {"contacts": contacts}, counts.get(key), goal.counts, tables, indices)
            )
            if key not in counts:
                record["quantity"]["display_status"] = "absent"
            elif counts[key] is None:
                record["quantity"]["display_status"] = "ambiguous"
            else:
                record["quantity"]["display_status"] = "displayed"
        else:
            name = COPY[logic]
            record.update(
                source_table=name,
                controls=controls,
                contacts=contacts,
                display_counts=counts.get(key),
                authored_counts=goal.counts if goal else None,
                slots=[
                    review_copy_slot(
                        index,
                        ref,
                        tables[name].get(ref),
                        point["targets"][index],
                        contacts,
                        indices,
                    )
                    for index, ref in enumerate(base["m_LogicID"])
                    if ref > 0
                ],
            )
            record["reason"] = "copy_reference_not_enemy_binding"
    return records


def summarize(ids, references, records):
    """Aggregate mission-level and slot-level evidence without counting one as the other."""
    base, sources, relations, actors, copies, blockers, current, quantities, populations = (Counter() for _ in range(9))
    direct_groups = defaultdict(list)
    copy_checks = Counter()
    candidates = []
    for key in sorted(ids):
        base[references[key]["comparison"]] += 1
        row = records.get(key)
        if row is None:
            continue
        sources[row.get("source_table", row.get("reason", "unknown"))] += 1
        if row.get("source_table") in {name for name, _ in DIRECT.values()}:
            relations[row["reference_agreement"]] += 1
            actors.update(slot["actor_kind"] for slot in row["slots"])
            blockers.update(row["static_review_blockers"])
            current[row.get("compiler_reason", "configured")] += 1
            quantities[row["quantity"]["agreement"]] += 1
            populations[row["population"]] += 1
            if row["population"] in ("displayed_quota_grounded", "repeatable_defeats_required"):
                group = f"{row['population']}/{row['handoff_mode']}"
                direct_groups[group].append(key)
            if row["counter_hint"]:
                direct_groups["script_counter_hint"].append(key)
            if row["eligible_for_navigation_review"]:
                candidates.append(key)
        elif row.get("source_table") in COPY.values():
            for slot in row["slots"]:
                copies[slot.get("target_scene_relation", slot["reason"])] += 1
                if slot.get("scene_comparison") == slot.get("copy_comparison") == "exact":
                    copy_checks["scene_and_template_exact"] += 1
                if slot.get("entry_matches"):
                    copy_checks["typed_entry_matches_dictionary"] += 1
                if slot.get("dictionary_actor_placements_in_destination", 0) and slot.get("dictionary_actor_kind") in (
                    "ordinary_neutral",
                    "elite",
                    "boss",
                    "other_combat",
                ):
                    copy_checks["dictionary_combat_actor_in_destination"] += 1
    return {
        "missions": len(ids),
        "base_reference": base,
        "source_tables_or_missing_evidence": sources,
        "direct_mission_reference_agreement": relations,
        "direct_target_slots_actor_kind": actors,
        "direct_quantity_agreement": quantities,
        "direct_population": populations,
        "direct_groups_with_evidence": dict(direct_groups),
        "copy_slot_target_scene_relation": copies,
        "copy_slot_secondary_checks": copy_checks,
        "direct_mission_static_blockers": blockers,
        "direct_mission_compiler_status": current,
        "eligible_for_navigation_review": candidates,
    }


def audit(apk, schema, root, baseline, package_dir, *, check_ground=False):
    """Review every matching source reference in a package without changing its content.

    Args:
        apk: Local binary source for the numeric tables.
        schema: Matching numeric table declarations, supplied outside the repository.
        root: Mounted resource catalog for the current package.
        baseline: Saved complete missing-mission IDs before author decisions.
        package_dir: Saved package directory containing batch, balance and post-load audit.
        check_ground: Verify the actual offline SceneNpc positions against mounted POLE.

    Returns:
        Numeric source evidence, independent per-mission diagnostics and aggregate scopes.

    Raises:
        ValueError: The selected worklist or package coverage does not match.
    """
    ids = {row["mission_id"] for row in json.loads(baseline.read_text())["missions"]}
    package = read_package(package_dir)
    if ids != package.active | package.remaining or package.selected != package.active:
        raise ValueError("Package coverage differs from baseline")
    decoded = load_tables(apk, schema, TABLES)
    tables = {name: rows for name, (rows, _) in decoded.items()}
    graph = read_mission_links(root)
    clients = {key for key, (client, _, pair) in graph.items() if client and pair[1] in COPY}
    mounted = mounted_rows(root, schema, ids | clients)
    exact = {key: checked_reference(key, tables["MisBase"], mounted, graph) for key in ids | clients}
    selected = {
        key
        for key in ids
        if package.goals[key].kind in COMBAT_KINDS or graph.get(key, (False, {}, (None, None)))[2][1] in DIRECT | COPY
    }
    resolved = {
        key
        for key in selected | clients
        if exact[key]["comparison"] == "exact" and tables["MisBase"][key]["m_LogicType"] in DIRECT | COPY
    }
    points, conflicts = mission_points(root, resolved)
    indices = indexed_evidence(root, schema, points, tables, check_ground)
    counts = progress_counts(root, resolved)
    geometry = json.loads((package_dir / "batch.json").read_text()).get("open_defeats", {})
    records = review_missions(selected, exact, points, conflicts, counts, package, tables, indices, geometry)
    client_copies = review_missions(clients, exact, points, conflicts, counts, None, tables, indices, {})
    entity_summary = {
        name: Counter(row["comparison"] for row in indices[name].values()) for name in ("actors", "scenes", "copies")
    }
    return {
        "entity_summary": entity_summary,
        "mode": "offline_review",
        "tables": {name: meta for name, (_, meta) in decoded.items()},
        "ground_check_requested": check_ground,
        "base_reference_columns": sorted(next(iter(mounted.values()), {})),
        "baseline": summarize(ids, exact, records),
        "configured": summarize(package.active, exact, records),
        "pending": summarize(package.remaining, exact, records),
        "missions": records,
        "client_copies": client_copies,
        "shared_copy_targets": shared_copy_targets(records, client_copies, indices["actors"], graph),
        **indices,
    }


def main():
    """Write deterministic numeric JSON to stdout without publishing offers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--schema", type=Path, required=True, help="Matching schema metadata file, or - for stdin")
    parser.add_argument("--catalog-root", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument(
        "--check-ground", action="store_true", help="Review exact offline positions on mounted POLE terrain"
    )
    args = parser.parse_args()
    report = audit(
        args.apk,
        sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig"),
        args.catalog_root,
        args.baseline,
        args.package,
        check_ground=args.check_ground,
    )
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
