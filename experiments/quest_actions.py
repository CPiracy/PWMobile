"""Audit numeric MisAction evidence independently of mission admission."""

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path

from pwm.config.mission_catalog import predecessor_links, progress_counts, read_mission_links

_BASE_FIELDS = (
    "LimitID",
    "BonusID",
    "LogicID0",
    "LogicID1",
    "LogicID2",
    "ScriptID",
    "EventTriggerID",
    "AutoAccept",
    "AutoAcceptTrigerType",
    "AutoComit",
    "IsCanAbandon",
)
_CONTACTS = (("Acept", ""), ("Comit", ""), *(("Tar", str(index)) for index in range(3)))
_CONTACT_IDS = tuple(
    field
    for prefix, suffix in _CONTACTS
    for field in (
        f"{prefix}NpcSceneID{suffix}",
        f"{prefix}NpcDataID{suffix}",
        f"{prefix}{'PosIsFly' if prefix == 'Tar' else 'IsFly'}{suffix}",
    )
)
_CONTACT_POSITIONS = tuple(f"{prefix}Pos{axis}{suffix}" for prefix, suffix in _CONTACTS for axis in "XYZ")
_DICTIONARY_FIELDS = (
    "UsableItemID",
    "UnhideNpcDataID",
    "IsAutoSearch",
    "AutoBattleAfterSearch",
    "IsAutoPickUp",
    "PrepareAutoPickupTime",
    "SkipAcceptUI",
    "SkipComitUI",
    "InUnAceptList",
    "SearchMove",
    "ShowPermanentEffect",
)
_ACTION_IDS = (
    "ItemDataID",
    "ItemCount",
    "IsDelAbandon",
    "TarSceneID",
    "TarIndex",
    "FlyState",
    "ActionIdPlayer",
    "ActionIdNpc",
    "EffectIdPlayer",
    "EffectIdNpc",
    "SoundIndex",
    "PaoNpcLastTime",
    "CameraRockId",
    "WorldDarkId",
    "ActionId",
    "EffectId",
    "SoundId",
)
_ACTION_FLOATS = ("TarPosX", "TarPosY", "TarPosZ", "TarPosRadius", "ActionTime", "EffectYPos")
_EFFECT_FIELDS = ("EffectIdPlayer", "EffectIdNpc", "EffectId", "SoundIndex", "SoundId", "CameraRockId", "WorldDarkId")


def _numeric_table(root, table, keys, integers, *, decimals=(), presence=()):
    """Read selected numeric fields once in each available table locale.

    This audit preserves independently valid rows when another selected row is
    missing, malformed or disagrees across locales. Presence fields expose
    only whether a nonempty value exists; their original content is discarded.

    Args:
        root: Mounted numeric resource directory.
        table: JD table name without its suffix.
        keys: Selected numeric row IDs.
        integers: Required integer columns.
        decimals: Required finite numeric columns.
        presence: Required columns represented only by a boolean presence flag.

    Returns:
        Agreed rows, reasons for unresolved rows and all observed selected IDs.
    """
    if not keys:
        return {}, {}, set()
    paths = sorted((root / "UpdateResPackage/ResData").glob(f"*/Table/{table}_JD.txt"))
    if not paths:
        return {}, dict.fromkeys(keys, "missing_table"), set()
    records, errors, observed, sightings = {}, {}, set(), Counter()
    invalid_schema = False
    columns = ("Id", *integers, *decimals, *presence)
    for path in paths:
        seen = set()
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            schema_ok = all((reader.fieldnames or []).count(field) == 1 for field in columns)
            invalid_schema |= not schema_ok
            for row in reader:
                identifier = row.get("Id") or ""
                if not identifier.isdecimal() or (key := int(identifier)) not in keys:
                    continue
                observed.add(key)
                if key in seen:
                    errors[key] = "duplicate_row"
                    continue
                seen.add(key)
                if not schema_ok:
                    continue
                try:
                    if None in row or any(row[field] is None for field in columns):
                        raise ValueError
                    values = {field: int(row[field]) for field in integers}
                    values.update({field: float(row[field]) for field in decimals})
                    values.update({field: row[field] != "" for field in presence})
                    if not all(math.isfinite(values[field]) for field in decimals):
                        raise ValueError
                except (ValueError, OverflowError):
                    errors.setdefault(key, "invalid_row")
                    continue
                if records.setdefault(key, values) != values:
                    errors.setdefault(key, "locale_conflict")
        sightings.update(seen)
    for key in keys:
        if invalid_schema:
            errors[key] = "invalid_schema"
        elif key not in observed:
            errors[key] = "missing_row"
        elif sightings[key] != len(paths):
            errors.setdefault(key, "locale_missing")
    return {key: row for key, row in records.items() if key not in errors}, errors, observed


def _positive(value):
    """Return a positive catalog reference or no reference."""
    return value if value > 0 else None


def _contact(row, prefix, suffix=""):
    """Convert one agreed numeric mission contact into a diagnostic record.

    Args:
        row: Agreed mission dictionary values or None when unresolved.
        prefix: Acceptance, report or target field prefix.
        suffix: Optional target slot number.

    Returns:
        Scene, NPC, coordinates and authored flight state, or None.
    """
    if row is None:
        return None
    point = [row[f"{prefix}Pos{axis}{suffix}"] for axis in "XYZ"]
    return dict(
        scene_class=_positive(row[f"{prefix}NpcSceneID{suffix}"]),
        npc=_positive(row[f"{prefix}NpcDataID{suffix}"]),
        position=point if point not in ([-1, -1, -1], [0, 0, 0]) else None,
        flight=row[f"{prefix}{'PosIsFly' if prefix == 'Tar' else 'IsFly'}{suffix}"],
    )


def _scene_kind(scene):
    """Classify a numeric scene as public, private, special or unresolved."""
    if scene is None:
        return None
    if scene["Type"] in (0, 1) and scene["CopySceneID"] <= 0:
        return "public"
    if scene["Type"] == 2 and scene["CopySceneID"] > 0:
        return "private"
    return "special"


def _action_requirements(action):
    """Identify extra interaction behavior without interpreting action IDs.

    Args:
        action: Agreed MisAction numeric values and text presence flags.

    Returns:
        Independent reasons requiring a separate execution review.
    """
    conditions = {
        "action_item": action["ItemDataID"] != -1 or action["ItemCount"] != 0 or action["IsDelAbandon"] != 0,
        "action_command": action["ActionId"] != -1,
        "action_effect": any(action[field] != -1 for field in _EFFECT_FIELDS) or action["EffectYPos"] != 0,
        "action_balloon": action["PaoPlayer"] or action["PaoNpc"] or action["PaoNpcLastTime"] != 0,
        "animation_unreviewed": (action["ActionIdPlayer"], action["ActionIdNpc"]) != (142, 142),
        "action_fractional_duration": not action["ActionTime"].is_integer(),
    }
    return [reason for reason, active in conditions.items() if active]


def _slot(index, logic, kind, dictionary, dictionary_error, actions, action_errors, scenes, npcs):
    """Compare a referenced numeric action against its exact dictionary slot.

    Args:
        index: Zero-based LogicID slot.
        logic: Numeric reference to a potential MisAction row.
        kind: Mounted mission logic type.
        dictionary: Agreed mission dictionary values or None.
        dictionary_error: Unresolved dictionary reason, if any.
        actions: Agreed action definitions by ID.
        action_errors: Unresolved action reasons by ID.
        scenes: Agreed referenced scene types.
        npcs: Agreed referenced NPC attributes.

    Returns:
        Binding evidence, target form, numeric action and independent reasons.
    """
    target = _contact(dictionary, "Tar", str(index))
    action = actions.get(logic)
    scene_kind = _scene_kind(scenes.get(target["scene_class"]) if target else None)
    npc = npcs.get(target["npc"]) if target else None
    valid_position = (
        target is not None
        and target["scene_class"] is not None
        and target["position"] is not None
        and -1 not in target["position"]
    )
    valid_target = valid_position and target["flight"] in (0, 1)
    action_position = [action[f"TarPos{axis}"] for axis in "XYZ"] if action else None
    action_located = action is not None and action["TarSceneID"] > 0 and -1 not in action_position
    same_scene = action["TarSceneID"] == target["scene_class"] if action and target else None
    same_position = action_position == target["position"] if action and target else None
    same_flight = action["FlyState"] == target["flight"] if action and target else None
    target_source = (
        "dictionary_match"
        if valid_target and same_scene and same_position and same_flight
        else "dictionary_position"
        if valid_position and same_scene and same_position
        else "action_only"
        if not valid_position and action_located
        else "conflicting"
        if valid_position and action_located
        else "unresolved"
    )
    form = (
        f"{'flight' if target['flight'] else 'ground'}_{'npc' if target['npc'] else 'area'}"
        if valid_target
        else "unresolved"
    )
    binding = []
    if dictionary_error:
        binding.append(f"dictionary_{dictionary_error}")
    elif not valid_position:
        binding.append("missing_target")
    elif not valid_target:
        binding.append("target_flight_unverified")
    if action is None:
        binding.append(f"action_{action_errors.get(logic, 'missing_row')}")
    else:
        if action["TarPosRadius"] <= 0:
            binding.append("action_invalid_radius")
        if not 0 <= action["ActionTime"] < 2**31:
            binding.append("action_invalid_duration")
        if action["TarIndex"] != -1:
            binding.append("action_indexed_target")
        if valid_position:
            if not same_scene:
                binding.append("action_scene_mismatch")
            if not same_position:
                binding.append("action_position_mismatch")
            if not same_flight:
                binding.append("action_flight_mismatch")
    requirements = _action_requirements(action) if action else []
    if valid_target:
        if target["flight"]:
            requirements.append("flight_target")
        if target["npc"] is None and dictionary[f"TarNpcDataID{index}"] != -1:
            requirements.append("target_npc_sentinel")
        if scene_kind is None:
            requirements.append("scene_unverified")
        elif scene_kind == "special":
            requirements.append("special_scene")
        if target["npc"] and npc is None:
            requirements.append("npc_unverified")
        elif npc and npc["ScriptID"] > 0:
            requirements.append("npc_script_required")
    return dict(
        index=index,
        logic_id=logic,
        status="blocked" if binding else "confirmed" if kind == 14 else "reference_only",
        form=form,
        target=target,
        target_source=target_source,
        same_scene=same_scene,
        same_position=same_position,
        same_flight=same_flight,
        scene_kind=scene_kind,
        npc_attributes=npc,
        action=action,
        radius=action["TarPosRadius"] if action else None,
        seconds=(int(action["ActionTime"]) if action["ActionTime"].is_integer() else action["ActionTime"])
        if action
        else None,
        reasons=[*binding, *requirements],
    )


def _direct_bridge(key, catalog, incoming):
    """Recognize a graph-only linear server-to-client-to-server route.

    Args:
        key: Client mission being reviewed.
        catalog: Validated mission graph.
        incoming: Mounted predecessor links for selected missions.

    Returns:
        Parent and child server IDs for one primary link on either side, or None.
    """
    client, links, _ = catalog[key]
    parents = incoming[key]
    if not client or links.keys() != {"NextMisID0"} or len(parents) != 1:
        return None
    parent = next(iter(parents))
    child = links["NextMisID0"]
    if (
        child not in catalog
        or catalog[child][0]
        or catalog[parent][0]
        or catalog[parent][1] != {"NextMisID0": key}
        or incoming.get(child) != {key: ["NextMisID0"]}
    ):
        return None
    return dict(parent=parent, child=child)


def _mission_requirements(base, dictionary, counts, logic_ids):
    """Identify requirements outside the referenced action definition.

    Args:
        base: Agreed mission admission fields.
        dictionary: Agreed numeric mission dictionary or None.
        counts: Agreed displayed objective totals or None.
        logic_ids: Ordered active LogicID references.

    Returns:
        Independent mission-level requirements and unresolved progress reasons.
    """
    reasons = []
    if base["ScriptID"] > 0:
        reasons.append("script_required")
    if base["EventTriggerID"] > 0:
        reasons.append("event_required")
    if counts != [1] * len(logic_ids):
        reasons.append("progress_unverified")
    if dictionary:
        conditions = {
            "item_required": dictionary["UsableItemID"] > 0,
            "unhide_npc": dictionary["UnhideNpcDataID"] > 0,
            "auto_search": dictionary["IsAutoSearch"] != 0,
            "auto_battle": dictionary["AutoBattleAfterSearch"] != 0,
            "auto_pickup": dictionary["IsAutoPickUp"] != 0 or dictionary["PrepareAutoPickupTime"] != 0,
            "permanent_effect": dictionary["ShowPermanentEffect"] != 0,
        }
        reasons.extend(reason for reason, active in conditions.items() if active)
    return reasons


def _mission_record(
    key,
    catalog,
    base,
    base_errors,
    dictionaries,
    dictionary_errors,
    counts,
    actions,
    action_errors,
    observed_actions,
    scenes,
    npcs,
    incoming,
):
    """Assemble an action audit for one known mission without admitting it.

    Args:
        key: Selected mission ID.
        catalog: Verified mounted quest graph.
        base: Agreed numeric mission references.
        base_errors: Unresolved mission reference reasons.
        dictionaries: Agreed mission targets and condition flags.
        dictionary_errors: Unresolved dictionary row reasons.
        counts: Numeric objective totals by mission ID.
        actions: Agreed numeric action definitions.
        action_errors: Unresolved action row reasons.
        observed_actions: Numeric IDs present in any available MisAction table.
        scenes: Agreed scene type metadata.
        npcs: Agreed target NPC metadata.
        incoming: Mounted predecessor links.

    Returns:
        Independent evidence, mechanism requirements and binding status.
    """
    client, links, pair = catalog[key]
    record = dict(
        client=client,
        type=list(pair),
        parents=sorted(incoming[key]),
        children=dict(links),
        direct_bridge=_direct_bridge(key, catalog, incoming),
        status="blocked",
        form="unresolved",
        logic_ids=[],
        slot_count=0,
        slots=[],
        plain_action=False,
        known_area_action=False,
    )
    row = base.get(key)
    if row is None:
        reasons = [f"base_{base_errors.get(key, 'missing_row')}"]
        return record | dict(reason=reasons[0], reasons=reasons)
    dictionary = dictionaries.get(key)
    active = [(index, row[f"LogicID{index}"]) for index in range(3) if row[f"LogicID{index}"] > 0]
    logic_ids = [logic for _, logic in active]
    slots = [
        _slot(index, logic, pair[1], dictionary, dictionary_errors.get(key), actions, action_errors, scenes, npcs)
        for index, logic in active
        if pair[1] == 14 or logic in observed_actions
    ]
    logic_errors = []
    if not active:
        logic_errors.append("missing_logic")
    if [index for index, _ in active] != list(range(len(active))):
        logic_errors.append("logic_gap")
    if len(set(logic_ids)) != len(logic_ids):
        logic_errors.append("duplicate_logic")
    if pair[1] == 14:
        status = "blocked" if logic_errors or any(slot["status"] != "confirmed" for slot in slots) else "confirmed"
    else:
        status = "reference_only" if slots else "no_reference"
        logic_errors.insert(0, "other_logic_type" if slots else "no_action_reference")
    reasons = [*logic_errors, *_mission_requirements(row, dictionary, counts.get(key), logic_ids)]
    reasons.extend(reason for slot in slots for reason in slot["reasons"])
    if pair[1] == 14 and len(active) > 1 and status == "confirmed":
        targets = [
            (slot["target"]["scene_class"], slot["target"]["npc"], tuple(slot["target"]["position"])) for slot in slots
        ]
        if len(set(targets)) != len(targets):
            reasons.append("duplicate_targets")
    reasons = list(dict.fromkeys(reasons))
    forms = {slot["form"] for slot in slots}
    form = next(iter(forms)) if len(forms) == 1 else "mixed" if forms else "unresolved"
    plain = status == "confirmed" and not (set(reasons) - {"animation_unreviewed"})
    known_area = (
        plain
        and form == "ground_area"
        and "animation_unreviewed" not in reasons
        and {slot["scene_kind"] for slot in slots} == {"public"}
        and len({slot["target"]["scene_class"] for slot in slots}) == 1
    )
    return record | dict(
        status=status,
        form=form,
        logic_ids=logic_ids,
        slot_count=len(active),
        slots=slots,
        counts=counts.get(key),
        limit_id=_positive(row["LimitID"]),
        bonus_id=_positive(row["BonusID"]),
        script_id=_positive(row["ScriptID"]),
        event_id=_positive(row["EventTriggerID"]),
        auto_accept=row["AutoAccept"],
        accept_trigger=row["AutoAcceptTrigerType"],
        auto_commit=row["AutoComit"],
        can_abandon=row["IsCanAbandon"],
        giver=_contact(dictionary, "Acept"),
        report=_contact(dictionary, "Comit"),
        used_item_id=_positive(dictionary["UsableItemID"]) if dictionary else None,
        dictionary_flags={field: dictionary[field] for field in _DICTIONARY_FIELDS} if dictionary else None,
        plain_action=plain,
        known_area_action=known_area,
        reason=reasons[0] if reasons else None,
        reasons=reasons,
    )


def review_actions(root, ids=None, *, catalog=None):
    """Review mounted MisAction references without configuring any mission.

    Type 14 identifies action objectives. Other mission logic types may share
    numeric references with MisAction, so their records remain reference-only.
    Binding confirmation, presentation or script requirements, and graph-only
    bridges are independent. No scene execution, route admission or asset is
    inferred from a table match.

    Args:
        root: Mounted numeric resource root.
        ids: Optional mission IDs. By default include type 14 and observed action references.
        catalog: Optional validated mission graph indexed by mission ID.

    Returns:
        Diagnostic records keyed by mission ID, including all explicitly requested IDs.
    """
    requested = None if ids is None else set(ids)
    if requested == set():
        return {}
    catalog = read_mission_links(root) if catalog is None else catalog
    selected = set(catalog) if requested is None else requested & catalog.keys()
    base, base_errors, _ = _numeric_table(root, "MisBase", selected, _BASE_FIELDS)
    logic_ids = {row[f"LogicID{index}"] for row in base.values() for index in range(3) if row[f"LogicID{index}"] > 0}
    actions, action_errors, observed_actions = _numeric_table(
        root,
        "MisAction",
        logic_ids,
        _ACTION_IDS,
        decimals=_ACTION_FLOATS,
        presence=("PaoPlayer", "PaoNpc"),
    )
    if requested is None:
        selected = {
            key
            for key in selected
            if catalog[key][2][1] == 14
            or any(base.get(key, {}).get(f"LogicID{index}") in observed_actions for index in range(3))
        }
    dictionaries, dictionary_errors, _ = _numeric_table(
        root,
        "MisDictionary",
        selected,
        (*_CONTACT_IDS, *_DICTIONARY_FIELDS),
        decimals=_CONTACT_POSITIONS,
    )
    try:
        counts = progress_counts(root, selected - dictionary_errors.keys())
    except ValueError:
        counts = {}
    scene_ids = {
        row[field] for row in dictionaries.values() for field in _CONTACT_IDS if "SceneID" in field and row[field] > 0
    }
    scene_ids.update(row["TarSceneID"] for row in actions.values() if row["TarSceneID"] > 0)
    npc_ids = {
        row[f"TarNpcDataID{index}"]
        for row in dictionaries.values()
        for index in range(3)
        if row[f"TarNpcDataID{index}"] > 0
    }
    scenes, _, _ = _numeric_table(root, "SceneClass", scene_ids, ("Type", "CopySceneID"))
    npcs, _, _ = _numeric_table(
        root, "NpcAttr", npc_ids, ("NpcType", "ScriptID", "CombatNPC"), decimals=("DialogRadius",)
    )
    incoming_ids = selected | {child for key in selected for child in catalog[key][1].values() if child in catalog}
    incoming = predecessor_links(catalog, incoming_ids)
    result = {
        key: _mission_record(
            key,
            catalog,
            base,
            base_errors,
            dictionaries,
            dictionary_errors,
            counts,
            actions,
            action_errors,
            observed_actions,
            scenes,
            npcs,
            incoming,
        )
        for key in sorted(selected)
    }
    for key in sorted((requested or set()) - selected):
        result[key] = dict(
            status="unknown",
            reason="unknown_mission",
            reasons=["unknown_mission"],
            slots=[],
            slot_count=0,
            plain_action=False,
            known_area_action=False,
        )
    return result


def summarize_actions(records):
    """Aggregate numeric action evidence without treating references as admitted content.

    Args:
        records: Output from review_actions indexed by mission ID.

    Returns:
        Mission counts by source type, binding status and type-14 action form.
    """
    recognized = [record for record in records.values() if "type" in record]
    type14 = [record for record in recognized if record["type"][1] == 14]
    slots = [slot for record in type14 for slot in record["slots"] if slot["action"] is not None]
    type_groups = Counter(
        f"{'client' if record['client'] else 'server'}:{record['type'][0]}:{record['type'][1]}" for record in recognized
    )
    groups = {}
    for record in recognized:
        group_key = (record["client"], tuple(record["type"]), record["form"], record["slot_count"])
        group = groups.setdefault(group_key, Counter())
        group.update(
            missions=1,
            confirmed=int(record["status"] == "confirmed"),
            plain_actions=int(record["plain_action"]),
            known_area_actions=int(record["known_area_action"]),
        )
    references = [record for record in recognized if record["status"] == "reference_only"]
    return dict(
        missions=len(records),
        statuses=dict(Counter(record["status"] for record in records.values())),
        types=dict(type_groups),
        groups=[
            dict(client=client, type=list(pair), form=form, slot_count=count, **groups[(client, pair, form, count)])
            for client, pair, form, count in sorted(groups)
        ],
        reference_only=dict(
            missions=len(references),
            client=sum(record["client"] for record in references),
            server=sum(not record["client"] for record in references),
            matched_slots=sum(slot["status"] == "reference_only" for record in references for slot in record["slots"]),
        ),
        type14=dict(
            missions=len(type14),
            statuses=dict(Counter(record["status"] for record in type14)),
            forms=dict(Counter(record["form"] for record in type14)),
            slot_counts=dict(Counter(str(record["slot_count"]) for record in type14)),
            plain_actions=sum(record["plain_action"] for record in type14),
            known_area_actions=sum(record["known_area_action"] for record in type14),
            direct_bridges=sum(record["direct_bridge"] is not None for record in type14),
            known_area_bridges=sum(
                record["known_area_action"] and record["direct_bridge"] is not None for record in type14
            ),
            plain_forms=dict(Counter(record["form"] for record in type14 if record["plain_action"])),
            target_sources=dict(Counter(slot["target_source"] for slot in slots)),
            reasons=dict(Counter(reason for record in type14 for reason in record["reasons"])),
            radii=dict(Counter(str(slot["radius"]) for slot in slots)),
            seconds=dict(Counter(str(slot["seconds"]) for slot in slots)),
            scene_kinds=dict(Counter(str(slot["scene_kind"]) for slot in slots)),
            action_ids=dict(Counter(str(slot["action"]["ActionId"]) for slot in slots)),
            animations=dict(
                Counter(f"{slot['action']['ActionIdPlayer']}:{slot['action']['ActionIdNpc']}" for slot in slots)
            ),
        ),
    )


def main(argv=None):
    """Write the mounted action inventory and optional numeric source records.

    Args:
        argv: Command arguments, defaulting to the current process arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-root", type=Path, required=True, help="Mounted quest resource root")
    parser.add_argument("--details", action="store_true", help="Include per-mission action slots and rejection reasons")
    args = parser.parse_args(argv)
    try:
        records = review_actions(args.catalog_root)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    result = {"summary": summarize_actions(records)}
    if args.details:
        result["records"] = records
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
