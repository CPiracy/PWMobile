"""Verify mounted sequential NPC exchange routes and their independent variants."""

import csv
import math

from pwm.config.mission_catalog import localized_rows, predecessor_links, progress_counts, read_mission_links
from pwm.config.mission_dialogues import dialogue_line_groups, dialogue_membership, mail_signals

_BASE_CONDITIONS = (
    "BonusID",
    "ScriptID",
    "LogicID1",
    "LogicID2",
    "EventTriggerID",
    "IsCanAskHelp",
    "IsFriendMis",
    "RealMisId",
    "ChapterID",
    "MisGuideId",
    "MissionTrackType",
    "AddSpeedBuff",
    *(f"MisStateNeedMove{index}" for index in range(1, 5)),
)
_BASE_FIELDS = (
    "SubMisType",
    "StatisticsID",
    "LogicID0",
    "LimitID",
    "AutoAccept",
    "AutoAcceptTrigerType",
    "AutoComit",
    "IsCanAbandon",
    *_BASE_CONDITIONS,
)
_CONTACT_FIELDS = tuple(
    f"{prefix}{field}" for prefix in ("Acept", "Comit") for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
)
_TARGET_FIELDS = tuple(
    f"Tar{field}{index}" for index in range(3) for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
)
_DICTIONARY_CONDITIONS = (
    "UsableItemID",
    "UnhideNpcDataID",
    "TipsId",
    "AceptSoundID",
    "ComitSoundID",
    "OptSoundID",
    "SkipAcceptUI",
    "SkipComitUI",
    "SearchMove",
    "InUnAceptList",
    "IsAutoPickUp",
    "PrepareAutoPickupTime",
    "ShowPermanentEffect",
    "AceptIsFly",
    "ComitIsFly",
    *(f"TarPosIsFly{index}" for index in range(3)),
)
_GROUP_FIELDS = ("AceptDesc", "ComitDesc", "OptDesc")
_ACTOR_FIELDS = (
    "DialogRadius",
    "NpcType",
    "ForceId",
    "CombatNPC",
    "IsBoss",
    "ScriptID",
    "SkillstrategyIndex",
    "MissionNpcFlag",
)
_LINE_FIELDS = ("GroupID", "CameraType", "LifeTime", "SoundID", "EffectID", "AnimID", "IsBlank")

_PAPERCLIP_ITEMS = (*range(70011, 70020), 70030)
_PAPERCLIP_CONTACTS = (
    (6, 3400),
    (6, 11200),
    (6, 9014),
    (91, 5695),
    (11, 11084),
    (93, 5418),
    (38, 5671),
    (592, 22509),
    (93, 5427),
    (93, 5426),
)


def _chain(root, members, catalog, incoming):
    """Follow only unconditional, unique successor links from an actual root."""
    chain = []
    current = root
    while current is not None:
        if current not in members or current in chain:
            return chain, "invalid_chain"
        expected = {chain[-1]: ["NextMisID0"]} if chain else {}
        chain.append(current)
        links = catalog[current][1]
        if incoming[current] != expected or links.keys() - {"NextMisID0"}:
            return chain, "invalid_chain"
        current = links.get("NextMisID0")
    return chain, None if len(chain) > 1 else "invalid_chain"


def _contact(row, prefix, actors):
    """Read a stationary contact with its reviewed actor radius and attributes."""
    scene = int(row[f"{prefix}NpcSceneID"])
    npc = int(row[f"{prefix}NpcDataID"])
    position = [float(row[f"{prefix}Pos{axis}"]) for axis in "XYZ"]
    if scene <= 0 or npc <= 0 or npc not in actors or not all(math.isfinite(value) for value in position):
        return None
    if tuple(position) in ((-1, -1, -1), (0, 0, 0)):
        return None
    radius = float(actors[npc]["DialogRadius"])
    if not math.isfinite(radius) or radius <= 0:
        return None
    return {"scene_id": scene, "npc_id": npc, "position": position, "radius": radius}


def _text_rows(root, table, ids, required, empty=()):
    """Check required and absent text fields in every locale without retaining content."""
    valid = set(ids)
    for path in sorted((root / "UpdateResPackage/ResData").glob(f"*/Table/{table}_JD.txt")):
        present = set()
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            if not {"Id", *required, *empty} <= set(reader.fieldnames or ()):
                return set()
            for row in reader:
                raw = row["Id"] or ""
                if (
                    raw.isdecimal()
                    and int(raw) in valid
                    and all((row[field] or "").strip() not in ("", "-1", "0") for field in required)
                    and not any((row[field] or "").strip() for field in empty)
                ):
                    present.add(int(raw))
        valid.intersection_update(present)
    return valid


def _reviewed_paperclip_metadata(root):
    """Read independent activity and item metadata for the reviewed Paperclip family."""
    activity_fields = ("Type", "ActivityEnterRuleID", "JionLevel", "UnlockNewFunctionID", "ActivityFormEnum")
    activities = localized_rows(root, "ActivityInfo", {2010}, activity_fields, optional=True, canonical_integers=True)
    activity = None
    if activities.get(2010) == dict(zip(activity_fields, ("26", "2", "25", "26", "0"), strict=True)):
        unlock_fields = (
            "NeedLevel",
            "NeedLevel2",
            "NeedMission",
            "NeedServerCreationTime",
            "NeedXiuZhenLevel",
            "NeedShowElementLevel",
            "IsSeasonLimit",
            "NeedSeason",
        )
        unlocks = localized_rows(root, "UnlockNewFunction", {26}, unlock_fields, optional=True, canonical_integers=True)
        if unlocks.get(26) == dict(zip(unlock_fields, ("25", "25", "-1", "0", "-1", "-1", "0", "-1"), strict=True)):
            activity = {
                "source": "reviewed_activity_reference",
                "activity_id": 2010,
                "activity_type": 26,
                "entry_rule_id": 2,
                "unlock_function_id": 26,
                "minimum_level": 25,
                "solo": True,
            }
    item_fields = (
        "ClassID",
        "SubClassID",
        "ThirdClassID",
        "CanUse",
        "BindType",
        "CanSell",
        "SellPrice",
        "CanThrow",
        "IsCanStorage",
        "IsCanQianKunDai",
        "StallItemID",
        "AuctionItemID",
        "CompoundFormulaId",
        "DecomposeId",
        "MaxStackSize",
    )
    items = localized_rows(
        root, "CommonItem", set(_PAPERCLIP_ITEMS), item_fields, optional=True, canonical_integers=True
    )
    expected = dict(
        zip(item_fields, ("6", "1", "1", "0", "1", "0", "0", "0", "0", "0", "-1", "-1", "-1", "-1", "1"), strict=True)
    )
    candidates = _PAPERCLIP_ITEMS if all(items.get(key) == expected for key in _PAPERCLIP_ITEMS) else None
    return activity, candidates


def read_trade_sources(root, ids, *, catalog=None):
    """Discover complete exchange series from reviewed seeds and verify each handoff.

    A series starts at an actual graph root and advances through one exact
    acceptance/report chain until it returns to its first giver. Equivalent
    variants share a statistics family, numeric objective sequence and contact
    route. A token index is a local receipt contract; mounted item candidates
    and activity references have separate provenance and no inferred price.

    Args:
        root: Mounted numeric resource directory.
        ids: Reviewed mission seeds from the exchange family, at any step.
        catalog: Previously verified localized mission links, if available.

    Returns:
        Series records by root mission ID. Each verified record contains its
        ordered steps and equivalent roots. Failed roots have an explicit
        reason and no authorized step list. Unknown seeds are also reported.

    Raises:
        ValueError: Identifiers or mounted localized numeric data are inconsistent.
    """
    ids = tuple(ids)
    if any(type(key) is not int or key <= 0 for key in ids):
        raise ValueError("Exchange routes require positive mission IDs")
    ids = set(ids)
    if not ids:
        return {}
    if catalog is None:
        catalog = read_mission_links(root)
    trade_types = {key for key, (client, _, pair) in catalog.items() if not client and pair == (9, 3)}
    result = {
        key: {"reason": "unsupported_family" if key in catalog else "unknown_mission"} for key in ids - trade_types
    }
    if not ids & trade_types:
        return result
    bases = localized_rows(root, "MisBase", trade_types, _BASE_FIELDS, canonical_integers=True)
    eligible = {key for key in trade_types if bases[key]["SubMisType"] == "2" and int(bases[key]["StatisticsID"]) > 0}
    families = {bases[key]["StatisticsID"] for key in ids & eligible}
    members = {key for key in eligible if bases[key]["StatisticsID"] in families}
    result.update({key: {"reason": "unsupported_family"} for key in ids & trade_types - members})
    if not members:
        return result
    dictionaries = localized_rows(
        root,
        "MisDictionary",
        members,
        (
            *_CONTACT_FIELDS,
            *_TARGET_FIELDS,
            *_DICTIONARY_CONDITIONS,
            *_GROUP_FIELDS,
            "IsAutoSearch",
            "AutoBattleAfterSearch",
        ),
    )
    contacts = {
        key: tuple(int(row[prefix + "NpcDataID"]) for prefix in ("Acept", "Comit")) for key, row in dictionaries.items()
    }
    actor_ids = {npc for pair in contacts.values() for npc in pair if npc > 0}
    actors = localized_rows(root, "NpcAttr", actor_ids, _ACTOR_FIELDS, optional=True) if actor_ids else {}
    ordinary = {
        npc
        for npc, row in actors.items()
        if row["NpcType"] == "0"
        and row["ForceId"] == "1"
        and all(int(row[field]) in (-1, 0) for field in _ACTOR_FIELDS[3:])
    }
    memberships = dialogue_membership(root, {key: pair for key, pair in contacts.items() if set(pair) <= ordinary})
    groups = dialogue_line_groups(
        root, {int(row[field]) for row in dictionaries.values() for field in _GROUP_FIELDS if int(row[field]) > 0}
    )
    line_ids = {line[0] for lines in groups.values() for line in lines}
    lines = localized_rows(root, "MisDialog", line_ids, _LINE_FIELDS, canonical_integers=True) if line_ids else {}
    valid_lines = {
        key
        for key, row in lines.items()
        if int(row["CameraType"]) in (0, 1)
        and int(row["LifeTime"]) >= 0
        and row["IsBlank"] == "0"
        and all(int(row[field]) in (-1, 0) for field in ("SoundID", "EffectID", "AnimID"))
    }
    valid_lines &= _text_rows(root, "MisDialog", line_ids, ("Content",))
    counts = progress_counts(root, members)
    labels = _text_rows(root, "MisDictionary", members, ("MainUIDec", "TraceText0"), ("TraceText1", "TraceText2"))
    mailbox = mail_signals(root, members)
    incoming = predecessor_links(catalog, members)

    reviewed = {}
    for key in members:
        base, dictionary = bases[key], dictionaries[key]
        giver, recipient = (_contact(dictionary, prefix, actors) for prefix in ("Acept", "Comit"))
        accept, report, option = (int(dictionary[field]) for field in _GROUP_FIELDS)
        group_lines = [groups.get(group, ()) for group in (accept, report, option)]
        speakers = [{tuple(line[1:]) for line in rows} for rows in group_lines]
        reason = None
        if (
            (base["AutoAccept"], base["AutoAcceptTrigerType"], base["AutoComit"], base["IsCanAbandon"])
            != ("1", "1", "0", "0")
            or int(base["LogicID0"]) <= 0
            or int(base["LimitID"]) <= 0
            or counts.get(key) != [1]
            or key not in labels
            or key in mailbox
            or any(int(base[field]) not in (-1, 0) for field in _BASE_CONDITIONS)
        ):
            reason = "unsupported_action"
        elif (
            giver is None
            or recipient is None
            or giver == recipient
            or any(float(dictionary[field]) != -1 for field in _TARGET_FIELDS)
            or any(int(dictionary[field]) not in (-1, 0) for field in _DICTIONARY_CONDITIONS)
            or dictionary["IsAutoSearch"] not in ("0", "1")
            or dictionary["AutoBattleAfterSearch"] not in ("0", "1")
        ):
            reason = "unsupported_contact"
        elif (
            key not in memberships
            or len({accept, report, option}) != 3
            or speakers != [{(0, giver["npc_id"])}, {(0, recipient["npc_id"])}, {(1, -1)}]
            or any(
                line[0] not in valid_lines or int(lines[line[0]]["GroupID"]) != group
                for group, rows in zip((accept, report, option), group_lines, strict=True)
                for line in rows
            )
        ):
            reason = "unverified_dialogue"
        reviewed[key] = {
            "reason": reason,
            "mission_id": key,
            "logic_id": int(base["LogicID0"]),
            "limit_id": int(base["LimitID"]),
            "giver": giver,
            "recipient": recipient,
            "accept_group": accept,
            "report_group": report,
            "option_group": option,
            "accept_lines": [line[0] for line in group_lines[0]],
            "report_lines": [line[0] for line in group_lines[1]],
            "option_lines": [line[0] for line in group_lines[2]],
        }

    covered = set()
    signatures = {}
    paperclip_metadata = None
    for first in sorted(key for key in members if not incoming[key]):
        family_members = {key for key in members if bases[key]["StatisticsID"] == bases[first]["StatisticsID"]}
        chain, reason = _chain(first, family_members, catalog, incoming)
        covered.update(chain)
        steps = [reviewed[key] for key in chain]
        if reason is None:
            reason = next((step["reason"] for step in steps if step["reason"] is not None), None)
        if reason is None and (
            steps[-1]["recipient"] != steps[0]["giver"]
            or any(previous["recipient"] != following["giver"] for previous, following in zip(steps, steps[1:]))
        ):
            reason = "discontinuous_handoff"
        if reason is not None:
            result[first] = {"reason": reason}
            continue
        statistics_id = int(bases[first]["StatisticsID"])
        activity, items = None, None
        if (
            statistics_id == 2000
            and [step["logic_id"] for step in steps] == list(range(65, 75))
            and tuple((step["giver"]["scene_id"], step["giver"]["npc_id"]) for step in steps) == _PAPERCLIP_CONTACTS
        ):
            if paperclip_metadata is None:
                paperclip_metadata = _reviewed_paperclip_metadata(root)
            activity, items = paperclip_metadata
        signatures[first] = [(step["logic_id"], step["giver"], step["recipient"]) for step in steps]
        entries = []
        for index, step in enumerate(steps):
            successor = chain[index + 1] if index + 1 < len(chain) else None
            entries.append(
                {key: value for key, value in step.items() if key != "reason"}
                | {
                    "next_mission_id": successor,
                    "predecessor_mission_id": chain[index - 1] if index else None,
                    "receipt_input": index,
                    "receipt_output": index + 1 if successor else None,
                    "catalog_input_candidate": items[index] if items else None,
                    "catalog_output_candidate": items[index + 1] if items and successor else None,
                }
            )
        result[first] = {
            "reason": None,
            "statistics_id": statistics_id,
            "activity": activity,
            "source_price": None,
            "receipt_source": "authored_stage",
            "item_candidate_source": "reviewed_catalog_items" if items else None,
            "steps": entries,
        }
    for key in ids & members - covered:
        result[key] = {"reason": "invalid_chain"}
    for first, signature in signatures.items():
        result[first]["equivalent_roots"] = [
            key
            for key, other in signatures.items()
            if other == signature and result[key]["statistics_id"] == result[first]["statistics_id"]
        ]
    return result
